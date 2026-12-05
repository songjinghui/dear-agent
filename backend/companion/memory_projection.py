"""Durable outbox consumer for the local Graphiti/RelateDB projection."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from .common import DATA_DIR, DB_PATH, app, connect, now


logger = logging.getLogger(__name__)
WORKER_POLL_SECONDS = 1
WORKER_LEASE_SECONDS = 90
MAX_RETRY_SECONDS = 300


def owner_id() -> str:
    """Keep every local SQLite ledger in a distinct graph namespace."""
    return hashlib.sha256(str(DB_PATH.resolve()).encode("utf-8")).hexdigest()[:24]


def enqueue_memory_projection(
    db, memory_id: str, *, operation_id: str | None = None, event_index: int = 0,
    force_delete: bool = False,
) -> str:
    """Freeze a body-bearing upsert or bodyless cleanup task in the caller's transaction."""
    row = db.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
    can_project = bool(
        row and row["status"] == "active" and row["confirmation"] == "confirmed"
        and row["sensitivity"] == "normal" and not force_delete
    )
    projection_version = db.execute(
        "SELECT COALESCE(MAX(projection_version),0)+1 FROM memory_outbox WHERE memory_id=?",
        (memory_id,),
    ).fetchone()[0]
    if can_project:
        payload = {
            "action": "project", "memory_id": memory_id,
            "content": row["content"], "memory_type": row["memory_type"],
            "fact_version": row["updated_at"], "projection_version": projection_version,
        }
    else:
        payload = {"action": "delete", "memory_id": memory_id, "projection_version": projection_version}
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    task_id = str(uuid4())
    db.execute(
        "INSERT INTO memory_outbox(id,operation_id,memory_id,event_index,payload_json,status,created_at,updated_at,available_at,projection_version) "
        "VALUES (?,?,?,?,?,'pending',?,?,?,?)",
        (task_id, operation_id or str(uuid4()), memory_id, event_index, serialized, now(), now(), now(), projection_version),
    )
    return task_id


def _payload_hash(payload: dict) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


async def _open_driver(database: str | Path | None = None):
    from graphiti_core.driver.relate_driver import RelateDriver

    path = Path(database) if database is not None else DATA_DIR / "memory-graph.relate"
    path.parent.mkdir(parents=True, exist_ok=True)
    return await RelateDriver.open(str(path), namespace="neo4j")


async def open_graph_driver(database: str | Path | None = None):
    driver = await _open_driver(database)
    constraints, _, _ = await driver.execute_query("SHOW CONSTRAINTS")
    names = {item["name"] for item in constraints}
    if "entity_uuid" not in names:
        await driver.execute_query("DROP INDEX entity_uuid IF EXISTS")
        await driver.execute_query(
            "CREATE CONSTRAINT entity_uuid IF NOT EXISTS FOR (n:Entity) REQUIRE n.uuid IS UNIQUE"
        )
    if "relation_uuid" not in names:
        await driver.execute_query("DROP INDEX relation_uuid IF EXISTS")
        await driver.execute_query(
            "CREATE CONSTRAINT relation_uuid IF NOT EXISTS FOR ()-[r:RELATES_TO]-() REQUIRE r.uuid IS UNIQUE"
        )
    return driver


