import unittest

from editorial import complete_exchange, apply_review, choose_distinct, editorial_pool, protect_speech


class EditorialTests(unittest.TestCase):
    def test_related_leads_keep_setup_and_response_in_one_export(self):
        leads = [{"time_ms": 23000, "cue": "visual reveal"}, {"time_ms": 30000, "cue": "laughter"}]
        original = {"start_ms": 0, "end_ms": 32800, "score": 71, "excerpt": ""}
        result = choose_distinct(editorial_pool(65000, [], [original], leads))
        self.assertEqual(len(result), 1)
        self.assertEqual((result[0]["start_ms"], result[0]["end_ms"]), (11000, 45000))
        self.assertEqual(original["score"], 71)

    def test_long_answer_finishes_before_the_next_question(self):
        words = [[1000, 1700, "Why?"], [2200, 2800, "Well,"]]
        words.extend([[i, i+500, "then"] for i in range(3000, 72000, 800)])
        words.extend([[72300, 73000, "home."], [74900, 75600, "When?"]])
        seed = {"start_ms": 1000, "end_ms": 32000, "payoff_ms": 17000}
        cut = complete_exchange(seed, words, 100000, [])
        self.assertLessEqual(cut["start_ms"], 1000)
        self.assertGreaterEqual(cut["end_ms"], 73000)
        self.assertLess(cut["end_ms"], 74900)
        self.assertLessEqual(cut["end_ms"]-cut["start_ms"], 90000)

    def test_protect_speech_respects_review_bounds_and_keeps_complete_words(self):
        words = [[1000, 1300, "First"], [1350, 1760, "word."], [17900, 18490, "Last."]]
        self.assertEqual(protect_speech(words, 1450, 18200, 0, 19000, 60000), (1000, 18490))
        self.assertEqual(protect_speech(words, 1450, 18200, 1350, 18300, 60000), (1350, 18200))

    def test_review_validates_times_and_keeps_local_candidate_on_invalid_output(self):
        local = {"start_ms": 1000, "end_ms": 21000, "score": 70, "excerpt": ""}
        review = {
            "verdict": "keep",
            "start_ms": 2000,
            "payoff_ms": 13000,
            "end_ms": 22500,
            "score": 88,
            "title": "The reveal",
            "reason": "The result lands visibly.",
        }
        self.assertEqual(apply_review(review, local, [], 0, 25000)["payoff_ms"], 13000)
        for malformed in (
            None,
            {**review, "end_ms": 25001},
            {**review, "payoff_ms": True},
            {**review, "end_ms": 10000},
        ):
            self.assertIs(apply_review(malformed, local, [], 0, 25000), local)
        self.assertIsNone(
            apply_review({"verdict": "reject", "reason": "Title card only."}, local, [], 0, 25000)
        )
