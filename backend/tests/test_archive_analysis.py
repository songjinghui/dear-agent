import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from companion import common
from companion.archive_analysis_routes import CandidateDecision, call_analysis_provider, decide_archive_memory_candidate, run_archive_analysis
from companion.archive_retry import claim_due_archive_analysis_retries
from companion.archive_organization_routes import (
    candidate_batches, claim_queued_candidate_organizations, parse_organization_groups,
    queue_candidate_organization,
)
from companion.memory_routes import list_memories
from companion.providers import ProviderStatus
from tests.support import ApiFeatureTestCase


class ArchiveAnalysisFeatureTests(ApiFeatureTestCase):
    def test_archive_memory_candidates_come_from_graphiti_not_summary_model(self) -> None:
        timestamp = common.now()
        job_id = str(uuid.uuid4())
        with common.connect() as db:
            db.execute(
                "INSERT INTO archive_imports(id,source_platform,expected_parts,created_at,updated_at) VALUES ('graph-archive','test',1,?,?)",
                (timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO sessions(id,title,created_at,updated_at,origin,source_platform,import_id,source_conversation_id) "
                "VALUES ('graph-session','旅行记录',?,?,'imported','test','graph-archive','conversation-1')",
                (timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,speaker,created_at,sequence,source_message_id,source_timestamp) "
                "VALUES ('graph-user-message','graph-session','user','我喜欢独自旅行','user',?,1,'source-1',?)",
                (timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO archive_analysis_jobs(id,archive_id,session_id,status,created_at,updated_at) "
                "VALUES (?, 'graph-archive', 'graph-session', 'queued', ?, ?)",
                (job_id, timestamp, timestamp),
            )
        model_response = json.dumps({
            "summary": "用户聊到旅行",
            "candidates": [{
                "content": "不能保存这条由摘要模型生成的记忆", "memory_type": "semantic",
                "evidence_type": "preference", "message_ids": ["graph-user-message"],
            }],
        }, ensure_ascii=False)
        graph_facts = [{
            "content": "用户偏好独自旅行", "topic": "旅行偏好", "memory_type": "semantic",
            "evidence_type": "inference", "importance": 3,
            "rationale": "Graphiti 从用户原话抽取，待用户核对。",
            "message_ids": ["graph-user-message"],
        }]

        with (
            patch(
                "companion.archive_analysis_routes.call_analysis_provider_with_retry",
                new=AsyncMock(return_value=model_response),
            ),
            patch(
                "companion.archive_analysis_routes.extract_archive_memory_candidates",
                new=AsyncMock(return_value=graph_facts), create=True,
            ) as extract,
        ):
            asyncio.run(run_archive_analysis(job_id))

        with common.connect() as db:
            candidates = db.execute(
                "SELECT content,source_refs,status FROM archive_memory_candidates WHERE job_id=?", (job_id,),
            ).fetchall()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["content"], "用户偏好独自旅行")
        self.assertEqual(candidates[0]["status"], "pending")
        refs = json.loads(candidates[0]["source_refs"])
        self.assertEqual(refs[0]["message_id"], "graph-user-message")
        self.assertEqual(refs[0]["archive_id"], "graph-archive")
        extract.assert_awaited_once()

    def test_archive_analysis_persists_at_most_eight_graphiti_candidates_per_chunk(self) -> None:
        timestamp = common.now()
        job_id = str(uuid.uuid4())
        with common.connect() as db:
            db.execute(
                "INSERT INTO archive_imports(id,source_platform,expected_parts,created_at,updated_at) VALUES ('limit-archive','test',1,?,?)",
                (timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO sessions(id,title,created_at,updated_at,origin,source_platform,import_id,source_conversation_id) "
                "VALUES ('limit-session','候选上限测试',?,?,'imported','test','limit-archive','conversation-limit')",
                (timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,speaker,created_at,sequence,source_message_id,source_timestamp) "
                "VALUES ('limit-user-message','limit-session','user','我喜欢按计划安排生活','user',?,1,'source-limit',?)",
                (timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO archive_analysis_jobs(id,archive_id,session_id,status,created_at,updated_at) "
                "VALUES (?, 'limit-archive', 'limit-session', 'queued', ?, ?)",
                (job_id, timestamp, timestamp),
            )
        candidates = [{
            "content": f"Graphiti 候选 {index}", "topic": "测试",
            "memory_type": "semantic", "evidence_type": "explicit_fact", "importance": 3,
            "rationale": "用于验证每块候选数量上限。", "message_ids": ["limit-user-message"],
        } for index in range(1, 10)]

        with (
            patch(
                "companion.archive_analysis_routes.call_analysis_provider_with_retry",
                new=AsyncMock(return_value='{"summary":"候选上限测试"}'),
            ),
            patch(
                "companion.archive_analysis_routes.extract_archive_memory_candidates",
                new=AsyncMock(return_value=candidates),
            ),
        ):
            asyncio.run(run_archive_analysis(job_id))

        with common.connect() as db:
            saved_candidates = db.execute(
                "SELECT content FROM archive_memory_candidates WHERE job_id=? ORDER BY rowid", (job_id,),
            ).fetchall()
        self.assertEqual(len(saved_candidates), 8)
        self.assertEqual([item["content"] for item in saved_candidates], [f"Graphiti 候选 {index}" for index in range(1, 9)])

    def test_archive_analysis_uses_selected_cli_provider(self) -> None:
        class RecordingProvider:
            display_name = "Codex Agent"

            def __init__(self) -> None:
                self.context = None

            def status(self) -> ProviderStatus:
                return ProviderStatus(available=True, authenticated=True)

            async def run_turn(self, context, on_delta) -> str:
                self.context = context
                return '{"summary":"本地 CLI 分析完成"}'

        provider = RecordingProvider()
        with (
            patch("companion.archive_analysis_routes.read_settings", return_value={"provider": "codex-app-server"}),
            patch.object(common.cli_providers, "get", return_value=provider),
        ):
            answer = asyncio.run(call_analysis_provider("job-123", "分析提示词", "导入的会话内容"))

        self.assertEqual(answer, '{"summary":"本地 CLI 分析完成"}')
        self.assertIsNotNone(provider.context)
        self.assertEqual(provider.context.session_id, "archive-analysis:job-123")
        self.assertEqual(provider.context.prompt, "分析提示词")
        self.assertEqual(provider.context.content, "导入的会话内容")
        self.assertEqual(provider.context.prior_history, [])

    def test_organization_batches_fit_limit_and_preserve_all_candidates(self) -> None:
        candidates = [{"id": str(index), "topic": "主题", "content": "x" * 3000} for index in range(3)]
        batches = candidate_batches(candidates, max_chars=8000)
        self.assertTrue(all(sum(len(item["content"]) + 100 for item in batch) <= 8000 for batch in batches))
        self.assertEqual([item["id"] for batch in batches for item in batch], ["0", "1", "2"])

    def test_organization_parser_skips_non_json_prefix(self) -> None:
        result = parse_organization_groups("说明文字 {not json} 结果：{\"groups\":[]}")
        self.assertEqual(result, {"groups": []})

    def test_completed_analysis_automatically_queues_candidate_organization(self) -> None:
        job_id, candidate_id = str(uuid.uuid4()), str(uuid.uuid4())
        timestamp = common.now()
        with common.connect() as db:
            db.execute(
                "INSERT INTO archive_analysis_jobs(id,archive_id,session_id,status,created_at,updated_at) VALUES (?, 'archive', 'session', 'complete', ?, ?)",
                (job_id, timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO archive_memory_candidates(id,job_id,archive_id,session_id,content,memory_type,evidence_type,sensitivity,rationale,created_at) "
                "VALUES (?,?, 'archive','session','用户喜欢提前规划','semantic','preference','normal','明确表达',?)",
                (candidate_id, job_id, timestamp),
            )

        self.assertTrue(queue_candidate_organization(job_id))
        self.assertFalse(queue_candidate_organization(job_id))
        self.assertEqual(claim_queued_candidate_organizations(), [job_id])
        self.assertEqual(claim_queued_candidate_organizations(), [])
        with common.connect() as db:
            status = db.execute("SELECT status FROM archive_memory_candidate_organizations WHERE job_id=?", (job_id,)).fetchone()["status"]
        self.assertEqual(status, "processing")

    def test_due_analysis_retry_is_claimed_once_and_future_retry_waits(self) -> None:
        due_id, future_id = str(uuid.uuid4()), str(uuid.uuid4())
        past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(timespec="seconds")
        future = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat(timespec="seconds")
        with common.connect() as db:
            for job_id, retry_after in ((due_id, past), (future_id, future)):
                db.execute(
                    "INSERT INTO archive_analysis_jobs(id,archive_id,session_id,status,progress,checkpoint_sequence,retry_after,created_at,updated_at) "
                    "VALUES (?, 'archive', 'session', 'waiting_retry', 42, 8, ?, ?, ?)",
                    (job_id, retry_after, common.now(), common.now()),
                )

        self.assertEqual(claim_due_archive_analysis_retries(), [due_id])
        self.assertEqual(claim_due_archive_analysis_retries(), [])
        with common.connect() as db:
            due = db.execute("SELECT status,retry_after,progress,checkpoint_sequence FROM archive_analysis_jobs WHERE id=?", (due_id,)).fetchone()
            future_status = db.execute("SELECT status FROM archive_analysis_jobs WHERE id=?", (future_id,)).fetchone()["status"]
        self.assertEqual(tuple(due), ("queued", None, 42.0, 8))
        self.assertEqual(future_status, "waiting_retry")

    def test_approving_candidate_creates_memory_with_source_reference(self) -> None:
        job_id = str(uuid.uuid4())
        candidate_id = str(uuid.uuid4())
        source_refs = [{
            "archive_id": "import-1", "session_id": "session-1", "message_id": "message-1",
            "sequence": 1, "timestamp": "时间未知",
        }]
        with common.connect() as db:
            db.execute(
                "INSERT INTO archive_analysis_jobs(id,archive_id,session_id,status,created_at,updated_at) VALUES (?,?,?,'complete',?,?)",
                (job_id, "import-1", "session-1", common.now(), common.now()),
            )
            db.execute(
                "INSERT INTO archive_memory_candidates(id,job_id,archive_id,session_id,content,memory_type,evidence_type,importance,sensitivity,rationale,source_refs,status,created_at) "
                "VALUES (?,?,?,?,?,'semantic','preference',4,'normal','用户明确表达偏好',?,'pending',?)",
                (candidate_id, job_id, "import-1", "session-1", "喜欢先听完再讨论建议", json.dumps(source_refs), common.now()),
            )

        result = decide_archive_memory_candidate(candidate_id, CandidateDecision(action="approve"))
        memories = list_memories()

        self.assertEqual(result["id"], candidate_id)
        self.assertEqual(len(memories), 1)
        self.assertEqual(json.loads(memories[0]["source_refs"]), source_refs)