async def apply_projection(driver, task: dict, local_owner_id: str | None = None) -> str:
    """Apply a version-fenced SQLite delta, receipt and state in one graph transaction."""
    from graphiti_core.edges import EntityEdge
    from graphiti_core.nodes import EntityNode

    payload = json.loads(task["payload_json"])
    owner = local_owner_id or owner_id()
    operation_id = task["operation_id"]
    receipt_uuid = f"receipt:{owner}:{operation_id}:{task['event_index']}"
    digest = _payload_hash(payload)
    memory_id = payload["memory_id"]
    version = int(payload.get("projection_version", task.get("projection_version", 0)))
    state_uuid = f"state:{owner}:{memory_id}"
    fact_uuid = f"memory:{owner}:{memory_id}"
    edge_uuid = f"edge:{owner}:{memory_id}"
    existing, _, _ = await driver.execute_query(
        "MATCH (r:Entity:MemoryProjectionReceipt {uuid:$uuid}) "
        "RETURN r.payload_hash AS payload_hash", uuid=receipt_uuid,
    )
    if existing:
        if existing[0]["payload_hash"] != digest:
            raise ValueError("frozen projection operation payload changed")
        if await _projection_matches_graph(driver, payload, owner, receipt_uuid, digest, version):
            return "already_applied"

    receipt = EntityNode(
        uuid=receipt_uuid, name=operation_id, group_id=owner,
        labels=["MemoryProjectionReceipt"],
        attributes={
            "operation_id": operation_id, "payload_hash": digest,
            "owner_id": owner, "memory_id": memory_id, "action": payload["action"],
        },
    )
    async with driver.transaction() as tx:
        states, _, _ = await tx.run(
            "MATCH (s:Entity:MemoryProjectionState {uuid:$uuid}) "
            "RETURN s.projection_version AS version,s.action AS action",
            uuid=state_uuid,
        )
        current_version = int(states[0]["version"]) if states else -1
        current_action = states[0]["action"] if states else None
        if current_version > version or (current_version == version and current_action != payload["action"]):
            return "superseded"
        if payload["action"] == "project":
            timestamp = datetime.fromisoformat(payload["fact_version"].replace("Z", "+00:00"))
            owner_node = EntityNode(
                uuid=f"owner:{owner}", name="local-owner", group_id=owner,
                attributes={"entity_kind": "memory_owner", "owner_id": owner},
            )
            fact_node = EntityNode(
                uuid=fact_uuid, name=memory_id, group_id=owner, labels=["MemoryFact"],
                summary=payload["content"],
                attributes={
                    "entity_kind": "memory_fact", "owner_id": owner,
                    "memory_id": memory_id, "fact_version": payload["fact_version"],
                    "memory_type": payload["memory_type"],
                },
            )
            relation = EntityEdge(
                uuid=edge_uuid, group_id=owner, source_node_uuid=owner_node.uuid,
                target_node_uuid=fact_uuid, created_at=timestamp,
                name="HAS_MEMORY", fact=payload["content"], episodes=[],
            )
            await driver.entity_node_ops.save(driver, owner_node, tx=tx)
            await driver.entity_node_ops.save(driver, fact_node, tx=tx)
            await driver.entity_edge_ops.save(driver, relation, tx=tx)
        else:
            await tx.run(
                "MATCH (n:Entity {uuid:$uuid}) DETACH DELETE n", uuid=fact_uuid,
            )
            await tx.run(
                "MATCH ()-[r:RELATES_TO {uuid:$uuid}]-() DELETE r", uuid=edge_uuid,
            )
        state = EntityNode(
            uuid=state_uuid, name=memory_id, group_id=owner, labels=["MemoryProjectionState"],
            attributes={
                "owner_id": owner, "memory_id": memory_id,
                "projection_version": version, "action": payload["action"],
            },
        )
        await driver.entity_node_ops.save(driver, state, tx=tx)
        await driver.entity_node_ops.save(driver, receipt, tx=tx)
    if not await _projection_matches_graph(driver, payload, owner, receipt_uuid, digest, version):
        raise ValueError("graph read-back does not match the frozen projection delta")
    return "applied"


async def _projection_matches_graph(driver, payload: dict, owner: str, receipt_uuid: str,
                                    digest: str, version: int) -> bool:
    memory_id = payload["memory_id"]
    state_uuid = f"state:{owner}:{memory_id}"
    fact_uuid = f"memory:{owner}:{memory_id}"
    edge_uuid = f"edge:{owner}:{memory_id}"
    receipts, _, _ = await driver.execute_query(
        "MATCH (r:Entity:MemoryProjectionReceipt {uuid:$uuid}) "
        "RETURN r.payload_hash AS payload_hash", uuid=receipt_uuid,
    )
    if not receipts or receipts[0]["payload_hash"] != digest:
        return False
    states, _, _ = await driver.execute_query(
        "MATCH (s:Entity:MemoryProjectionState {uuid:$uuid}) "
        "RETURN s.projection_version AS version,s.action AS action", uuid=state_uuid,
    )
    if not states or int(states[0]["version"]) != version or states[0]["action"] != payload["action"]:
        return False
    if payload["action"] == "delete":
        facts, _, _ = await driver.execute_query(
            "MATCH (n:Entity {uuid:$uuid}) RETURN count(n) AS count", uuid=fact_uuid,
        )
        edges, _, _ = await driver.execute_query(
            "MATCH ()-[r:RELATES_TO {uuid:$uuid}]-() RETURN count(r) AS count", uuid=edge_uuid,
        )
        return facts[0]["count"] == 0 and edges[0]["count"] == 0
    facts, _, _ = await driver.execute_query(
        "MATCH (n:Entity:MemoryFact {uuid:$uuid}) "
        "RETURN n.summary AS content,n.fact_version AS fact_version,n.memory_type AS memory_type",
        uuid=fact_uuid,
    )
    edges, _, _ = await driver.execute_query(
        "MATCH (s:Entity {uuid:$owner_uuid})-[r:RELATES_TO {uuid:$edge_uuid}]->"
        "(t:Entity {uuid:$fact_uuid}) RETURN count(r) AS count,r.fact AS fact,r.name AS name",
        owner_uuid=f"owner:{owner}", edge_uuid=edge_uuid, fact_uuid=fact_uuid,
    )
    return bool(
        facts and facts[0]["content"] == payload["content"]
        and facts[0]["fact_version"] == payload["fact_version"]
        and facts[0]["memory_type"] == payload["memory_type"]
        and edges and edges[0]["count"] == 1 and edges[0]["fact"] == payload["content"]
        and edges[0]["name"] == "HAS_MEMORY"
    )


