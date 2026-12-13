import json
import os
import tempfile
import unittest
from pathlib import Path

from recorder_face_capture.config import (
    Config,
    resolve_executable,
    to_posix_path,
    to_windows_path,
)


class ConfigTest(unittest.TestCase):
    def test_defaults(self) -> None:
        config = Config()
        self.assertEqual(config.source, "dshow")
        self.assertEqual(config.stranger_policy, "stage")
        self.assertGreater(config.width, 0)

    def test_overrides(self) -> None:
        config = Config().with_overrides({"fps": 2, "stranger_policy": "create"})
        self.assertEqual(config.fps, 2)
        self.assertEqual(config.stranger_policy, "create")

    def test_unknown_key_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Config().with_overrides({"does_not_exist": 1})

    def test_invalid_source_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Config(source="nope")

    def test_video_source_requires_path(self) -> None:
        with self.assertRaises(ValueError):
            Config(source="video")

    def test_watch_settings_are_normalized(self) -> None:
        config = Config(watch_extensions=["MP4", ".MOV"], watch_dirs=[r"E:\DCIM"])
        self.assertEqual(config.watch_extensions, [".mp4", ".mov"])
        self.assertEqual(config.watch_dirs, [r"E:\DCIM"])
        with self.assertRaises(ValueError):
            Config(watch_poll_seconds=0)

    def test_load_from_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps({"fps": 3, "device": "demo"}), encoding="utf-8")
            config = Config.load(path)
            self.assertEqual(config.fps, 3)
            self.assertEqual(config.device, "demo")

    @unittest.skipIf(os.name == "nt", "path translation is for WSL")
    def test_path_translation(self) -> None:
        self.assertEqual(to_posix_path(r"D:\dataBase\人物档案"), "/mnt/d/dataBase/人物档案")
        self.assertEqual(to_windows_path("/mnt/d/dataBase/人物档案"), r"D:\dataBase\人物档案")
        self.assertEqual(to_posix_path("/home/zy/x"), "/home/zy/x")
        self.assertEqual(to_windows_path("/home/zy/x"), "/home/zy/x")

    @unittest.skipIf(os.name == "nt", "path translation is for WSL")
    def test_resolve_windows_executable(self) -> None:
        self.assertEqual(
            resolve_executable(r"C:\Windows\System32\cmd.exe"),
            "/mnt/c/Windows/System32/cmd.exe",
        )
        self.assertEqual(resolve_executable("ffmpeg"), "ffmpeg")


if __name__ == "__main__":
    unittest.main()
