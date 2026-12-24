import tempfile
import unittest
from pathlib import Path

from recorder_face_capture.config import Config
from recorder_face_capture.watch import Candidate, VideoWatcher, WatchState, iter_files


class FakeService:
    dry_run = False

    def __init__(self) -> None:
        self.processed: list[tuple[str, float | None, bool]] = []
        self.processed_images: list[str] = []

    def process_video(self, path: str, fps: float | None = None, realtime: bool = True) -> int:
        self.processed.append((path, fps, realtime))
        return 1

    def process_image(self, path: str) -> int:
        self.processed_images.append(path)
        return 1


class WatchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        (self.root / "a.mp4").write_bytes(b"a")
        (self.root / "b.MP4").write_bytes(b"b")
        (self.root / "photo.jpg").write_bytes(b"p")
        (self.root / "notes.txt").write_bytes(b"x")
        self.config = Config(
            watch_dirs=[self.directory.name],
            watch_extensions=[".mp4"],
            watch_state=str(self.root / "state.json"),
            staging_dir=self.directory.name,
            watch_settle_seconds=0,
            watch_poll_seconds=0.01,
        )

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_iter_videos_is_case_insensitive_and_skips_other_suffixes(self) -> None:
        names = [candidate.path.name for candidate in iter_files([self.root], [".mp4"])]
        self.assertEqual(names, ["a.mp4", "b.MP4"])

    def test_once_processes_and_skips_next_time(self) -> None:
        service = FakeService()
        watcher = VideoWatcher(self.config, service)
        self.assertEqual(watcher.run(once=True), 2)
        self.assertEqual(len(service.processed), 2)
        self.assertTrue((self.root / "state.json").is_file())
        self.assertEqual(watcher.run(once=True), 0)
        self.assertEqual(len(service.processed), 2)

    def test_reset_state_reprocesses(self) -> None:
        service = FakeService()
        watcher = VideoWatcher(self.config, service)
        watcher.run(once=True)
        watcher.reset_state()
        self.assertEqual(watcher.run(once=True), 2)
        self.assertEqual(len(service.processed), 4)

    def test_process_existing_false_marks_without_processing(self) -> None:
        config = Config(
            watch_dirs=[self.directory.name],
            watch_extensions=[".mp4"],
            watch_state=str(self.root / "state.json"),
            staging_dir=self.directory.name,
            watch_process_existing=False,
            watch_poll_seconds=0.01,
        )
        service = FakeService()
        watcher = VideoWatcher(config, service)
        self.assertEqual(watcher.run(once=True), 0)
        self.assertEqual(service.processed, [])
        self.assertEqual(len(WatchState(self.root / "state.json").entries), 2)

    def test_image_file_uses_process_image(self) -> None:
        config = Config(
            watch_dirs=[self.directory.name],
            watch_extensions=[".jpg"],
            watch_state=str(self.root / "image_state.json"),
            staging_dir=self.directory.name,
            watch_settle_seconds=0,
            watch_poll_seconds=0.01,
        )
        service = FakeService()
        watcher = VideoWatcher(config, service)
        self.assertEqual(watcher.run(once=True), 1)
        self.assertEqual(len(service.processed_images), 1)
        self.assertEqual(service.processed, [])

    def test_run_once_summary_and_progress(self) -> None:
        service = FakeService()
        watcher = VideoWatcher(self.config, service)
        events: list[tuple[str, dict]] = []
        summary = watcher.run_once(progress=lambda event, **data: events.append((event, data)))
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["processed"], 2)
        self.assertEqual(summary["captures"], 2)
        self.assertEqual(summary["failed"], 0)
        self.assertEqual([event for event, _ in events].count("file-start"), 2)
        self.assertEqual(events[-1][0], "done")

    def test_missing_root_is_ignored(self) -> None:
        config = Config(
            watch_dirs=[str(self.root / "missing")],
            watch_state=str(self.root / "state.json"),
            staging_dir=self.directory.name,
        )
        self.assertEqual(VideoWatcher(config, FakeService()).run(once=True), 0)

    def test_state_detects_changed_file(self) -> None:
        candidate = Candidate(self.root / "a.mp4", 1, 100.0)
        state = WatchState(self.root / "state.json")
        self.assertFalse(state.done(candidate))
        state.mark(candidate)
        self.assertTrue(state.done(candidate))
        changed = Candidate(self.root / "a.mp4", 2, 100.0)
        self.assertFalse(state.done(changed))


if __name__ == "__main__":
    unittest.main()
