import unittest

from reels import caption_script


class ExportCaptionTests(unittest.TestCase):
    def test_mixed_script_subtitles_use_devanagari_font_and_bound_cues(self):
        text = caption_script([[900, 1700, "नमस्ते."], [1500, 2000, "Hello."]], 0, 3000, 97)
        self.assertIn("Noto Sans Devanagari", text)
        self.assertIn("00:00:00.90,00:00:01.50", text)
        self.assertIn("नमस्ते.", text)
        self.assertIn("Hello.", text)
