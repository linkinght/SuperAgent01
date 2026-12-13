import tempfile
import unittest
from pathlib import Path

from recorder_face_capture.config import Config

try:
    import numpy as np

    from recorder_face_capture.queue import CaptureQueue

    HAVE_CV2 = True
except ImportError:  # pragma: no cover
    np = None
    CaptureQueue = None
    HAVE_CV2 = False


@unittest.skipUnless(HAVE_CV2, "OpenCV/numpy is not installed")
class QueueTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.config = Config(staging_dir=self.directory.name)
        self.queue = CaptureQueue(self.config)

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_add_and_mark_named(self) -> None:
        image = np.zeros((240, 160, 3), dtype=np.uint8)
        record = self.queue.add(image, cluster=3, face_box=[10, 20, 30, 40])
        self.assertTrue(record.pending)
        self.assertEqual(len(self.queue.pending), 1)
        self.assertTrue(Path(self.queue.locate(record)).is_file())
        self.assertTrue(self.queue.index_path.is_file())
        self.assertTrue(self.queue.markdown_path.is_file())
        self.assertTrue(self.queue.recent_cluster(3, 60))

        changed = self.queue.mark_named(record.id, "李四")
        self.assertEqual(changed, 1)
        self.assertEqual(self.queue.pending, [])

        reloaded = CaptureQueue(self.config)
        self.assertEqual(reloaded.pending, [])
        self.assertEqual(reloaded.find(record.id).name, "李四")

    def test_unknown_id_is_ignored(self) -> None:
        self.assertEqual(self.queue.mark_named("missing", "李四"), 0)
        self.assertIsNone(self.queue.find("missing"))


if __name__ == "__main__":
    unittest.main()
