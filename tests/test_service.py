import tempfile
import unittest
from pathlib import Path
from unittest import mock

from recorder_face_capture.config import Config

try:
    import numpy as np

    from recorder_face_capture.queue import CaptureQueue
    from recorder_face_capture.service import RecorderService
    from recorder_face_capture.vision import Face, save_jpeg

    HAVE_CV2 = True
except ImportError:  # pragma: no cover
    np = None
    CaptureQueue = None
    Face = None
    RecorderService = None
    HAVE_CV2 = False


@unittest.skipUnless(HAVE_CV2, "OpenCV/numpy is not installed")
class ServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.config = Config(
            staging_dir=self.directory.name,
            vault_root=self.directory.name,
            vault_script=r"C:\missing\tool.ps1",
            vault_launcher="/missing/launcher.ps1",
            powershell="/bin/true",
            consecutive_frames=1,
            cooldown_seconds=0,
            active_seconds=30,
            motion_threshold=0.0,
            dedup_seconds=0,
        )
        self.service = RecorderService(self.config, dry_run=False)
        self.service.motion.update = mock.Mock(return_value=(True, 0.2))  # type: ignore[method-assign]
        self.service.detector.detect = mock.Mock(  # type: ignore[method-assign]
            return_value=[Face(200, 100, 120, 120)]
        )
        self.frame = np.zeros((480, 640, 3), dtype=np.uint8)
        self.frame[100:300, 150:500] = 200

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_unknown_face_is_queued(self) -> None:
        with mock.patch(
            "recorder_face_capture.service.face_quality", return_value=(True, 100.0, 128.0)
        ):
            record = self.service.process_frame(self.frame)
        self.assertIsNotNone(record)
        queue = CaptureQueue(self.config)
        self.assertEqual(len(queue.pending), 1)
        self.assertTrue(queue.locate(queue.pending[0]).is_file())

    def test_known_face_fills_missing_photo(self) -> None:
        self.service.references.match = mock.Mock(return_value=("李四", 10.0))  # type: ignore[method-assign]
        self.service.references.references = [object()]  # type: ignore[list-item]
        vault = mock.Mock()
        vault.available.return_value = (True, "ok")
        vault.fill_missing_photo.return_value = (True, "ok")
        self.service.vault = vault
        with mock.patch(
            "recorder_face_capture.service.face_quality", return_value=(True, 100.0, 128.0)
        ):
            record = self.service.process_frame(self.frame)
        self.assertIsNone(record)
        vault.fill_missing_photo.assert_called_once()

    def test_process_video_uses_video_source(self) -> None:
        with mock.patch("recorder_face_capture.service.FrameSource") as source_cls:
            source_cls.return_value.__enter__.return_value.__iter__.return_value = iter(
                [self.frame]
            )
            with mock.patch.object(
                self.service, "process_frame", return_value=None
            ) as process_frame:
                count = self.service.process_video(
                    r"D:\videos\a.mp4", fps=2, realtime=False
                )
        self.assertEqual(count, 0)
        process_frame.assert_called_once()
        video_config = source_cls.call_args[0][0]
        self.assertEqual(video_config.source, "video")
        self.assertEqual(video_config.video, r"D:\videos\a.mp4")
        self.assertEqual(video_config.fps, 2)
        self.assertFalse(video_config.realtime)

    def test_process_image_captures_each_face(self) -> None:
        photo = Path(self.directory.name) / "photo.jpg"
        save_jpeg(photo, self.frame)
        self.service.detector.detect = mock.Mock(  # type: ignore[method-assign]
            return_value=[Face(100, 100, 120, 120), Face(300, 100, 100, 100)]
        )
        with mock.patch(
            "recorder_face_capture.service.face_quality", return_value=(True, 100.0, 128.0)
        ):
            count = self.service.process_image(str(photo))
        self.assertEqual(count, 2)
        queue = CaptureQueue(self.config)
        self.assertEqual(len(queue.pending), 2)
        self.assertTrue(all(record.source == "image" for record in queue.pending))

    def test_dry_run_does_not_queue(self) -> None:
        self.service.dry_run = True
        with mock.patch(
            "recorder_face_capture.service.face_quality", return_value=(True, 100.0, 128.0)
        ):
            record = self.service.process_frame(self.frame)
        self.assertIsNone(record)
        self.assertEqual(CaptureQueue(self.config).pending, [])


if __name__ == "__main__":
    unittest.main()
