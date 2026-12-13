import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from recorder_face_capture.config import Config
from recorder_face_capture.vault import VaultClient


class VaultTest(unittest.TestCase):
    def make_client(self) -> VaultClient:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        launcher = Path(directory.name) / "launcher.ps1"
        launcher.write_text("# launcher", encoding="utf-8")
        config = Config(
            powershell="/bin/true",
            vault_launcher=str(launcher),
            vault_script=r"C:\vault\tool.ps1",
            vault_root=directory.name,
            staging_dir=directory.name,
        )
        return VaultClient(config)

    def test_photo_field_detection(self) -> None:
        self.assertFalse(VaultClient.has_real_photo({"照片": "[[_默认头像.png]]"}))
        self.assertFalse(VaultClient.has_real_photo({}))
        self.assertTrue(VaultClient.has_real_photo({"照片": "[[李四.jpg]]"}))

    def test_command_uses_launcher_and_script(self) -> None:
        client = self.make_client()
        command = client._command(["list", "--json"])
        self.assertEqual(command[0], "/bin/true")
        self.assertIn("-File", command)
        self.assertEqual(command[-2:], ["list", "--json"])
        self.assertTrue(command[5].endswith("launcher.ps1"))
        self.assertEqual(command[6], r"C:\vault\tool.ps1")

    def test_get_parses_json(self) -> None:
        client = self.make_client()
        completed = subprocess.CompletedProcess(
            args=[], returncode=0, stdout='{"姓名": "李四", "照片": "[[_默认头像.png]]"}', stderr=""
        )
        with mock.patch("recorder_face_capture.vault.subprocess.run", return_value=completed):
            person = client.get("李四")
        self.assertEqual(person["姓名"], "李四")

    def test_fill_only_missing(self) -> None:
        client = self.make_client()
        client.get = mock.Mock(return_value={"照片": "[[_默认头像.png]]"})  # type: ignore[method-assign]
        client.set_photo = mock.Mock(return_value="ok")  # type: ignore[method-assign]
        changed, _ = client.fill_missing_photo("李四", "/mnt/d/vault/photo.jpg")
        self.assertTrue(changed)
        client.set_photo.assert_called_once()

        client.get = mock.Mock(return_value={"照片": "[[李四.jpg]]"})  # type: ignore[method-assign]
        client.set_photo = mock.Mock(return_value="ok")  # type: ignore[method-assign]
        changed, _ = client.fill_missing_photo("李四", "/mnt/d/vault/photo.jpg")
        self.assertFalse(changed)
        client.set_photo.assert_not_called()

    def test_add_converts_photo_path(self) -> None:
        client = self.make_client()
        client._run = mock.Mock(return_value="ok")  # type: ignore[method-assign]
        client.add(
            "李四",
            photo_path="/mnt/d/vault/待确认/portrait.jpg",
            relation="朋友",
            tags=["同事"],
            fields={"备注": "测试"},
        )
        arguments = client._run.call_args[0][0]
        self.assertEqual(arguments[0], "add")
        self.assertIn("--name", arguments)
        self.assertIn("李四", arguments)
        photo_index = arguments.index("--photo")
        self.assertEqual(arguments[photo_index + 1], r"D:\vault\待确认\portrait.jpg")
        self.assertIn("--field", arguments)
        self.assertIn("备注=测试", arguments)


if __name__ == "__main__":
    unittest.main()
