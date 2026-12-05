import asyncio
import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from companion import common, memory_projection
from companion.memory_routes import MemoryInput, create_memory, delete_memory, edit_memory, set_memory_active
from tests.support import ApiFeatureTestCase


class MemoryProjectionOutboxTests(ApiFeatureTestCase):
    def test_create_and_deactivate_enqueue_versioned_project_then_bodyless_delete(self):
        memory = create_memory(MemoryInput(content="用户喜欢安静的咖啡馆", memory_type="semantic"))

        set_memory_active(memory["id"], False)

        with common.connect() as db:
            rows = db.execute(
                "SELECT payload_json,status FROM memory_outbox WHERE memory_id=? ORDER BY created_at,id",
                (memory["id"],),
            ).fetchall()
        payloads = [json.loads(row["payload_json"]) for row in rows]
        self.assertEqual([item["action"] for item in payloads], ["project", "delete"])
        self.assertEqual(payloads[0]["content"], memory["content"])
        self.assertEqual(payloads[0]["fact_version"], memory["updated_at"])
        self.assertEqual(payloads[1], {
            "action": "delete", "memory_id": memory["id"], "projection_version": 2,
        })

    def test_stale_create_is_never_projected_after_deactivation(self):
        memory = create_memory(MemoryInput(content="用户偏好冷萃咖啡", memory_type="semantic"))
        set_memory_active(memory["id"], False)
        driver = object()

        with patch.object(memory_projection, "apply_projection", new=AsyncMock()) as apply:
            self.assertTrue(asyncio.run(memory_projection.process_next_projection(driver, "owner-test")))

        apply.assert_not_awaited()
        with common.connect() as db:
            rows = db.execute(
                "SELECT status FROM memory_outbox WHERE memory_id=? ORDER BY created_at,id",
                (memory["id"],),
            ).fetchall()
        self.assertEqual([row["status"] for row in rows], ["stale", "pending"])

    def test_failed_projection_is_retried_with_backoff_without_losing_the_delta(self):
        memory = create_memory(MemoryInput(content="用户喜欢步行", memory_type="semantic"))
        failure = RuntimeError("isolated graph unavailable")

        with patch.object(memory_projection, "apply_projection", new=AsyncMock(side_effect=failure)):
            asyncio.run(memory_projection.process_next_projection(object(), "owner-test"))

        with common.connect() as db:
            row = db.execute(
                "SELECT status,attempts,available_at,last_error,payload_json FROM memory_outbox WHERE memory_id=?",
                (memory["id"],),
            ).fetchone()
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["attempts"], 1)
        self.assertGreater(row["available_at"], common.now())
        self.assertIn("RuntimeError", row["last_error"])
        self.assertNotIn("isolated graph unavailable", row["last_error"])
        self.assertEqual(json.loads(row["payload_json"])["content"], memory["content"])

    def test_physical_delete_retains_only_bodyless_projection_cleanup(self):
        memory = create_memory(MemoryInput(content="需要彻底清除的个人事实", memory_type="semantic"))

        delete_memory(memory["id"])

        with common.connect() as db:
            rows = db.execute(
                "SELECT payload_json FROM memory_outbox WHERE memory_id=? ORDER BY created_at,id",
                (memory["id"],),
            ).fetchall()
        self.assertTrue(rows)
        self.assertTrue(all("需要彻底清除" not in row["payload_json"] for row in rows))
        self.assertEqual(json.loads(rows[-1]["payload_json"]), {
            "action": "delete", "memory_id": memory["id"], "projection_version": 2,
        })

    def test_second_worker_cannot_claim_delete_while_old_projection_is_in_flight(self):
        memory = create_memory(MemoryInput(content="迟到投影不应复活的事实", memory_type="semantic"))
        nested_results = []
        apply_calls = []

        async def pause_project_then_race_delete(driver, _task, owner):
            apply_calls.append(owner)
            if len(apply_calls) == 1:
                delete_memory(memory["id"])
                nested_results.append(await memory_projection.process_next_projection(driver, owner))

        with patch.object(memory_projection, "apply_projection", new=AsyncMock(side_effect=pause_project_then_race_delete)):
            self.assertTrue(asyncio.run(memory_projection.process_next_projection(object(), "race-owner")))

        self.assertEqual(nested_results, [False])
        self.assertEqual(len(apply_calls), 1)
        with common.connect() as db:
            statuses = [row["status"] for row in db.execute(
                "SELECT status FROM memory_outbox WHERE memory_id=? ORDER BY created_at,id", (memory["id"],),
            )]
        self.assertIn("pending", statuses)

    def test_approved_candidate_deletion_redacts_its_frozen_plan(self):
        from companion.memory_suggestions import approve_memory_suggestion

        secret = "已确认但需要删除的私密候选正文"
        with common.connect() as db:
            db.execute("INSERT INTO sessions(id,title,created_at,updated_at) VALUES ('candidate-session','test','now','now')")
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,sequence) "
                "VALUES ('candidate-message','candidate-session','user',?,'now',1)", (secret,),
            )
            db.execute(
                "INSERT INTO memory_operations(operation_id,user_message_id,plan_json,status,created_at) "
                "VALUES ('candidate-message','candidate-message',?,'committed','now')",
                (json.dumps({
                    "reply": "收到", "candidates": [{
                        "suggestion_id": "candidate-plan-id", "content": secret, "evidence": secret,
                        "sensitivity": "sensitive", "auto_save": False,
                    }], "suggestion_ids": ["candidate-plan-id"], "created_memory_ids": [],
                }, ensure_ascii=False),),
            )
            db.execute(
                "INSERT INTO memory_suggestions(id,session_id,message_id,content,memory_type,importance,sensitivity,"
                "evidence,rationale,status,created_at,updated_at) VALUES ('candidate-plan-id','candidate-session',?,?,'semantic',"
                "3,'sensitive',?,'','pending','now','now')", ("candidate-message", secret, secret),
            )

        memory = approve_memory_suggestion("candidate-plan-id")
        delete_memory(memory["id"])

        with common.connect() as db:
            plan = db.execute(
                "SELECT plan_json FROM memory_operations WHERE operation_id='candidate-message'",
            ).fetchone()["plan_json"]
        self.assertNotIn(secret, plan)
        persisted = json.loads(plan)
        self.assertEqual(persisted["candidates"], [])
        self.assertEqual(persisted["suggestion_ids"], [])

    def test_sensitive_memory_never_places_its_body_in_graph_outbox(self):
        memory = create_memory(MemoryInput(
            content="用户正在接受心理治疗", memory_type="semantic", sensitivity="sensitive",
        ))

        with common.connect() as db:
            row = db.execute(
                "SELECT payload_json FROM memory_outbox WHERE memory_id=?", (memory["id"],),
            ).fetchone()

        self.assertNotIn(memory["content"], row["payload_json"])
        self.assertEqual(json.loads(row["payload_json"]), {
            "action": "delete", "memory_id": memory["id"], "projection_version": 1,
        })


