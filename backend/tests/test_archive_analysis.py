import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from companion import common
from companion.archive_analysis_routes import (
    CandidateDecision, call_analysis_provider, decide_archive_memory_candidate, run_archive_analysis,
)
from companion.archive_memory_extraction import extract_session_archive_candidates
from companion.archive_retry import claim_due_archive_analysis_retries
from companion.archive_organization_routes import (
    candidate_batches, claim_queued_candidate_organizations, decide_candidate_group, parse_organization_groups,
    queue_candidate_organization,
)
from companion.memory_routes import list_memories
from companion.providers import ProviderStatus
from tests.support import ApiFeatureTestCase


class ArchiveAnalysisFeatureTests(ApiFeatureTestCase):
    def test_archive_extraction_merges_rephrased_preference_and_keeps_distinct_same_topic_preference(self) -> None:
        timestamp = common.now()
        job_id = str(uuid.uuid4())
        messages = [
            "我希望 AI 不要只是顺着我说，也要有自己的判断。",
            "填充档案消息。", "填充档案消息。", "填充档案消息。",
            "填充档案消息。", "填充档案消息。",
            "我也希望 AI 能直接指出我的推理漏洞，并给出具体建议。",
            "我喜欢回答简洁，不要展开太多背景。",
            "填充档案消息。", "填充档案消息。", "填充档案消息。", "填充档案消息。",
            "我希望指出问题时，也能给出可以执行的改进方法。",
        ]
        with common.connect() as db:
            db.execute(
                "INSERT INTO archive_imports(id,source_platform,expected_parts,created_at,updated_at) VALUES ('dedupe-archive','test',1,?,?)",
                (timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO sessions(id,title,created_at,updated_at,origin,source_platform,import_id,source_conversation_id) "
                "VALUES ('dedupe-session','AI 沟通偏好',?,?,'imported','test','dedupe-archive','conversation-dedupe')",
                (timestamp, timestamp),
            )
            for sequence, content in enumerate(messages, start=1):
                db.execute(
                    "INSERT INTO messages(id,session_id,role,content,speaker,created_at,sequence,source_message_id,source_timestamp) "
                    "VALUES (?,?, 'user', ?, 'user', ?, ?, ?, ?)",
                    (f"dedupe-message-{sequence}", "dedupe-session", content, timestamp, sequence, f"source-{sequence}", timestamp),
                )
            db.execute(
                "INSERT INTO archive_analysis_jobs(id,archive_id,session_id,status,created_at,updated_at) "
                "VALUES (?, 'dedupe-archive', 'dedupe-session', 'processing', ?, ?)",
                (job_id, timestamp, timestamp),
            )

        async def provider(_job_id: str, _prompt: str, raw_payload: str) -> str:
            request = json.loads(raw_payload)
            if request["messages"][0]["message_id"] == "dedupe-message-13":
                existing = next(
                    item for item in request["existing_candidates"] if "独立判断" in item["content"]
                )
                candidates = [{
                    "source_key": "dedupe-message-13:1", "message_id": "dedupe-message-13",
                    "merge_candidate_id": existing["id"],
                    "content": "用户希望 AI 不只顺着自己说，也要独立判断、指出推理漏洞、给出具体建议和可执行的改进方法。",
                    "topic": "AI 沟通偏好", "memory_type": "semantic", "evidence_type": "preference",
                    "sensitivity": "normal", "importance": 4,
                }]
            elif request.get("existing_candidates"):
                existing = next(
                    item for item in request["existing_candidates"] if "独立判断" in item["content"]
                )
                candidates = [
                    {
                        "source_key": "dedupe-message-7:1", "message_id": "dedupe-message-7",
                        "content": "用户希望 AI 不只是顺着自己说，也要有独立判断。",
                        "topic": "AI 沟通偏好", "memory_type": "semantic", "evidence_type": "preference",
                        "sensitivity": "normal", "importance": 4,
                    },
                    {
                        "source_key": "dedupe-message-8:1", "message_id": "dedupe-message-8",
                        "content": "用户喜欢简洁回答，不希望展开太多背景。",
                        "topic": "AI 沟通偏好", "memory_type": "semantic", "evidence_type": "preference",
                        "sensitivity": "normal", "importance": 3,
                    },
                ]
            else:
                candidates = [{
                    "source_key": "dedupe-message-1:1", "message_id": "dedupe-message-1",
                    "content": "用户希望 AI 不只是顺着自己说，也要有独立判断。",
                    "topic": "AI 沟通偏好", "memory_type": "semantic", "evidence_type": "preference",
                    "sensitivity": "normal", "importance": 3,
                }]
            return json.dumps({"candidates": candidates}, ensure_ascii=False)

        asyncio.run(extract_session_archive_candidates(
            job_id, "dedupe-archive", "dedupe-session", "AI 沟通偏好", "test", 0, 0, provider,
        ))

        with common.connect() as db:
            candidates = db.execute(
                "SELECT content,source_refs FROM archive_memory_candidates WHERE job_id=? ORDER BY created_at,id",
                (job_id,),
            ).fetchall()
        self.assertEqual(len(candidates), 2)
        merged = next(row for row in candidates if "推理漏洞" in row["content"])
        self.assertIn("独立判断", merged["content"])
        self.assertIn("具体建议", merged["content"])
        self.assertIn("可执行的改进方法", merged["content"])
        refs = json.loads(merged["source_refs"])
        self.assertEqual(len(refs), 3)
        self.assertEqual(
            {ref["message_id"] for ref in refs},
            {"dedupe-message-1", "dedupe-message-7", "dedupe-message-13"},
        )
        self.assertTrue(any("简洁回答" in row["content"] for row in candidates))

    def test_archive_memory_candidates_come_from_typed_extractor_not_summary_model(self) -> None:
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
        summary_response = json.dumps({"summary": "用户聊到旅行"}, ensure_ascii=False)
        extraction_response = json.dumps({"candidates": [{
            "source_key": "graph-user-message:1", "message_id": "graph-user-message",
            "content": "用户在一次旅行中独自出行。", "topic": "旅行经历", "memory_type": "episodic",
            "evidence_type": "subjective_experience", "importance": 3, "sensitivity": "sensitive",
            "rationale": "独立记录一项经历，待用户核对。",
        }]}, ensure_ascii=False)

        with patch(
            "companion.archive_analysis_routes.call_analysis_provider_with_retry",
            new=AsyncMock(side_effect=[summary_response, extraction_response]),
        ) as provider:
            asyncio.run(run_archive_analysis(job_id))

        with common.connect() as db:
            candidates = db.execute(
                "SELECT content,memory_type,source_refs,status FROM archive_memory_candidates WHERE job_id=?", (job_id,),
            ).fetchall()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["content"], "用户在一次旅行中独自出行。")
        self.assertEqual(candidates[0]["memory_type"], "episodic")
        self.assertEqual(candidates[0]["status"], "pending")
        refs = json.loads(candidates[0]["source_refs"])
        self.assertEqual(refs[0]["message_id"], "graph-user-message")
        self.assertEqual(refs[0]["archive_id"], "graph-archive")
        self.assertEqual(provider.await_count, 2)
        self.assertEqual(provider.await_args_list[1].args[0], job_id)
        self.assertIn('"message_id": "graph-user-message"', provider.await_args_list[1].args[2])

    def test_archive_analysis_does_not_silently_truncate_candidates_after_eight(self) -> None:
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
            "source_key": "limit-user-message:1", "message_id": "limit-user-message",
            "content": f"Graphiti 候选 {index}", "topic": "测试",
            "memory_type": "semantic", "evidence_type": "explicit_fact", "importance": 3,
            "sensitivity": "sensitive", "rationale": "验证候选无静默截断。",
        } for index in range(1, 10)]

        with (
            patch(
                "companion.archive_analysis_routes.call_analysis_provider_with_retry",
                new=AsyncMock(side_effect=['{"summary":"候选上限测试"}', json.dumps({"candidates": candidates}, ensure_ascii=False)]),
            ),
        ):
            asyncio.run(run_archive_analysis(job_id))

        with common.connect() as db:
            saved_candidates = db.execute(
                "SELECT content FROM archive_memory_candidates WHERE job_id=? ORDER BY rowid", (job_id,),
            ).fetchall()
        self.assertEqual(len(saved_candidates), 9)
        self.assertEqual([item["content"] for item in saved_candidates], [f"Graphiti 候选 {index}" for index in range(1, 10)])

    def test_candidate_extraction_checkpoints_each_bounded_batch_and_resumes_after_visible_failure(self) -> None:
        timestamp = common.now()
        job_id = str(uuid.uuid4())
        with common.connect() as db:
            db.execute(
                "INSERT INTO archive_imports(id,source_platform,expected_parts,created_at,updated_at) VALUES ('batch-archive','test',1,?,?)",
                (timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO sessions(id,title,created_at,updated_at,origin,source_platform,import_id,source_conversation_id) "
                "VALUES ('batch-session','批次检查点测试',?,?,'imported','test','batch-archive','batch-conversation')",
                (timestamp, timestamp),
            )
            for sequence in range(1, 8):
                db.execute(
                    "INSERT INTO messages(id,session_id,role,content,speaker,created_at,sequence,source_message_id,source_timestamp) "
                    "VALUES (?,?, 'user', ?, 'user', ?, ?, ?, ?)",
                    (f"batch-message-{sequence}", "batch-session", f"用户原话 {sequence}", timestamp, sequence, f"source-{sequence}", timestamp),
                )
            db.execute(
                "INSERT INTO archive_analysis_jobs(id,archive_id,session_id,status,created_at,updated_at) VALUES (?, 'batch-archive', 'batch-session', 'queued', ?, ?)",
                (job_id, timestamp, timestamp),
            )

        first_batch = {"candidates": [{
            "source_key": f"batch-message-{sequence}:1", "message_id": f"batch-message-{sequence}",
            "topic": "批次测试", "content": f"保留的候选 {sequence}", "memory_type": "episodic",
            "evidence_type": "subjective_experience", "sensitivity": "sensitive",
        } for sequence in range(1, 7)]}
        with patch(
            "companion.archive_analysis_routes.call_analysis_provider_with_retry",
            new=AsyncMock(side_effect=['{"summary":"已完成摘要"}', json.dumps(first_batch, ensure_ascii=False), RuntimeError("响应格式损坏")]),
        ):
            asyncio.run(run_archive_analysis(job_id))

        with common.connect() as db:
            failed = db.execute(
                "SELECT status,error,checkpoint_sequence,extraction_checkpoint_sequence,extraction_checkpoint_text_part FROM archive_analysis_jobs WHERE id=?",
                (job_id,),
            ).fetchone()
            saved_count = db.execute("SELECT COUNT(*) FROM archive_memory_candidates WHERE job_id=?", (job_id,)).fetchone()[0]
        self.assertEqual(failed["status"], "failed")
        self.assertIn("消息 #7", failed["error"])
        self.assertIn("此前批次已保存", failed["error"])
        self.assertEqual(failed["checkpoint_sequence"], 7)
        self.assertEqual(failed["extraction_checkpoint_sequence"], 6)
        self.assertEqual(saved_count, 6)

        with common.connect() as db:
            db.execute("UPDATE archive_analysis_jobs SET status='queued',error=NULL WHERE id=?", (job_id,))
        final_batch = {"candidates": [{
            "source_key": "batch-message-7:1", "message_id": "batch-message-7",
            "topic": "批次测试", "content": "保留的候选 7", "memory_type": "episodic",
            "evidence_type": "subjective_experience", "sensitivity": "sensitive",
        }]}
        with patch(
            "companion.archive_analysis_routes.call_analysis_provider_with_retry",
            new=AsyncMock(return_value=json.dumps(final_batch, ensure_ascii=False)),
        ) as provider:
            asyncio.run(run_archive_analysis(job_id))

        with common.connect() as db:
            complete = db.execute("SELECT status,extraction_checkpoint_sequence FROM archive_analysis_jobs WHERE id=?", (job_id,)).fetchone()
            saved = db.execute("SELECT content FROM archive_memory_candidates WHERE job_id=? ORDER BY content", (job_id,)).fetchall()
        self.assertEqual(complete["status"], "complete")
        self.assertEqual(complete["extraction_checkpoint_sequence"], 7)
        self.assertEqual(len(saved), 7)
        self.assertEqual(provider.await_count, 1, "摘要和已完成的前六条候选不应再次请求模型")

    def test_imported_archive_extraction_preserves_conservative_sensitivity(self) -> None:
        timestamp = common.now()
        job_id = str(uuid.uuid4())
        with common.connect() as db:
            db.execute(
                "INSERT INTO sessions(id,title,created_at,updated_at) VALUES ('sensitive-history','健康对话',?,?)",
                (timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,speaker,created_at,sequence) "
                "VALUES ('health-message','sensitive-history','user','我正在接受抑郁症治疗','user',?,1)",
                (timestamp,),
            )
            db.execute(
                "INSERT INTO archive_analysis_jobs(id,archive_id,session_id,status,created_at,updated_at) "
                "VALUES (?, 'archive', 'sensitive-history', 'queued', ?, ?)",
                (job_id, timestamp, timestamp),
            )
        model_response = json.dumps({
            "summary": "用户提到正在接受治疗",
            "candidates": [{
                "topic": "健康", "content": "用户正在接受抑郁症治疗", "memory_type": "semantic",
                "evidence_type": "explicit_fact", "importance": 3, "sensitivity": "private",
                "rationale": "用户明确表达", "message_ids": ["health-message"],
            }],
        }, ensure_ascii=False)

        extraction_response = json.dumps({"candidates": [{
                "source_key": "health-message:1", "message_id": "health-message",
                "content": "用户正在接受抑郁症治疗", "topic": "健康 / 接受治疗",
                "memory_type": "semantic", "evidence_type": "inference", "importance": 3,
                "rationale": "逐消息抽取并关联用户原话。", "message_ids": ["health-message"],
                "sensitivity": "private",
            }]}, ensure_ascii=False)
        extraction_response = extraction_response.replace('"message_ids": ["health-message"],', '')
        with patch(
            "companion.archive_analysis_routes.call_analysis_provider_with_retry",
            new=AsyncMock(side_effect=[model_response, extraction_response]),
        ):
            asyncio.run(run_archive_analysis(job_id))

        with common.connect() as db:
            candidate = db.execute(
                "SELECT sensitivity,status FROM archive_memory_candidates WHERE job_id=?", (job_id,),
            ).fetchone()
        self.assertEqual(candidate["sensitivity"], "private")
        self.assertEqual(candidate["status"], "pending")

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

    def test_openai_compatible_archive_analysis_uses_shared_model_api(self) -> None:
        settings = {
            "provider": "openai-compatible", "model": "test-model", "temperature": 0.2,
            "max_tokens": 2400,
        }
        with (
            patch("companion.archive_analysis_routes.read_settings", return_value=settings),
            patch("companion.archive_analysis_routes.keyring.get_password", return_value="test-key"),
            patch("companion.archive_analysis_routes.call_model", new=AsyncMock(return_value="{}")) as model,
        ):
            answer = asyncio.run(call_analysis_provider("job-api", "prompt", "content"))

        self.assertEqual(answer, "{}")
        model.assert_awaited_once()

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

        result = decide_archive_memory_candidate(
            candidate_id, CandidateDecision(action="approve", memory_type="episodic", sensitivity="sensitive"),
        )
        memories = list_memories()

        self.assertEqual(result["id"], candidate_id)
        self.assertEqual(len(memories), 1)
        self.assertEqual(json.loads(memories[0]["source_refs"]), source_refs)
        self.assertEqual(memories[0]["sensitivity"], "sensitive")
        self.assertEqual(memories[0]["memory_type"], "episodic")

    def test_approving_topic_group_is_rejected_because_groups_are_only_classification(self) -> None:
        job_id, group_id = str(uuid.uuid4()), str(uuid.uuid4())
        candidate_ids = [str(uuid.uuid4()) for _ in range(3)]
        items = [
            ("episodic", "用户回忆一次童年事件。", 1),
            ("semantic", "用户认为父母的爱有条件。", 2),
            ("working", "截至当时，用户正在考虑是否寄生活费。", 3),
        ]
        timestamp = common.now()
        with common.connect() as db:
            db.execute(
                "INSERT INTO archive_analysis_jobs(id,archive_id,session_id,status,created_at,updated_at) "
                "VALUES (?, 'group-archive', 'group-session', 'complete', ?, ?)",
                (job_id, timestamp, timestamp),
            )
            refs_by_id = {}
            for candidate_id, (memory_type, content, sequence) in zip(candidate_ids, items):
                refs = [{
                    "archive_id": "group-archive", "session_id": "group-session",
                    "message_id": f"message-{sequence}", "sequence": sequence, "timestamp": "时间未知",
                }]
                refs_by_id[candidate_id] = refs
                db.execute(
                    "INSERT INTO archive_memory_candidates(id,job_id,archive_id,session_id,content,topic,memory_type,evidence_type,importance,sensitivity,rationale,source_refs,status,created_at) "
                    "VALUES (?,?, 'group-archive','group-session',?,'与父母的关系',?,'subjective_experience',3,'normal','逐条审核',?,'pending',?)",
                    (candidate_id, job_id, content, memory_type, json.dumps(refs, ensure_ascii=False), timestamp),
                )
            db.execute(
                "INSERT INTO archive_memory_candidate_organizations(id,job_id,status,groups_json,created_at,updated_at) "
                "VALUES (?,?,'complete',?,?,?)",
                (str(uuid.uuid4()), job_id, json.dumps([{
                    "id": group_id, "topic": "与父母的关系", "candidate_ids": candidate_ids,
                    "status": "pending", "content": "组内复合内容", "memory_type": "semantic",
                    "importance": 3, "sensitivity": "normal", "source_refs": [],
                }], ensure_ascii=False), timestamp, timestamp),
            )

        with self.assertRaises(HTTPException) as error:
            decide_candidate_group(job_id, group_id, {"action": "approve"})

        with common.connect() as db:
            candidate_statuses = db.execute(
                "SELECT id,status,memory_id FROM archive_memory_candidates WHERE job_id=?", (job_id,),
            ).fetchall()
            memory_count = db.execute("SELECT COUNT(*) FROM memories WHERE id IN (?,?,?)", candidate_ids).fetchone()[0]
        self.assertEqual(error.exception.status_code, 422)
        self.assertTrue(all(row["status"] == "pending" and row["memory_id"] is None for row in candidate_statuses))
        self.assertEqual(memory_count, 0)

    def test_candidate_approval_rolls_back_status_claim_if_memory_write_fails(self) -> None:
        job_id, candidate_id = str(uuid.uuid4()), str(uuid.uuid4())
        timestamp = common.now()
        with common.connect() as db:
            db.execute(
                "INSERT INTO archive_analysis_jobs(id,archive_id,session_id,status,created_at,updated_at) VALUES (?, 'archive', 'session', 'complete', ?, ?)",
                (job_id, timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO archive_memory_candidates(id,job_id,archive_id,session_id,content,memory_type,evidence_type,importance,sensitivity,rationale,source_refs,status,created_at) "
                "VALUES (?,?,'archive','session','原候选','semantic','explicit_fact',3,'sensitive','核验', '[]','pending',?)",
                (candidate_id, job_id, timestamp),
            )
            db.execute(
                "CREATE TRIGGER reject_test_memory_write BEFORE INSERT ON memories BEGIN SELECT RAISE(ABORT,'forced write failure'); END"
            )

        with self.assertRaises(Exception):
            decide_archive_memory_candidate(candidate_id, CandidateDecision(
                action="approve", content="用户编辑后的候选", memory_type="semantic", sensitivity="normal",
            ))

        with common.connect() as db:
            candidate = db.execute("SELECT status,memory_id FROM archive_memory_candidates WHERE id=?", (candidate_id,)).fetchone()
            memories = db.execute("SELECT COUNT(*) FROM memories WHERE id=?", (candidate_id,)).fetchone()[0]
            db.execute("DROP TRIGGER reject_test_memory_write")
        self.assertEqual(tuple(candidate), ("pending", None))
        self.assertEqual(memories, 0)

    def test_candidate_approval_requires_explicit_memory_type_and_sensitivity(self) -> None:
        job_id, candidate_id = str(uuid.uuid4()), str(uuid.uuid4())
        timestamp = common.now()
        with common.connect() as db:
            db.execute(
                "INSERT INTO archive_analysis_jobs(id,archive_id,session_id,status,created_at,updated_at) VALUES (?, 'archive', 'session', 'complete', ?, ?)",
                (job_id, timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO archive_memory_candidates(id,job_id,archive_id,session_id,content,memory_type,evidence_type,sensitivity,rationale,status,created_at) "
                "VALUES (?,?,'archive','session','需复核的内容','semantic','inference','sensitive','待核对','pending',?)",
                (candidate_id, job_id, timestamp),
            )

        with self.assertRaises(HTTPException) as error:
            decide_archive_memory_candidate(candidate_id, CandidateDecision(action="approve"))

        with common.connect() as db:
            status = db.execute("SELECT status FROM archive_memory_candidates WHERE id=?", (candidate_id,)).fetchone()["status"]
            count = db.execute("SELECT COUNT(*) FROM memories WHERE id=?", (candidate_id,)).fetchone()[0]
        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(status, "pending")
        self.assertEqual(count, 0)

    def test_repeat_candidate_approval_does_not_overwrite_existing_memory(self) -> None:
        job_id, candidate_id = str(uuid.uuid4()), str(uuid.uuid4())
        timestamp = common.now()
        with common.connect() as db:
            db.execute(
                "INSERT INTO archive_analysis_jobs(id,archive_id,session_id,status,created_at,updated_at) VALUES (?, 'archive', 'session', 'complete', ?, ?)",
                (job_id, timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO archive_memory_candidates(id,job_id,archive_id,session_id,content,memory_type,evidence_type,sensitivity,rationale,status,memory_id,created_at) "
                "VALUES (?,?,'archive','session','stale candidate','semantic','explicit_fact','normal','已审核','approved',?,?)",
                (candidate_id, job_id, candidate_id, timestamp),
            )
            db.execute(
                "INSERT INTO memories(id,content,memory_type,importance,source,confirmation,sensitivity,created_at,updated_at,source_refs,status,topic_id) "
                "VALUES (?,'当前已编辑版本','episodic',4,'用户编辑','confirmed','private',?,?, '[]','active','uncategorized')",
                (candidate_id, timestamp, timestamp),
            )

        result = decide_archive_memory_candidate(candidate_id, CandidateDecision(
            action="approve", content="过期标签页的旧内容", memory_type="semantic", sensitivity="normal",
        ))

        with common.connect() as db:
            memory = db.execute("SELECT content,memory_type,sensitivity FROM memories WHERE id=?", (candidate_id,)).fetchone()
        self.assertEqual(result["content"], "当前已编辑版本")
        self.assertEqual(tuple(memory), ("当前已编辑版本", "episodic", "private"))

    def test_rejecting_group_with_stale_candidate_state_rolls_back_all_group_updates(self) -> None:
        job_id, group_id = str(uuid.uuid4()), str(uuid.uuid4())
        candidate_ids = [str(uuid.uuid4()), str(uuid.uuid4())]
        timestamp = common.now()
        with common.connect() as db:
            db.execute(
                "INSERT INTO archive_analysis_jobs(id,archive_id,session_id,status,created_at,updated_at) VALUES (?, 'archive', 'session', 'complete', ?, ?)",
                (job_id, timestamp, timestamp),
            )
            for candidate_id, status in zip(candidate_ids, ("pending", "approved")):
                db.execute(
                    "INSERT INTO archive_memory_candidates(id,job_id,archive_id,session_id,content,memory_type,evidence_type,sensitivity,rationale,status,created_at) "
                    "VALUES (?,?,'archive','session','候选','semantic','inference','sensitive','核验',?,?)",
                    (candidate_id, job_id, status, timestamp),
                )
            db.execute(
                "INSERT INTO archive_memory_candidate_organizations(id,job_id,status,groups_json,created_at,updated_at) VALUES (?,?,'complete',?,?,?)",
                (str(uuid.uuid4()), job_id, json.dumps([{
                    "id": group_id, "topic": "主题", "candidate_ids": candidate_ids, "status": "pending",
                }]), timestamp, timestamp),
            )

        with self.assertRaises(HTTPException) as error:
            decide_candidate_group(job_id, group_id, {"action": "reject"})

        with common.connect() as db:
            statuses = db.execute("SELECT status FROM archive_memory_candidates WHERE job_id=? ORDER BY id", (job_id,)).fetchall()
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(sorted(row["status"] for row in statuses), ["approved", "pending"])