def _matches_current_memory(payload: dict) -> bool:
    with connect() as db:
        row = db.execute("SELECT * FROM memories WHERE id=?", (payload["memory_id"],)).fetchone()
    if payload["action"] == "delete":
        return not row or row["status"] != "active" or row["confirmation"] != "confirmed" or row["sensitivity"] != "normal"
    return bool(
        row and row["status"] == "active" and row["confirmation"] == "confirmed"
        and row["sensitivity"] == "normal" and row["content"] == payload["content"]
        and row["updated_at"] == payload["fact_version"]
    )


def _claim_next_task() -> dict | None:
    current = datetime.now(timezone.utc)
    current_text = current.isoformat(timespec="microseconds")
    lease_until = (current + timedelta(seconds=WORKER_LEASE_SECONDS)).isoformat(timespec="microseconds")
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT candidate.* FROM memory_outbox candidate WHERE (("
            "candidate.status IN ('pending','failed') AND candidate.available_at<=?) OR "
            "(candidate.status='projecting' AND candidate.lease_until<=?)) "
            "AND NOT EXISTS (SELECT 1 FROM memory_outbox active WHERE active.memory_id=candidate.memory_id "
            "AND active.status='projecting' AND active.id!=candidate.id) ORDER BY candidate.created_at,candidate.id LIMIT 1",
            (current_text, current_text),
        ).fetchone()
        if not row:
            return None
        db.execute(
            "UPDATE memory_outbox SET status='projecting',attempts=attempts+1,lease_until=?,updated_at=? WHERE id=?",
            (lease_until, current_text, row["id"]),
        )
        claimed = dict(row)
        claimed["attempts"] += 1
        return claimed


def _mark_task(task_id: str, status: str, *, error: str | None = None, delay: int = 0) -> None:
    current = datetime.now(timezone.utc)
    available = (current + timedelta(seconds=delay)).isoformat(timespec="microseconds")
    with connect() as db:
        db.execute(
            "UPDATE memory_outbox SET status=?,available_at=?,lease_until=NULL,last_error=?,updated_at=? "
            "WHERE id=? AND status='projecting'",
            (status, available, error[:500] if error else None, now(), task_id),
        )


async def process_next_projection(driver, local_owner_id: str | None = None) -> bool:
    task = _claim_next_task()
    if not task:
        return False
    payload = json.loads(task["payload_json"])
    if not _matches_current_memory(payload):
        _mark_task(task["id"], "stale")
        return True
    try:
        await apply_projection(driver, task, local_owner_id)
    except Exception as exc:
        delay = min(MAX_RETRY_SECONDS, 2 ** min(task["attempts"], 8))
        _mark_task(task["id"], "failed", error=f"{type(exc).__name__}: projection failed", delay=delay)
        return True
    _mark_task(task["id"], "projected" if _matches_current_memory(payload) else "stale")
    return True


async def _run_worker() -> None:
    driver = None
    while True:
        try:
            if driver is None:
                driver = await open_graph_driver()
                app.state.memory_projection_driver = driver
            if not await process_next_projection(driver):
                await asyncio.sleep(WORKER_POLL_SECONDS)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Local memory graph is unavailable; durable SQLite outbox remains queued")
            if driver:
                await driver.close()
                driver = None
                app.state.memory_projection_driver = None
            await asyncio.sleep(min(MAX_RETRY_SECONDS, WORKER_POLL_SECONDS * 5))


async def start_memory_projection_worker() -> None:
    app.state.memory_projection_driver = None
    app.state.memory_projection_task = asyncio.create_task(_run_worker())


async def stop_memory_projection_worker() -> None:
    task = getattr(app.state, "memory_projection_task", None)
    if task:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    driver = getattr(app.state, "memory_projection_driver", None)
    if driver:
        await driver.close()
