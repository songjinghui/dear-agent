import asyncio
from unittest.mock import AsyncMock

from companion.context_budget import estimate_message_tokens, input_token_budget
from companion.context_runtime import ContextBudgetExceeded, prepare_direct_api_context
from companion.context_retrieval_budget import fit_retrieval_to_budget
from tests.support import ApiFeatureTestCase


class RetrievalBudgetTests(ApiFeatureTestCase):
    def prepare(self, *, memories=None, archives=None, content="请接着解释刚才的计划。", base="固定规则"):
        history = [
            {"id": "old-user", "sequence": 1, "role": "user", "content": "我们在讨论一个计划。"},
            {"id": "old-answer", "sequence": 2, "role": "assistant", "content": "RECENT_REPLY：先确认时间，再安排准备事项。"},
            {"id": "current", "sequence": 3, "role": "user", "content": content},
        ]
        self.model = AsyncMock(side_effect=AssertionError("short history needs no cloud compaction"))
        return asyncio.run(prepare_direct_api_context(
            settings={"context_window_tokens": 8192, "max_tokens": 1200}, api_key="test-key",
            session_id="isolated-test", current_message_id="current", all_messages=history,
            summary_record={"summary": "", "through_sequence": 0}, session_origin="native",
            base_prompt=base, agent_definition="", memories=memories or [], archived_messages=archives or [],
            call_model=self.model,
        ))

    def assert_fits(self, context):
        self.assertLessEqual(estimate_message_tokens(context.api_messages), input_token_budget(context_window=8192, max_output_tokens=1200))
        self.assertEqual(context.current_message["id"], "current")
        self.assertIn("old-answer", [m["id"] for m in context.prior_history])
        self.model.assert_not_called()

    def test_long_memory_cannot_block_short_input_or_evict_recent_dialogue(self):
        long = {"content": "LONG_MEMORY：" + "很长的背景资料。" * 800, "sensitivity": "sensitive"}
        short = {"content": "SHORT_MEMORY：用户下周有一个约定。", "sensitivity": "normal"}
        context = self.prepare(memories=[long, short])
        self.assert_fits(context)
        self.assertNotIn("LONG_MEMORY", context.system_prompt)
        self.assertIn(short["content"], context.system_prompt)
        self.assertIn("预算", context.system_prompt)

    def test_archives_and_memories_share_one_budget_instead_of_each_taking_the_whole_window(self):
        memory = {"content": "MEMORY：" + "明确事项。" * 60}
        archives = [{"content": "ARCHIVE_" + str(i) + "：" + "历史片段。" * 140} for i in range(12)]
        context = self.prepare(memories=[memory], archives=archives)
        self.assert_fits(context)
        self.assertIn(memory["content"], context.system_prompt)
        self.assertNotIn("ARCHIVE_11", context.system_prompt)

    def test_directly_matched_archive_is_not_evicted_by_less_relevant_memories(self):
        matched_archive = {
            "content": "ARCHIVE_DIRECT_MATCH：欧洲旅行搭子缺少文化共鸣和主动性。",
            "matched": True,
        }
        memories = [
            {"content": f"MEMORY_{index}：" + "较宽泛的个人背景。" * 90}
            for index in range(8)
        ]
        selected_memories, archives, _notice = fit_retrieval_to_budget(
            memories, [matched_archive], token_budget=400,
        )

        self.assertEqual(archives, [matched_archive])
        self.assertLess(len(selected_memories), len(memories))

    def test_budget_counts_memory_source_metadata_and_does_not_cut_a_fact_in_half(self):
        memory = {"content": "FACT_MUST_REMAIN_WHOLE", "source_refs": [{"message_id": "source-" + str(i) + "x" * 70} for i in range(200)]}
        short = {"content": "A_SMALL_COMPLETE_FACT"}
        context = self.prepare(memories=[memory, short])
        self.assert_fits(context)
        self.assertNotIn(memory["content"], context.system_prompt)
        self.assertIn(short["content"], context.system_prompt)

    def test_truly_oversized_current_input_is_not_silently_cut(self):
        with self.assertRaises(ContextBudgetExceeded):
            self.prepare(content="这段是用户主动提交的长输入。" * 1500)
