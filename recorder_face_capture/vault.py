"""Talk to the Obsidian person archive through its PowerShell tool.

The archive is intentionally only modified through ``档案.ps1`` so that its
snapshots, photo history, indexes and Base views stay consistent.  This module
wraps the handful of commands the capture service needs.
"""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path
from typing import Any

from .config import Config, to_posix_path, to_windows_path

LOGGER = logging.getLogger(__name__)


class VaultError(RuntimeError):
    """Raised when the archive tool fails or is not reachable."""


class VaultClient:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.root = Path(to_posix_path(config.vault_root))
        self.script_windows = config.vault_script
        self.launcher_windows = config.vault_launcher
        self.powershell = config.powershell_path

    # -- process plumbing --------------------------------------------------
    def _as_windows_argument(self, value: str) -> str:
        return to_windows_path(value)

    def _command(self, arguments: list[str]) -> list[str]:
        launcher = Path(to_posix_path(self.launcher_windows))
        if launcher.is_file():
            return [
                self.powershell,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                self._as_windows_argument(self.launcher_windows),
                self._as_windows_argument(self.script_windows),
            ] + arguments
        return [
            self.powershell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            self._as_windows_argument(self.script_windows),
        ] + arguments

    def _run(self, arguments: list[str], timeout: float = 90.0) -> str:
        command = self._command(arguments)
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except FileNotFoundError as exc:
            raise VaultError(
                "PowerShell was not found: %s (set 'powershell' in the configuration)"
                % self.powershell
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise VaultError("archive command timed out: %s" % arguments) from exc

        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            raise VaultError(
                "archive command failed (%s): %s"
                % (completed.returncode, detail[-800:] or arguments)
            )
        return completed.stdout

    def _run_json(self, arguments: list[str]) -> Any:
        output = self._run(arguments).strip()
        if not output:
            return None
        try:
            return json.loads(output)
        except json.JSONDecodeError as exc:
            raise VaultError("archive returned non-JSON output: %s" % output[:400]) from exc

    # -- queries -----------------------------------------------------------
    def available(self) -> tuple[bool, str]:
        if not Path(self.powershell).exists() and self.powershell.endswith(".exe"):
            return False, "PowerShell not found at %s" % self.powershell
        if not self.root.is_dir():
            return False, "archive directory not found: %s" % self.root
        if not Path(to_posix_path(self.script_windows)).is_file():
            return False, "archive script not found: %s" % to_posix_path(self.script_windows)
        return True, "ok"

    def get(self, name: str) -> dict[str, Any] | None:
        try:
            result = self._run_json(["get", name, "--json"])
        except VaultError as exc:
            LOGGER.debug("person not found or unreadable: %s (%s)", name, exc)
            return None
        return result if isinstance(result, dict) else None

    def exists(self, name: str) -> bool:
        return self.get(name) is not None

    def list_people(self) -> list[dict[str, Any]]:
        result = self._run_json(["list", "--json"])
        return result if isinstance(result, list) else []

    @staticmethod
    def photo_field(person: dict[str, Any]) -> str:
        for key in ("照片", "photo"):
            value = person.get(key)
            if value:
                return str(value)
        return ""

    @staticmethod
    def has_real_photo(person: dict[str, Any]) -> bool:
        value = VaultClient.photo_field(person)
        if not value:
            return False
        lowered = value.lower()
        return "默认头像" not in lowered and "default" not in lowered

    # -- writes ------------------------------------------------------------
    def set_photo(self, name: str, photo_path: str) -> str:
        return self._run(["photo", name, "--file", self._as_windows_argument(photo_path)])

    def add(
        self,
        name: str,
        photo_path: str,
        relation: str = "其他",
        tags: list[str] | None = None,
        fields: dict[str, str] | None = None,
    ) -> str:
        arguments = [
            "add",
            "--name",
            name,
            "--relation",
            relation,
        ]
        if tags:
            arguments += ["--tags", ",".join(tags)]
        arguments += ["--photo", self._as_windows_argument(photo_path)]
        for key, value in (fields or {}).items():
            arguments += ["--field", "%s=%s" % (key, value)]
        return self._run(arguments)

    def fill_missing_photo(self, name: str, photo_path: str) -> tuple[bool, str]:
        """Set a photo only when the note does not already have a real one."""
        person = self.get(name)
        if person is None:
            return False, "person not found: %s" % name
        if self.config.fill_only_missing and self.has_real_photo(person):
            return False, "already has a photo: %s" % name
        return True, self.set_photo(name, photo_path)

    def set_fields(
        self,
        name: str,
        relation: str | None = None,
        tags: list[str] | None = None,
        fields: dict[str, str] | None = None,
    ) -> str:
        arguments = ["set", name]
        if relation:
            arguments += ["--relation", relation]
        if tags:
            arguments += ["--tags", ",".join(tags)]
        for key, value in (fields or {}).items():
            arguments += ["--field", "%s=%s" % (key, value)]
        return self._run(arguments)
