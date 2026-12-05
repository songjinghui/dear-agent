"""Isolated Graphiti/RelateDB contract probe; run with its pinned test venv."""

from __future__ import annotations

import asyncio
import hashlib
import importlib.metadata
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from graphiti_core.driver.relate_driver import RelateDriver
from graphiti_core.edges import EntityEdge
from graphiti_core.nodes import EntityNode


EXPECTED_COMMIT = "736cc2a1bf96a375242c94d2642b5ecb1b1fe1e2"
EXPECTED_GRAPHITI_VERSION = "0.32.1"
EXPECTED_RELATE_VERSION = "1.0.1"


def assert_pins() -> None:
    graphiti = importlib.metadata.distribution("graphiti-core")
    relate = importlib.metadata.version("relate-db")
    direct_url = json.loads(graphiti.read_text("direct_url.json") or "{}")
    commit = direct_url.get("vcs_info", {}).get("commit_id")
    assert graphiti.version == EXPECTED_GRAPHITI_VERSION, graphiti.version
    assert relate == EXPECTED_RELATE_VERSION, relate
    assert commit == EXPECTED_COMMIT, commit


async def project_once(driver: RelateDriver, *, operation_id: str, owner_id: str,
                       memory_id: str, content: str) -> str:
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    receipt_uuid = f"receipt:{operation_id}"
    receipt_rows, _, _ = await driver.execute_query(
        "MATCH (r:ProjectionReceipt:Entity {uuid:$uuid}) "
        "RETURN r.payload_hash AS payload_hash",
        uuid=receipt_uuid,
    )
    if receipt_rows:
        assert receipt_rows[0]["payload_hash"] == digest, "operation plan changed after receipt"
        return "already_projected"

    owner_uuid = f"owner:{owner_id}"
    fact_uuid = f"memory:{owner_id}:{memory_id}"
    edge_uuid = f"edge:{owner_id}:{memory_id}"
    edge_rows, _, _ = await driver.execute_query(
        "MATCH (s:Entity {uuid:$source_uuid})-[e:RELATES_TO {uuid:$edge_uuid}]->(t:Entity) "
        "RETURN e.source_uuid AS source_uuid,e.target_uuid AS target_uuid",
        source_uuid=owner_uuid, edge_uuid=edge_uuid,
    )
    if edge_rows:
        assert edge_rows[0]["source_uuid"] == owner_uuid
        assert edge_rows[0]["target_uuid"] == fact_uuid

    timestamp = datetime.now(timezone.utc)
    owner = EntityNode(uuid=owner_uuid, name=owner_id, group_id=owner_id)
    fact = EntityNode(uuid=fact_uuid, name=memory_id, group_id=owner_id,
                      summary=content, attributes={"memory_id": memory_id})
    edge = EntityEdge(
        uuid=edge_uuid, group_id=owner_id, source_node_uuid=owner_uuid,
        target_node_uuid=fact_uuid, created_at=timestamp, name="HAS_MEMORY",
        fact=content, episodes=[],
    )
    receipt = EntityNode(
        uuid=receipt_uuid, name=operation_id, group_id=owner_id,
        labels=["ProjectionReceipt"],
        attributes={"operation_id": operation_id, "payload_hash": digest, "edge_uuid": edge_uuid},
    )
    async with driver.transaction() as tx:
        await driver.entity_node_ops.save(driver, owner, tx=tx)
        await driver.entity_node_ops.save(driver, fact, tx=tx)
        if not edge_rows:
            await driver.entity_edge_ops.save(driver, edge, tx=tx)
        await driver.entity_node_ops.save(driver, receipt, tx=tx)
    return "projected"


