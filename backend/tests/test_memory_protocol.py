import unittest

from companion.memory_protocol import parse_agent_response, pending_memory_merge_instructions


class MemoryProtocolTests(unittest.TestCase):
    def test_explicit_low_risk_first_person_fact_is_marked_for_automatic_memory(self) -> None:
        parsed = parse_agent_response(
            '{"reply":"明白。","memory_candidates":[{"content":"用户喜欢简洁的回复","memory_type":"semantic",'
            '"importance":3,"sensitivity":"normal","evidence":"我喜欢简洁的回复，以后也按这个来。",'
            '"rationale":"稳定偏好","topic":"沟通偏好"}]}',
            "我喜欢简洁的回复，以后也按这个来。",
        )

        self.assertTrue(parsed["memory_candidates"][0]["auto_save"])

    def test_negated_quoted_hypothetical_future_or_ambiguous_evidence_is_not_confirmed(self) -> None:
        cases = [
            ("我不喜欢简洁回复。", "用户喜欢简洁回复"),
            ("我朋友说：‘我喜欢简洁回复。’", "用户喜欢简洁回复"),
            ("我朋友喜欢简洁回复。", "用户喜欢简洁回复"),
            ("我弟弟喜欢简洁回复。", "用户喜欢简洁回复"),
            ("我对象喜欢简洁回复。", "用户喜欢简洁回复"),
            ("我们喜欢简洁回复。", "用户喜欢简洁回复"),
            ("我和伴侣喜欢简洁回复。", "用户喜欢简洁回复"),
            ("我觉得我喜欢简洁回复。", "用户喜欢简洁回复"),
            ("我想搬去上海。", "用户想搬去上海"),
            ("我现在更喜欢茶。", "用户喜欢茶"),
            ("我以前喜欢咖啡，现在喜欢茶。", "用户喜欢茶"),
            ("如果我喜欢简洁回复，以后可以这样。", "用户喜欢简洁回复"),
            ("我打算明年搬去上海。", "用户住在上海"),
            ("他喜欢简洁回复。", "用户喜欢简洁回复"),
        ]
        for evidence, content in cases:
            with self.subTest(evidence=evidence):
                parsed = parse_agent_response(
                    __import__("json").dumps({
                        "reply": "收到。",
                        "memory_candidates": [{
                            "content": content, "memory_type": "semantic", "importance": 3,
                            "sensitivity": "normal", "evidence": evidence,
                            "rationale": "偏好", "topic": "偏好",
                        }],
                    }, ensure_ascii=False),
                    evidence,
                )
                self.assertFalse(parsed["memory_candidates"] and parsed["memory_candidates"][0]["auto_save"])

    def test_auto_confirmation_rejects_evidence_clipped_from_quoted_or_attributed_message(self) -> None:
        evidence = "我喜欢简洁回复"
        messages = [
            "我朋友说：我喜欢简洁回复。",
            "我老婆说我喜欢简洁回复。",
            "我爸爸告诉我，我喜欢简洁回复。",
            "他说‘我喜欢简洁回复’。",
            "我觉得我喜欢简洁回复。",
            "我不确定我喜欢简洁回复。",
        ]
        for message in messages:
            with self.subTest(message=message):
                parsed = parse_agent_response(
                    __import__("json").dumps({
                        "reply": "收到。",
                        "memory_candidates": [{
                            "content": "用户喜欢简洁回复", "memory_type": "semantic", "importance": 3,
                            "sensitivity": "normal", "evidence": evidence,
                            "rationale": "偏好", "topic": "偏好",
                        }],
                    }, ensure_ascii=False),
                    message,
                )
                self.assertFalse(parsed["memory_candidates"][0]["auto_save"])

        for message in ("我喜欢喝茶？并不是。", "我喜欢喝茶吗？你是不是记错了？"):
            parsed = parse_agent_response(
                __import__("json").dumps({
                    "reply": "收到。",
                    "memory_candidates": [{
                        "content": "用户喜欢喝茶", "memory_type": "semantic", "importance": 3,
                        "sensitivity": "normal", "evidence": "我喜欢喝茶",
                        "rationale": "偏好", "topic": "偏好",
                    }],
                }, ensure_ascii=False),
                message,
            )
            with self.subTest(message=message):
                self.assertFalse(parsed["memory_candidates"][0]["auto_save"])

        direct_after_contrast = parse_agent_response(
            __import__("json").dumps({
                "reply": "收到。",
                "memory_candidates": [{
                    "content": "用户喜欢简洁回复", "memory_type": "semantic", "importance": 3,
                    "sensitivity": "normal", "evidence": evidence,
                    "rationale": "偏好", "topic": "偏好",
                }],
            }, ensure_ascii=False),
            "我不喜欢冗长回复，但是我喜欢简洁回复。",
        )
        self.assertTrue(direct_after_contrast["memory_candidates"][0]["auto_save"])

    def test_extracted_candidates_do_not_receive_automatic_sensitivity_labels(self) -> None:
        evidence = "我正在接受抑郁症治疗。"
        for declared in ("normal", "sensitive", "private", "unknown", None):
            with self.subTest(declared=declared):
                candidate = {
                    "content": "用户正在接受抑郁症治疗", "memory_type": "semantic",
                    "importance": 3, "evidence": evidence,
                    "rationale": "健康信息", "topic": "健康",
                }
                if declared is not None:
                    candidate["sensitivity"] = declared
                parsed = parse_agent_response(
                    __import__("json").dumps({
                        "reply": "谢谢你告诉我。",
                        "memory_candidates": [candidate],
                    }, ensure_ascii=False),
                    evidence,
                )

                self.assertEqual(parsed["memory_candidates"][0]["sensitivity"], "normal")
                self.assertTrue(parsed["memory_candidates"][0]["auto_save"])

    def test_candidate_limit_reports_overflow_instead_of_silently_truncating(self) -> None:
        candidates = [{
            "content": f"candidate-{index}", "memory_type": "semantic", "importance": 3,
            "sensitivity": "normal", "evidence": "我明确说过这件事。", "rationale": "", "topic": "",
        } for index in range(35)]
        parsed = parse_agent_response(
            __import__("json").dumps({"reply": "收到。", "memory_candidates": candidates}, ensure_ascii=False),
            "我明确说过这件事。",
        )

        self.assertEqual(len(parsed["memory_candidates"]), 32)
        self.assertEqual(parsed["candidate_overflow"], 3)

    def test_truncated_memory_envelope_keeps_the_complete_reply_and_discards_candidates(self) -> None:
        parsed = parse_agent_response(
            '{"reply":"可以先看看纸张和页数，再决定去哪里印。","memory_candidates":[{"content":"',
            "我想做一本照片册。",
        )

        self.assertEqual(parsed["reply"], "可以先看看纸张和页数，再决定去哪里印。")
        self.assertEqual(parsed["memory_candidates"], [])

    def test_merge_instruction_combines_one_ongoing_subject_into_a_topic_memory(self) -> None:
        prompt = pending_memory_merge_instructions([
            {"id": "candidate-1", "content": "A November trip to northern Xinjiang", "memory_type": "working"},
        ])

        self.assertIn("同一持续事项", prompt)
        self.assertIn("整合为一条主题记忆", prompt)
        self.assertNotIn("共同主题本身不足以合并", prompt)
