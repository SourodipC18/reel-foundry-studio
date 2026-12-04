import os
import unittest
from unittest.mock import patch

import numpy as np
from discovery import proposals, semantic_proposals
from framing import active_box, inset_layout, local_layout, validate_box, visual_layout
from ranking import rank


class EnginePhaseTests(unittest.TestCase):
    def test_silent_regional_change_with_context(self):
        points = [[i, 1, 0.01, 24 if i == 15000 else 0] for i in range(0, 40000, 500)]
        leads = proposals([], points, [], 0, 40000)
        self.assertEqual(leads[0][0], 15000)
        self.assertTrue(
            any(
                c["start_ms"] < 15000 < c["end_ms"]
                for c in rank(40000, [], [], points, events=leads)
            )
        )

    def test_only_completed_exchange_is_proposed(self):
        words = [[1000, 1300, "क्या?"], [1600, 1800, "नहीं।"], [9000, 9500, "क्या?"]]
        self.assertEqual(
            proposals(words, [], [], 0, 12000), [(1800, "question and response", 0.46)]
        )

    def test_repeated_laughs_group_and_silence_stays_empty(self):
        self.assertEqual(proposals([], [], [], 0, 30000), [])
        sounds = [(12000, "laughter", 0.61), (13000, "laughter", 0.9), (24000, "gasp", 0.7)]
        self.assertEqual([e[0] for e in proposals([], [], sounds, 0, 30000)], [13000, 24000])

    def test_baked_borders_and_separate_panels(self):
        rng = np.random.default_rng(42)
        frames = rng.integers(30, 220, (6, 90, 160, 3), dtype=np.uint8)
        frames[:, :20, :79] = 0
        frames[:, 70:, :79] = 0
        frames[:, :, 79:82] = 0
        layout = local_layout(frames, (640, 360), 1920)
        self.assertEqual(layout[0], "stack")
        self.assertGreater(layout[1][1], 0.18)
        self.assertLess(layout[1][3], 0.85)
        self.assertEqual(active_box(np.zeros((2, 54, 96), dtype=np.uint8)), (0, 0, 1, 1))

    def test_inset_survives_clutter_next_to_a_host(self):
        frames = np.full((5, 180, 320, 3), 110, np.uint8)
        for x in range(3, 150, 6):
            frames[:, 58:94, x:x+2] = 220
        frames[:, 100:, 160:285] = 35
        faces = [[(70, 18, 30, 30)]] * len(frames)
        layout = inset_layout(frames, faces)
        self.assertEqual(layout[0], "stack")
        self.assertAlmostEqual(layout[1][0], .5, places=2)
        self.assertAlmostEqual(layout[1][1], 100/180, places=2)

    def test_model_regions_checked_before_render(self):
        self.assertIsNone(validate_box([0, 0, 2, 0.8]))
        with patch("framing.review", return_value={"layout": "stack", "regions": [[0, 0, 0.4, 1]]}):
            self.assertIsNone(visual_layout([np.zeros((16, 16, 3), dtype=np.uint8)]))

    def test_model_shortlist_rejects_out_of_range_times(self):
        with (
            patch("discovery.enabled", return_value=True),
            patch("framing.sample_at", return_value=[None]),
            patch(
                "discovery.review",
                return_value={
                    "events": [
                        {"timestamp_ms": 5100, "description": "A reveal"},
                        {"timestamp_ms": 999999, "description": "Elsewhere"},
                    ]
                },
            ),
        ):
            self.assertEqual(semantic_proposals("sample", [], 0, 10000), [(5100, "A reveal", 0.8)])
        with patch.dict(os.environ, {"FOUNDRY_GPT_ASSIST": "0"}):
            self.assertEqual(semantic_proposals("sample", [], 0, 10000), [])
