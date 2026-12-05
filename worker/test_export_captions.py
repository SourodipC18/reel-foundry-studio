import unittest

from reels import caption_script


class ExportCaptionTests(unittest.TestCase):
    def test_mixed_script_subtitles_use_devanagari_font_and_bound_cues(self):
        text = caption_script([[900, 1700, "नमस्ते."], [1500, 2000, "Hello."]], 0, 3000, 97)
        self.assertIn("Noto Sans Devanagari", text)
        self.assertIn("00:00:00.90,00:00:01.50", text)
        self.assertIn("नमस्ते.", text)
        self.assertIn("Hello.", text)

    def test_translation_keeps_words_with_coincident_timestamps(self):
        from english_captions import segment_words
        result = segment_words(0, 1000, [(0, 0, "I"), (0, 0, "work"), (0, 700, "in"), (700, 1000, "HR.")])
        self.assertEqual([w[2] for w in result], ["I", "work", "in", "HR."])
        self.assertTrue(all(a < b for a,b,_ in result))
