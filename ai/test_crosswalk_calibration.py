import unittest

import cv2
import numpy as np

from crosswalk_calibration import detect_crosswalk_roi, parse_roi, point_in_roi


class CrosswalkCalibrationTests(unittest.TestCase):
    def test_detects_repeated_white_bands_as_a_candidate_zone(self):
        frame = np.full((360, 640, 3), 55, dtype=np.uint8)
        for top in range(250, 330, 14):
            cv2.rectangle(frame, (100, top), (560, top + 7), (240, 240, 240), -1)

        result = detect_crosswalk_roi(frame)

        self.assertIsNotNone(result)
        self.assertEqual(len(result["roi"]), 8)
        self.assertLess(result["roi"][0], 0.2)
        self.assertGreater(result["roi"][2], 0.8)
        self.assertGreater(result["roi"][5], result["roi"][1])

    def test_does_not_suggest_a_zone_without_crosswalk_markings(self):
        frame = np.full((360, 640, 3), 55, dtype=np.uint8)

        self.assertIsNone(detect_crosswalk_roi(frame))

    def test_roi_parser_accepts_legacy_rectangles_and_adjusted_polygons(self):
        self.assertEqual(
            parse_roi("0,0,1,1"),
            ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)),
        )
        polygon = parse_roi("0.1,0.2,0.9,0.15,0.95,0.8,0.05,0.9")
        self.assertTrue(point_in_roi((0.5, 0.5), polygon))
        self.assertFalse(point_in_roi((0.5, 0.98), polygon))

    def test_roi_parser_rejects_crossed_polygons(self):
        with self.assertRaises(ValueError):
            parse_roi("0,0,1,1,1,0,0,1")


if __name__ == "__main__":
    unittest.main()