@unittest.skipUnless(importlib.util.find_spec("graphiti_core"), "pinned Graphiti extra is not installed")
class GraphitiApplicationProjectionTests(ApiFeatureTestCase):
    def test_late_project_cannot_resurrect_body_after_delete_projection(self):
        async def verify():
            driver = await memory_projection.open_graph_driver(Path(self.temp_data.name) / "late-delete.rl")
            try:
                memory = create_memory(MemoryInput(content="删除后不得复活的图正文", memory_type="semantic"))
                stale_project = memory_projection._claim_next_task()
                self.assertEqual(json.loads(stale_project["payload_json"])["action"], "project")
                delete_memory(memory["id"])
                with common.connect() as db:
                    cleanup = dict(db.execute(
                        "SELECT * FROM memory_outbox WHERE memory_id=? AND id!=? ORDER BY created_at DESC,id DESC LIMIT 1",
                        (memory["id"], stale_project["id"]),
                    ).fetchone())
                await memory_projection.apply_projection(driver, cleanup, "race-owner")

                await memory_projection.apply_projection(driver, stale_project, "race-owner")

                facts, _, _ = await driver.execute_query(
                    "MATCH (n:Entity:MemoryFact {uuid:$uuid}) RETURN count(n) AS count",
                    uuid=f"memory:race-owner:{memory['id']}",
                )
                self.assertEqual(facts[0]["count"], 0)
            finally:
                await driver.close()

        asyncio.run(verify())

    def test_projection_is_not_acknowledged_when_expected_edge_is_missing(self):
        async def verify():
            driver = await memory_projection.open_graph_driver(Path(self.temp_data.name) / "missing-edge.rl")
            try:
                memory = create_memory(MemoryInput(content="应有完整关联边的事实", memory_type="semantic"))
                with patch.object(driver.entity_edge_ops, "save", new=AsyncMock()):
                    self.assertTrue(await memory_projection.process_next_projection(driver, "edge-owner"))
                with common.connect() as db:
                    status = db.execute(
                        "SELECT status FROM memory_outbox WHERE memory_id=?", (memory["id"],),
                    ).fetchone()["status"]
                edges, _, _ = await driver.execute_query(
                    "MATCH ()-[e:RELATES_TO {uuid:$uuid}]->() RETURN count(e) AS count",
                    uuid=f"edge:edge-owner:{memory['id']}",
                )
                self.assertNotEqual(status, "projected")
                self.assertEqual(edges[0]["count"], 0)
            finally:
                await driver.close()

        asyncio.run(verify())

    def test_app_adapter_projects_receipt_retries_and_deletes_memory_from_isolated_graph(self):
        async def verify():
            driver = await memory_projection.open_graph_driver(Path(self.temp_data.name) / "isolated-graph.rl")
            try:
                memory = create_memory(MemoryInput(content="用户偏好低噪音环境", memory_type="semantic"))
                self.assertTrue(await memory_projection.process_next_projection(driver, "test-owner"))
                with common.connect() as db:
                    first = db.execute("SELECT * FROM memory_outbox WHERE memory_id=?", (memory["id"],)).fetchone()
                self.assertEqual(first["status"], "projected")

                payload = json.loads(first["payload_json"])
                task = {**dict(first), "operation_id": first["operation_id"]}
                self.assertEqual(await memory_projection.apply_projection(driver, task, "test-owner"), "already_applied")
                fact_uuid = f"memory:test-owner:{memory['id']}"
                facts, _, _ = await driver.execute_query(
                    "MATCH (n:Entity:MemoryFact {uuid:$uuid}) RETURN n.summary AS content", uuid=fact_uuid,
                )
                self.assertEqual(facts, [{"content": payload["content"]}])

                edit_memory(memory["id"], MemoryInput(content="用户偏好安静的海边", memory_type="semantic"))
                self.assertTrue(await memory_projection.process_next_projection(driver, "test-owner"))
                with common.connect() as db:
                    latest = db.execute(
                        "SELECT * FROM memory_outbox WHERE memory_id=? ORDER BY created_at DESC,id DESC LIMIT 1",
                        (memory["id"],),
                    ).fetchone()
                latest_payload = json.loads(latest["payload_json"])
                task = {**dict(latest), "operation_id": latest["operation_id"]}
                updated, _, _ = await driver.execute_query(
                    "MATCH (n:Entity:MemoryFact {uuid:$uuid}) RETURN n.summary AS content", uuid=fact_uuid,
                )
                self.assertEqual(updated, [{"content": "用户偏好安静的海边"}])
                await memory_projection.apply_projection(driver, task, "other-owner")

                delete_memory(memory["id"])
                self.assertTrue(await memory_projection.process_next_projection(driver, "test-owner"))
                removed, _, _ = await driver.execute_query(
                    "MATCH (n:Entity:MemoryFact {uuid:$uuid}) RETURN count(n) AS count", uuid=fact_uuid,
                )
                self.assertEqual(removed[0]["count"], 0)
                other_owner_fact, _, _ = await driver.execute_query(
                    "MATCH (n:Entity:MemoryFact {uuid:$uuid}) RETURN n.summary AS content",
                    uuid=f"memory:other-owner:{memory['id']}",
                )
                self.assertEqual(other_owner_fact, [{"content": latest_payload["content"]}])
            finally:
                await driver.close()

        asyncio.run(verify())
