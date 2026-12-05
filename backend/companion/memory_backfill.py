"""Explicit, idempotent backfill of eligible SQLite memories to Graphiti."""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
import json
import sqlite3

from .common import DB_PATH, connect, initialize, now
from .memory_projection import enqueue_memory_projection


SENSITIVITY_MIGRATION_KEY = "memory_sensitivity_user_controlled_v1"


@dataclass(frozen=True)
class MemoryBackfillReport:
    eligible: int
    planned: int
    enqueued: int
    already_covered: int
    excluded: int
    sensitivity_to_normalize: int


def enqueue_existing_memory_backfill(db, *, apply: bool) -> MemoryBackfillReport:
    """Normalize legacy auto-labels once, then queue eligible memories without replaying chats."""
    db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
    try:
        columns = {row["name"] for row in db.execute("PRAGMA table_info(memories)")}
        if not {"id", "content", "updated_at", "confirmation", "sensitivity", "expires_at"} <= columns:
            raise RuntimeError("legacy memory schema lacks fields required for safe backfill")
        status_filter = "status='active' AND " if "status" in columns else ""
        settings_table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'",
        ).fetchone() is not None
        migration_done = bool(
            settings_table and db.execute(
                "SELECT 1 FROM settings WHERE key=? AND value='complete'",
                (SENSITIVITY_MIGRATION_KEY,),
            ).fetchone()
        )
        sensitivity_to_normalize = 0 if migration_done else db.execute(
            "SELECT COUNT(*) FROM memories WHERE sensitivity!='normal'",
        ).fetchone()[0]
        total = db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        sensitivity_filter = "" if not migration_done else "AND sensitivity='normal' "
        eligible_sql = (
            "SELECT id,content,updated_at FROM memories WHERE " + status_filter
            + "confirmation='confirmed' " + sensitivity_filter
            + "AND (expires_at IS NULL OR expires_at='' OR julianday(expires_at)>julianday(?)) "
            "ORDER BY id"
        )
        eligible = db.execute(eligible_sql, (now(),)).fetchall()
        has_outbox = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_outbox'",
        ).fetchone() is not None
        if apply and not has_outbox:
            raise RuntimeError("initialize the application schema before applying the memory backfill")
        if apply and "status" not in columns:
            raise RuntimeError("initialize the application schema before applying the memory backfill")

        if apply and not migration_done:
            timestamp = now()
            changed_ids = [row["id"] for row in db.execute(
                "SELECT id FROM memories WHERE sensitivity!='normal'",
            )]
            db.execute(
                "UPDATE memories SET sensitivity='normal',updated_at=? WHERE sensitivity!='normal'",
                (timestamp,),
            )
            if changed_ids:
                placeholders = ",".join("?" for _ in changed_ids)
                db.execute(f"DELETE FROM memory_embeddings WHERE memory_id IN ({placeholders})", changed_ids)
            db.execute(
                "UPDATE memory_suggestions SET sensitivity='normal',updated_at=? "
                "WHERE status='pending' AND sensitivity!='normal'",
                (timestamp,),
            )
            db.execute(
                "UPDATE archive_memory_candidates SET sensitivity='normal' "
                "WHERE status='pending' AND sensitivity!='normal'",
            )
            _normalize_pending_archive_groups(db, timestamp)
            _normalize_prepared_memory_operation_plans(db)
            # Rows that cannot be projected still need a newer bodyless fence.
            eligible_ids = {row["id"] for row in eligible}
            for memory_id in changed_ids:
                if memory_id not in eligible_ids:
                    enqueue_memory_projection(db, memory_id, event_index=0)
            eligible = db.execute(eligible_sql, (timestamp,)).fetchall()
            db.execute(
                "INSERT INTO settings(key,value) VALUES (?, 'complete') "
                "ON CONFLICT(key) DO UPDATE SET value='complete'",
                (SENSITIVITY_MIGRATION_KEY,),
            )

        already_covered = 0
        enqueued = 0
        for memory in eligible:
            covered = False
            tasks = db.execute(
                "SELECT payload_json,status FROM memory_outbox WHERE memory_id=? "
                "AND status IN ('pending','projecting','failed','projected')",
                (memory["id"],),
            ) if has_outbox else ()
            for task in tasks:
                try:
                    payload = json.loads(task["payload_json"])
                except (TypeError, json.JSONDecodeError):
                    continue
                if (
                    payload.get("action") == "project"
                    and payload.get("content") == memory["content"]
                    and payload.get("fact_version") == memory["updated_at"]
                ):
                    covered = True
                    break
            if covered:
                already_covered += 1
            elif apply:
                enqueue_memory_projection(db, memory["id"], event_index=0)
                enqueued += 1
        planned = len(eligible) - already_covered
        if apply:
            db.commit()
        else:
            db.rollback()
        return MemoryBackfillReport(
            eligible=len(eligible), planned=planned, enqueued=enqueued,
            already_covered=already_covered, excluded=total - len(eligible),
            sensitivity_to_normalize=sensitivity_to_normalize,
        )
    except Exception:
        db.rollback()
        raise