async def verify_contract(database: Path) -> None:
    driver = RelateDriver(database)
    await driver.open()
    try:
        await driver.build_indices_and_constraints()
        # Upstream creates RANGE indexes for these keys, but no uniqueness
        # constraints. RelateDB requires replacing those indexes before adding
        # uniqueness constraints with the same schema scope.
        await driver.execute_query("DROP INDEX entity_uuid IF EXISTS")
        await driver.execute_query("DROP INDEX relation_uuid IF EXISTS")
        await driver.execute_query(
            "CREATE CONSTRAINT entity_uuid IF NOT EXISTS "
            "FOR (n:Entity) REQUIRE n.uuid IS UNIQUE"
        )
        await driver.execute_query(
            "CREATE CONSTRAINT relation_uuid IF NOT EXISTS "
            "FOR ()-[r:RELATES_TO]-() REQUIRE r.uuid IS UNIQUE"
        )
        constraints, _, _ = await driver.execute_query("SHOW CONSTRAINTS")
        names = {row["name"] for row in constraints}
        assert {"entity_uuid", "relation_uuid"} <= names, names

        try:
            async with driver.transaction() as tx:
                await driver.entity_node_ops.save(
                    driver, EntityNode(uuid="rollback:node", name="temporary", group_id="owner"), tx=tx,
                )
                raise RuntimeError("injected failure before transaction commit")
        except RuntimeError as exc:
            assert "injected" in str(exc)
        rolled_back, _, _ = await driver.execute_query(
            "MATCH (n:Entity {uuid:$uuid}) RETURN count(n) AS count", uuid="rollback:node",
        )
        assert rolled_back[0]["count"] == 0

        rollback_owner = EntityNode(uuid="owner:rollback", name="owner", group_id="rollback")
        rollback_fact = EntityNode(uuid="memory:rollback:1", name="memory", group_id="rollback")
        rollback_edge = EntityEdge(
            uuid="edge:rollback:1", group_id="rollback", source_node_uuid=rollback_owner.uuid,
            target_node_uuid=rollback_fact.uuid, created_at=datetime.now(timezone.utc),
            name="HAS_MEMORY", fact="rollback body", episodes=[],
        )
        rollback_receipt = EntityNode(
            uuid="receipt:rollback", name="rollback", group_id="rollback",
            labels=["ProjectionReceipt"], attributes={"operation_id": "rollback"},
        )
        try:
            async with driver.transaction() as tx:
                await driver.entity_node_ops.save(driver, rollback_owner, tx=tx)
                await driver.entity_node_ops.save(driver, rollback_fact, tx=tx)
                await driver.entity_edge_ops.save(driver, rollback_edge, tx=tx)
                await driver.entity_node_ops.save(driver, rollback_receipt, tx=tx)
                raise RuntimeError("injected failure after edge and receipt writes")
        except RuntimeError as exc:
            assert "after edge" in str(exc)
        rolled_back_delta, _, _ = await driver.execute_query(
            "MATCH (n:Entity) WHERE n.uuid IN $uuids RETURN count(n) AS count",
            uuids=[rollback_owner.uuid, rollback_fact.uuid, rollback_receipt.uuid],
        )
        assert rolled_back_delta[0]["count"] == 0
        rolled_back_edges, _, _ = await driver.execute_query(
            "MATCH ()-[e:RELATES_TO {uuid:$uuid}]->() RETURN count(e) AS count",
            uuid=rollback_edge.uuid,
        )
        assert rolled_back_edges[0]["count"] == 0

        result = await project_once(
            driver, operation_id="operation-1", owner_id="owner-1", memory_id="memory-1",
            content="用户喜欢简洁的回复",
        )
        assert result == "projected"
        # Simulate a lost local ack: retry uses the receipt, not a second mutation.
        assert await project_once(
            driver, operation_id="operation-1", owner_id="owner-1", memory_id="memory-1",
            content="用户喜欢简洁的回复",
        ) == "already_projected"
        try:
            await project_once(
                driver, operation_id="operation-1", owner_id="owner-1", memory_id="memory-1",
                content="同一 operation 不允许改写为另一条事实",
            )
        except AssertionError as exc:
            assert "changed" in str(exc)
        else:
            raise AssertionError("receipt accepted a changed frozen operation plan")
        count_rows, _, _ = await driver.execute_query(
            "MATCH (:Entity {uuid:$source_uuid})-[e:RELATES_TO {uuid:$edge_uuid}]->"
            "(:Entity {uuid:$target_uuid}) RETURN count(e) AS count",
            source_uuid="owner:owner-1", edge_uuid="edge:owner-1:memory-1",
            target_uuid="memory:owner-1:memory-1",
        )
        assert count_rows[0]["count"] == 1, count_rows
        receipt_rows, _, _ = await driver.execute_query(
            "MATCH (r:ProjectionReceipt:Entity {uuid:$uuid}) RETURN r.payload_hash AS digest",
            uuid="receipt:operation-1",
        )
        assert len(receipt_rows) == 1
        assert receipt_rows[0]["digest"] == hashlib.sha256("用户喜欢简洁的回复".encode()).hexdigest()
        expected_nodes, _, _ = await driver.execute_query(
            "MATCH (n:Entity) WHERE n.uuid IN $uuids RETURN count(n) AS count",
            uuids=["owner:owner-1", "memory:owner-1:memory-1", "receipt:operation-1"],
        )
        assert expected_nodes[0]["count"] == 3, expected_nodes

        # A second owner gets a fully separate namespace despite reusing a memory id.
        assert await project_once(
            driver, operation_id="operation-2", owner_id="owner-2", memory_id="memory-1",
            content="另一个 owner 的独立记忆",
        ) == "projected"

        try:
            await driver.execute_query(
                "CREATE (n:Entity {uuid:$uuid}) RETURN n.uuid AS uuid", uuid="owner:owner-1",
            )
        except Exception:
            pass
        else:
            raise AssertionError("RelateDB did not enforce unique Entity.uuid")

        try:
            await driver.execute_query(
                "MATCH (s:Entity {uuid:$source_uuid}),(t:Entity {uuid:$target_uuid}) "
                "CREATE (s)-[e:RELATES_TO {uuid:$edge_uuid}]->(t) RETURN e.uuid AS uuid",
                source_uuid="owner:owner-1", target_uuid="memory:owner-1:memory-1",
                edge_uuid="edge:owner-1:memory-1",
            )
        except Exception:
            pass
        else:
            raise AssertionError("RelateDB did not enforce unique RELATES_TO.uuid")
    finally:
        await driver.close()

    reopened = RelateDriver(database)
    await reopened.open()
    try:
        persisted, _, _ = await reopened.execute_query(
            "MATCH (r:ProjectionReceipt:Entity {uuid:$uuid}) RETURN r.operation_id AS operation_id",
            uuid="receipt:operation-1",
        )
        assert persisted == [{"operation_id": "operation-1"}], persisted
        assert await project_once(
            reopened, operation_id="operation-1", owner_id="owner-1", memory_id="memory-1",
            content="用户喜欢简洁的回复",
        ) == "already_projected"
    finally:
        await reopened.close()


def main() -> None:
    assert_pins()
    with tempfile.TemporaryDirectory(prefix="graphiti-relate-contract-") as directory:
        asyncio.run(verify_contract(Path(directory) / "isolated.rl"))
    print("Graphiti 0.32.1 @ 736cc2a / RelateDB 1.0.1 isolated contract: PASS")


if __name__ == "__main__":
    main()
