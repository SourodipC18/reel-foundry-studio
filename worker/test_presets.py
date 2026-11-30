import unittest
import numpy as np
from reels import bold_captions
from framing import choose_crop

class PresetTests(unittest.TestCase):
    def test_word_highlight_turns_off_between_words(self):
        events = bold_captions([[500,800,'one'],[900,1150,'two']],600,1100)
        lines = [line for line in events.splitlines() if line.startswith('Dialogue')]
        self.assertEqual(len(lines),3)
        self.assertIn('00:00:00.00,00:00:00.20',lines[0])
        self.assertIn('5EEFFF',lines[0])
        self.assertNotIn('5EEFFF',lines[1])
        self.assertIn('5EEFFF',lines[2])

    def test_compact_action_and_wide_detail(self):
        frames=np.zeros((6,54,96),np.uint8)
        frames[::2,12:40,28:43]=210
        frames[1::2,12:40,32:47]=210
        self.assertIsNotNone(choose_crop(frames,.45))
        frames[:,:,0:5]=np.random.default_rng(42).integers(0,255,(6,54,5))
        frames[:,:,-5:]=frames[:,:,0:5]
        self.assertIsNone(choose_crop(frames,.45))
