import tempfile
import unittest
from pathlib import Path

from recorder_face_capture.config import Config

try:
    import cv2
    import numpy as np

    from recorder_face_capture.vision import (
        Face,
        FaceDetector,
        MotionDetector,
        crop_half_body,
        dhash,
        face_chip,
        load_image,
        save_jpeg,
    )

    HAVE_CV2 = True
except ImportError:  # pragma: no cover - exercised on machines without OpenCV
    cv2 = None
    np = None
    HAVE_CV2 = False


@unittest.skipUnless(HAVE_CV2, "OpenCV is not installed")
class VisionTest(unittest.TestCase):
    def test_motion_detector(self) -> None:
        config = Config(detect_width=64, motion_threshold=0.01, motion_pixel_delta=10)
        detector = MotionDetector(config)
        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        motion, ratio = detector.update(frame)
        self.assertFalse(motion)
        self.assertEqual(ratio, 0.0)

        frame[100:260, 200:440] = 255
        motion, ratio = detector.update(frame)
        self.assertTrue(motion)
        self.assertGreater(ratio, 0.05)

        motion, _ = detector.update(frame)
        self.assertFalse(motion)

    def test_crop_half_body(self) -> None:
        config = Config()
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[200:300, 500:600] = 255
        face = Face(500, 200, 100, 100)
        crop = crop_half_body(frame, face, config)
        self.assertIsNotNone(crop)
        assert crop is not None
        self.assertGreater(crop.shape[0], face.h)
        self.assertGreater(crop.shape[1], face.w)

    def test_crop_clamps_to_frame(self) -> None:
        config = Config()
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        face = Face(0, 0, 100, 100)
        crop = crop_half_body(frame, face, config)
        self.assertIsNotNone(crop)
        assert crop is not None
        self.assertLessEqual(crop.shape[0], 720)
        self.assertLessEqual(crop.shape[1], 1280)

    def test_dhash_is_stable(self) -> None:
        first = np.zeros((100, 100), dtype=np.uint8)
        first[:, 50:] = 255
        second = first.copy()
        third = np.zeros((100, 100), dtype=np.uint8)
        self.assertEqual(dhash(first), dhash(second))
        self.assertNotEqual(dhash(first), dhash(third))

    def test_face_chip_and_jpeg_round_trip(self) -> None:
        frame = np.full((200, 200, 3), 128, dtype=np.uint8)
        face = Face(50, 50, 100, 100)
        chip = face_chip(frame, face)
        self.assertEqual(chip.shape, (100, 100))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "照片" / "portrait.jpg"
            save_jpeg(path, frame)
            self.assertTrue(path.is_file())
            loaded = load_image(path)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.shape, frame.shape)

    def test_face_detector_on_blank_frame(self) -> None:
        detector = FaceDetector(Config())
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.assertEqual(detector.detect(frame), [])


if __name__ == "__main__":
    unittest.main()
