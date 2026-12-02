from unittest import TestCase
from unittest.mock import patch

from companion import common
from companion.chat_retrieval import retrieval_query


class RetrievalTopicTests(TestCase):
    def test_multiple_followups_reuse_only_the_latest_topic(self):
        history = [{"role": "user", "content": text} for text in ["健康", "旅行", "那个怎么样"]]
        with patch.object(common.jieba, "cut", side_effect=lambda text: text.split()):
            self.assertEqual(retrieval_query("继续", history), "旅行")

    def test_material_request_is_a_topic_boundary_not_a_path_back_to_private_topic(self):
        history = [{"role": "user", "content": text} for text in ["健康", "总结 https://example.com/a", "再试试"]]
        with patch.object(common.jieba, "cut", side_effect=lambda text: text.split()):
            self.assertEqual(retrieval_query("继续", history), "")

    def test_followup_word_with_a_new_topic_does_not_restore_old_topic(self):
        history = [{"role": "user", "content": "健康"}]
        with patch.object(common.jieba, "cut", side_effect=lambda text: text.split()):
            self.assertEqual(retrieval_query("刚才说的旅行", history), "刚才说的旅行")
