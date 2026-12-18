"""Configuration and path helpers for :mod:`recorder_face_capture`.

The service is normally started from WSL (Linux) while the camera, PowerShell
and the Obsidian vault live on the Windows side.  Windows paths in the
configuration are therefore translated to ``/mnt/<drive>/...`` for file I/O and
back to ``<Drive>:\\...`` for command line arguments.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

_DRIVE_RE = re.compile(r"^([A-Za-z]):[\\/](.*)$")
_WSL_DRIVE_RE = re.compile(r"^/mnt/([A-Za-z])/(.*)$")


def is_windows_path(value: str) -> bool:
    """Return ``True`` for ``C:\\...`` style paths."""
    return bool(_DRIVE_RE.match(value or ""))


def to_posix_path(value: str) -> str:
    """Translate a Windows drive path into its WSL ``/mnt/<drive>`` form.

    Paths that are already POSIX (or relative) are returned unchanged.  The
    function is a no-op on native Windows.
    """
    if not value:
        return value
    if os.name == "nt":
        return value
    match = _DRIVE_RE.match(value)
    if not match:
        return value
    drive, rest = match.group(1).lower(), match.group(2)
    return "/mnt/%s/%s" % (drive, rest.replace("\\", "/"))


def to_windows_path(value: str) -> str:
    """Translate ``/mnt/c/...`` into ``C:\\...``.

    Only paths below ``/mnt/<drive>/`` are translated; anything else is
    returned unchanged.  The function is a no-op on native Windows.
    """
    if not value:
        return value
    if os.name == "nt":
        return value
    match = _WSL_DRIVE_RE.match(value)
    if not match:
        return value
    drive, rest = match.group(1).upper(), match.group(2)
    return "%s:\\%s" % (drive, rest.replace("/", "\\"))


def resolve_executable(value: str) -> str:
    """Resolve a configured executable for the current platform.

    ``C:\\Windows\\...\\powershell.exe`` becomes
    ``/mnt/c/Windows/.../powershell.exe`` on WSL.  Bare command names are
    returned as-is so :mod:`subprocess` can use ``PATH``.
    """
    if not value:
        return value
    if os.name != "nt" and is_windows_path(value):
        return to_posix_path(value)
    return value


@dataclass
class Config:
    """Runtime configuration.

    Values are intentionally plain JSON types so the file can be edited by
    hand and produced by the ``init-config`` command.
    """

    # Video source ---------------------------------------------------------
    source: str = "dshow"  # dshow | v4l2 | video
    ffmpeg: str = "ffmpeg"
    device: str = "GENERAL - UVC "
    video: str = ""
    width: int = 1280
    height: int = 720
    fps: float = 5.0
    detect_width: int = 640
    realtime: bool = True  # only for source=video: -re for live, False for offline SD import

    # Motion / capture -----------------------------------------------------
    motion_threshold: float = 0.015
    motion_pixel_delta: int = 25
    min_face_width: int = 60
    consecutive_frames: int = 3
    active_seconds: float = 3.0
    cooldown_seconds: float = 20.0
    dedup_seconds: float = 60.0
    min_sharpness: float = 35.0
    min_brightness: float = 20.0
    max_brightness: float = 235.0

    # Half-body crop (multiples of the detected face box) ------------------
    crop_side_margin: float = 1.8
    crop_top_margin: float = 0.9
    crop_bottom_margin: float = 4.2

    # Recognition ----------------------------------------------------------
    match_threshold: float = 78.0
    cluster_threshold: float = 78.0
    fill_only_missing: bool = True
    stranger_policy: str = "stage"  # stage | create

    # Obsidian vault -------------------------------------------------------
    vault_root: str = r"D:\dataBase\本地数据库\人物档案"
    vault_script: str = r"D:\dataBase\本地数据库\人物档案\工具\档案.ps1"
    vault_launcher: str = r"D:\dsh-home\im\_person_archive_launcher.ps1"
    powershell: str = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
    staging_dir: str = r"D:\dataBase\本地数据库\人物档案\待确认"

    # SD-card / offline video watcher --------------------------------------
    watch_dirs: list[str] = field(default_factory=list)
    watch_extensions: list[str] = field(
        default_factory=lambda: [
            ".mp4", ".mov", ".avi", ".m4v", ".mkv",
            ".jpg", ".jpeg", ".png", ".webp", ".bmp",
        ]
    )
    watch_poll_seconds: float = 15.0
    watch_settle_seconds: float = 5.0
    watch_fps: float = 3.0
    watch_state: str = ""
    watch_process_existing: bool = True

    # Logging --------------------------------------------------------------
    log_level: str = "INFO"
    log_file: str = ""

    def __post_init__(self) -> None:
        self._validate()

    def _validate(self) -> None:
        if self.source not in {"dshow", "v4l2", "video"}:
            raise ValueError("source must be one of: dshow, v4l2, video")
        if self.source == "video" and not self.video:
            raise ValueError("video must be set when source is 'video'")
        if self.stranger_policy not in {"stage", "create"}:
            raise ValueError("stranger_policy must be 'stage' or 'create'")
        if self.width <= 0 or self.height <= 0:
            raise ValueError("width and height must be positive")
        if self.detect_width <= 0:
            raise ValueError("detect_width must be positive")
        if self.fps <= 0:
            raise ValueError("fps must be positive")
        if self.consecutive_frames < 1:
            raise ValueError("consecutive_frames must be at least 1")
        if self.watch_poll_seconds <= 0:
            raise ValueError("watch_poll_seconds must be positive")
        if self.watch_settle_seconds < 0:
            raise ValueError("watch_settle_seconds must not be negative")
        if self.watch_fps <= 0:
            raise ValueError("watch_fps must be positive")
        if not isinstance(self.watch_dirs, list):
            raise ValueError("watch_dirs must be a list")
        if not isinstance(self.watch_extensions, list):
            raise ValueError("watch_extensions must be a list")
        self.watch_dirs = [str(directory) for directory in self.watch_dirs]
        self.watch_extensions = [
            extension if extension.startswith(".") else "." + extension
            for extension in (str(value).lower() for value in self.watch_extensions)
        ]

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        """Load a JSON configuration, falling back to the defaults."""
        config = cls()
        if path is None:
            return config
        config_path = Path(path)
        if not config_path.exists():
            raise FileNotFoundError("configuration file not found: %s" % config_path)
        try:
            data = json.loads(config_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError("invalid JSON in %s: %s" % (config_path, exc)) from exc
        if not isinstance(data, dict):
            raise ValueError("configuration must be a JSON object")
        return config.with_overrides(data)

    def with_overrides(self, data: dict[str, Any]) -> "Config":
        known = {field.name for field in fields(self)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise ValueError("unknown configuration keys: %s" % ", ".join(unknown))
        merged = asdict(self)
        merged.update(data)
        return Config(**merged)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def write(self, path: str | Path) -> None:
        Path(path).write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    # Convenience accessors ------------------------------------------------
    @property
    def ffmpeg_path(self) -> str:
        return resolve_executable(self.ffmpeg)

    @property
    def staging_posix(self) -> Path:
        return Path(to_posix_path(self.staging_dir))

    @property
    def vault_posix(self) -> Path:
        return Path(to_posix_path(self.vault_root))

    @property
    def powershell_path(self) -> str:
        return resolve_executable(self.powershell)
