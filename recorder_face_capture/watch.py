"""Watch a folder (for example the recorder SD card) for new photos/videos."""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, Iterator

from .config import Config, to_posix_path

LOGGER = logging.getLogger(__name__)

_SKIP_PARTS = {
    "System Volume Information",
    "$RECYCLE.BIN",
    ".git",
    "__pycache__",
    "node_modules",
}

_IMAGE_SUFFIXES = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".bmp",
}


@dataclass(frozen=True)
class Candidate:
    path: Path
    size: int
    mtime: float


def iter_files(roots: Iterable[Path], extensions: Iterable[str]) -> Iterator[Candidate]:
    """Yield media files (videos or photos) under ``roots`` in a stable order."""
    suffixes = {extension.lower() for extension in extensions}
    for root in roots:
        root = Path(root)
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            if any(part in _SKIP_PARTS for part in path.parts):
                continue
            if path.suffix.lower() not in suffixes:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            yield Candidate(path, int(stat.st_size), float(stat.st_mtime))


# Backwards-compatible name used by older callers.
iter_videos = iter_files


class WatchState:
    """Remember which files were processed (and their size/mtime)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.entries: dict[str, dict[str, object]] = {}
        self._load()

    @classmethod
    def for_config(cls, config: Config) -> "WatchState":
        if config.watch_state:
            return cls(to_posix_path(config.watch_state))
        return cls(config.staging_posix / "watch_state.json")

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        entries = payload.get("entries", {}) if isinstance(payload, dict) else {}
        if isinstance(entries, dict):
            self.entries = {
                str(key): value for key, value in entries.items() if isinstance(value, dict)
            }

    def _flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "entries": self.entries}
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(temporary, self.path)

    def key(self, path: str | Path) -> str:
        return str(Path(path).resolve())

    def done(self, candidate: Candidate) -> bool:
        entry = self.entries.get(self.key(candidate.path))
        if not entry:
            return False
        return (
            int(entry.get("size", -1)) == candidate.size
            and abs(float(entry.get("mtime", 0.0)) - candidate.mtime) < 1e-6
            and str(entry.get("status", "")) in {"done", "failed", "skipped-existing"}
        )

    def mark(self, candidate: Candidate, status: str = "done") -> None:
        self.entries[self.key(candidate.path)] = {
            "size": candidate.size,
            "mtime": candidate.mtime,
            "status": status,
            "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        self._flush()

    def reset(self) -> None:
        self.entries = {}
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass


class VideoWatcher:
    """Process new media files from configured folders (normally the SD card)."""

    def __init__(self, config: Config, service: object) -> None:
        self.config = config
        self.service = service
        self.state = WatchState.for_config(config)
        self.roots = [Path(to_posix_path(directory)) for directory in config.watch_dirs]
        self.pending: dict[str, tuple[int, float, float]] = {}

    def reset_state(self) -> None:
        self.state.reset()
        self.pending.clear()

    def run(self, once: bool = False, progress=None) -> int:
        if not self.roots:
            LOGGER.error(
                "watch_dirs is empty; set it to the recorder SD-card path, e.g. [\"E:\\\"]"
            )
            return 0
        for root in self.roots:
            if not root.is_dir():
                LOGGER.warning("watch dir not found: %s", root)
        if not self.config.watch_process_existing and not self.state.entries:
            existing = list(iter_files(self.roots, self.config.watch_extensions))
            for candidate in existing:
                self.state.mark(candidate, "skipped-existing")
            LOGGER.info(
                "watch_process_existing=false: marked %d existing file(s) as skipped",
                len(existing),
            )
        if once:
            return int(self.run_once(progress=progress)["processed"])
        processed = 0
        while True:
            processed += self.scan()
            time.sleep(self.config.watch_poll_seconds)
        return processed

    def pending_candidates(self) -> tuple[list[Candidate], int]:
        candidates = list(iter_files(self.roots, self.config.watch_extensions))
        pending = [candidate for candidate in candidates if not self.state.done(candidate)]
        return pending, len(candidates) - len(pending)

    def run_once(self, progress=None) -> dict:
        pending, skipped = self.pending_candidates()
        total = len(pending)
        images = sum(
            1 for candidate in pending if candidate.path.suffix.lower() in _IMAGE_SUFFIXES
        )
        videos = total - images
        if progress:
            progress(
                "start",
                total=total,
                images=images,
                videos=videos,
                skipped=skipped,
            )
        processed = captures = failed = 0
        for index, candidate in enumerate(pending, start=1):
            is_image = candidate.path.suffix.lower() in _IMAGE_SUFFIXES
            kind = "照片" if is_image else "视频"
            if progress:
                progress(
                    "file-start",
                    index=index,
                    total=total,
                    kind=kind,
                    name=candidate.path.name,
                    path=str(candidate.path),
                )
            ok, got, bad = self._process(candidate)
            processed += ok
            captures += got
            failed += 1 if bad else 0
            if progress:
                progress(
                    "file-done",
                    index=index,
                    total=total,
                    kind=kind,
                    name=candidate.path.name,
                    ok=bool(ok),
                    captures=got,
                    failed=bool(bad),
                )
        summary = {
            "total": total,
            "images": images,
            "videos": videos,
            "skipped": skipped,
            "processed": processed,
            "captures": captures,
            "failed": failed,
        }
        if progress:
            progress("done", **summary)
        return summary

    def scan(self) -> int:
        processed = 0
        seen: set[str] = set()
        for candidate in iter_files(self.roots, self.config.watch_extensions):
            key = self.state.key(candidate.path)
            seen.add(key)
            if self.state.done(candidate):
                continue
            now = time.monotonic()
            previous = self.pending.get(key)
            if previous is None:
                self.pending[key] = (candidate.size, candidate.mtime, now)
                LOGGER.info(
                    "new file seen: %s (waiting %.0fs for it to settle)",
                    candidate.path,
                    self.config.watch_settle_seconds,
                )
                continue
            size, mtime, first_seen = previous
            if size != candidate.size or mtime != candidate.mtime:
                self.pending[key] = (candidate.size, candidate.mtime, now)
                continue
            if now - first_seen >= self.config.watch_settle_seconds:
                ok, _, _ = self._process(candidate)
                processed += ok
                self.pending.pop(key, None)

        for key in list(self.pending):
            if key not in seen:
                self.pending.pop(key, None)
        return processed

    def _process(self, candidate: Candidate) -> tuple[int, int, bool]:
        suffix = candidate.path.suffix.lower()
        is_image = suffix in _IMAGE_SUFFIXES
        LOGGER.info("processing %s: %s", "image" if is_image else "video", candidate.path)
        try:
            if is_image:
                captures = self.service.process_image(str(candidate.path))
            else:
                captures = self.service.process_video(
                    str(candidate.path), fps=self.config.watch_fps, realtime=False
                )
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the watcher
            LOGGER.exception("failed to process %s: %s", candidate.path, exc)
            if not getattr(self.service, "dry_run", False):
                self.state.mark(candidate, "failed")
            return 0, 0, True
        if not getattr(self.service, "dry_run", False):
            self.state.mark(candidate)
        LOGGER.info("processed %s (captures=%d)", candidate.path, captures)
        return 1, int(captures), False
