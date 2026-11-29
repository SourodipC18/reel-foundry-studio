import unittest

from analyze import spans
from ranking import rank, similarity


class RankingTests(unittest.TestCase):
    def test_full_timeline_has_disjoint_core_and_overlapping_context(self):
        duration = 7_201_000
        windows = spans(duration)
        self.assertEqual(windows[0][2], 0)
        self.assertEqual(windows[-1][3], duration)
        for previous, following in zip(windows, windows[1:]):
            self.assertEqual(previous[3], following[2])
            self.assertGreater(previous[1], following[0])

    def test_late_silent_action_can_be_selected(self):
        duration = 720_000
        visual = [[time, 35 if 680_000 <= time <= 693_000 else 1, 0]
                  for time in range(500, duration, 500)]
        clips = rank(duration, [], [], visual)
        self.assertTrue(clips)
        self.assertTrue(any(clip["start_ms"] < 685_000 < clip["end_ms"] for clip in clips))
        self.assertTrue(all(clip["end_ms"] - clip["start_ms"] <= 60_000 for clip in clips))

    def test_filler_and_short_video_do_not_create_fake_picks(self):
        self.assertEqual(rank(14_900, [], [], []), [])
        self.assertEqual(rank(75_000, [], [[500, -70]], [[500, 0, 0]]), [])

    def test_phrasing_overlap_downweights_duplicates(self):
        common = set("same example matrix elimination pivot".split())
        different = set("radio antenna wavelength oscillator".split())
        weights = dict.fromkeys(common | different, 1)
        self.assertEqual(similarity(common, common, weights), 1)
        self.assertEqual(similarity(common, different, weights), 0)


if __name__ == "__main__":
    unittest.main()