def _normalize_pending_archive_groups(db, timestamp: str) -> None:
    rows = db.execute(
        "SELECT job_id,groups_json FROM archive_memory_candidate_organizations WHERE status='complete'",
    ).fetchall()
    for row in rows:
        try:
            groups = json.loads(row["groups_json"] or "[]")
        except (TypeError, json.JSONDecodeError):
            continue
        changed = False
        if isinstance(groups, list):
            for group in groups:
                if isinstance(group, dict) and group.get("status") == "pending" and group.get("sensitivity") != "normal":
                    group["sensitivity"] = "normal"
                    changed = True
        if changed:
            db.execute(
                "UPDATE archive_memory_candidate_organizations SET groups_json=?,updated_at=? WHERE job_id=?",
                (json.dumps(groups, ensure_ascii=False), timestamp, row["job_id"]),
            )


def _normalize_prepared_memory_operation_plans(db) -> None:
    """Prevent a frozen pre-migration plan from restoring model-assigned labels on replay."""
    rows = db.execute(
        "SELECT operation_id,plan_json FROM memory_operations WHERE status='prepared'",
    ).fetchall()
    for row in rows:
        try:
            plan = json.loads(row["plan_json"])
        except (TypeError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                f"cannot safely normalize prepared memory operation {row['operation_id']}"
            ) from exc
        if not isinstance(plan, dict) or not isinstance(plan.get("candidates"), list):
            raise RuntimeError(
                f"prepared memory operation {row['operation_id']} has an invalid frozen plan"
            )
        changed = False
        for candidate in plan["candidates"]:
            if not isinstance(candidate, dict):
                raise RuntimeError(
                    f"prepared memory operation {row['operation_id']} has an invalid candidate"
                )
            if candidate.get("sensitivity") != "normal":
                candidate["sensitivity"] = "normal"
                changed = True
        if changed:
            db.execute(
                "UPDATE memory_operations SET plan_json=? WHERE operation_id=? AND status='prepared'",
                (json.dumps(plan, ensure_ascii=False, sort_keys=True), row["operation_id"]),
            )


async def _drain_projection_queue() -> dict[str, int]:
    from .memory_projection import open_graph_driver, process_next_projection

    driver = await open_graph_driver()
    try:
        while await process_next_projection(driver):
            pass
    finally:
        await driver.close()
    with connect() as db:
        return {
            row["status"]: row["count"]
            for row in db.execute("SELECT status,COUNT(*) AS count FROM memory_outbox GROUP BY status")
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill eligible SQLite memories to the local Graphiti projection.")
    parser.add_argument("--apply", action="store_true", help="enqueue eligible memories and project them locally")
    args = parser.parse_args()
    if args.apply:
        initialize()
        with connect() as db:
            report = enqueue_existing_memory_backfill(db, apply=True)
    else:
        database = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
        database.row_factory = sqlite3.Row
        try:
            report = enqueue_existing_memory_backfill(database, apply=False)
        finally:
            database.close()
    mode = "apply" if args.apply else "dry-run"
    print(
        f"mode={mode} eligible={report.eligible} planned={report.planned} "
        f"enqueued={report.enqueued} already_covered={report.already_covered} excluded={report.excluded} "
        f"sensitivity_to_normalize={report.sensitivity_to_normalize}"
    )
    if args.apply:
        statuses = asyncio.run(_drain_projection_queue())
        print("outbox_status=" + ",".join(f"{key}:{value}" for key, value in sorted(statuses.items())))


if __name__ == "__main__":
    main()
