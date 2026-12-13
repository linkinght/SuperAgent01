import unittest

from recorder_face_capture.config import Config

try:
    import numpy  # noqa: F401

    from recorder_face_capture.capture import build_ffmpeg_command

    HAVE_NUMPY = True
except ImportError:  # pragma: no cover
    build_ffmpeg_command = None
    HAVE_NUMPY = False


@unittest.skipUnless(HAVE_NUMPY, "numpy is not installed")
class CaptureCommandTest(unittest.TestCase):
    def test_video_realtime_adds_re(self) -> None:
        config = Config(source="video", video="demo.mp4", realtime=True, ffmpeg="ffmpeg")
        command = build_ffmpeg_command(config)
        self.assertIn("-re", command)
        self.assertIn("-i", command)
        self.assertIn("demo.mp4", command)

    def test_offline_video_has_no_re(self) -> None:
        config = Config(source="video", video="demo.mp4", realtime=False, ffmpeg="ffmpeg")
        command = build_ffmpeg_command(config)
        self.assertNotIn("-re", command)
        self.assertIn("demo.mp4", command)

    def test_camera_source_has_no_re(self) -> None:
        config = Config(source="dshow", ffmpeg="ffmpeg")
        command = build_ffmpeg_command(config)
        self.assertNotIn("-re", command)


if __name__ == "__main__":
    unittest.main()
