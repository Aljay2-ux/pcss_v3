import shutil
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from process_video import (
    FfmpegVideoWriter,
    inference_frame_stride,
    live_frame_stride,
    predict_detections,
)


class VideoFrameProcessingTests(unittest.TestCase):
    def test_live_feed_samples_at_up_to_thirty_frames_per_second(self):
        self.assertEqual(live_frame_stride(24), 1)
        self.assertEqual(live_frame_stride(30), 1)
        self.assertEqual(live_frame_stride(60), 2)

    def test_inference_processes_every_source_frame_when_sampling_is_zero(self):
        self.assertEqual(inference_frame_stride(30, 0), 1)
        self.assertEqual(inference_frame_stride(30, 5), 6)
        with self.assertRaises(ValueError):
            inference_frame_stride(30, -1)

    def test_predicts_box_and_pose_between_sampled_frames(self):
        previous = {
            "track_id": "person-1",
            "bbox": [10, 10, 30, 50],
            "keypoints": [[12, 12, 0.9]],
        }
        current = {
            "track_id": "person-1",
            "bbox": [20, 20, 40, 60],
            "keypoints": [[22, 22, 0.9]],
        }

        result = predict_detections([current], [previous], 1, 2)

        self.assertEqual(result[0]["bbox"], [25, 25, 45, 65])
        self.assertEqual(result[0]["keypoints"], [[27.0, 27.0, 0.9]])

    def test_keeps_current_detections_when_track_has_no_previous_sample(self):
        current = {"track_id": "vehicle-1", "bbox": [5, 6, 20, 30], "keypoints": []}

        result = predict_detections([current], [], 1, 2)

        self.assertEqual(result, [current])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is required for MP4 encoding.")
    def test_ffmpeg_writer_creates_decodable_h264_mp4(self):
        with tempfile.TemporaryDirectory() as directory:
            output_path = Path(directory) / "annotated.mp4"
            writer = FfmpegVideoWriter("ffmpeg", output_path, 30, 64, 64)
            self.assertTrue(writer.is_opened())
            writer.write(np.zeros((64, 64, 3), dtype=np.uint8))
            self.assertIsNone(writer.release())

            capture = cv2.VideoCapture(str(output_path))
            try:
                self.assertTrue(capture.isOpened())
                has_frame, frame = capture.read()
                self.assertTrue(has_frame)
                self.assertEqual(frame.shape[:2], (64, 64))
            finally:
                capture.release()


if __name__ == "__main__":
    unittest.main()
