"""Frame sources built on ffmpeg.

The ZUOFU L9 exposes a USB Video Class (UVC) stream named ``GENERAL - UVC``
while it is in "PC Camera" mode.  ffmpeg on the Windows side turns that stream
into ``bgr24`` raw frames on stdout; this module reads exact-size frames from
the pipe.  The same code can read a recorded video file, which is useful for
testing without the camera.
"""

from __future__ import annotations

import subprocess
import threading
from collections import deque
from typing import Iterator

import numpy as np

from .config import Config


class CaptureError(RuntimeError):
    """Raised when ffmpeg cannot start or stops unexpectedly."""


def build_ffmpeg_command(config: Config) -> list[str]:
    """Build the ffmpeg argument list for the configured source."""
    command: list[str] = [
        config.ffmpeg_path,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
    ]
    if config.source == "dshow":
        # The device name really does have a trailing space.
        command += ["-f", "dshow", "-i", "video=%s" % config.device]
    elif config.source == "v4l2":
        command += ["-f", "v4l2", "-i", config.device]
    elif config.source == "video":
        if config.realtime:
            command += ["-re"]
        command += ["-i", config.video]
    else:  # pragma: no cover - Config validates this
        raise ValueError("unsupported source: %s" % config.source)

    command += [
        "-vf",
        "fps=%s,scale=%d:%d" % (config.fps, config.width, config.height),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-",
    ]
    return command


class FrameSource:
    """Iterate BGR frames from ffmpeg.

    Use as a context manager so the child process is always terminated::

        with FrameSource(config) as source:
            for frame in source:
                ...
    """

    def __init__(self, config: Config) -> None:
        self.config = config
        self._process: subprocess.Popen[bytes] | None = None
        self._stderr: deque[str] = deque(maxlen=40)
        self._stderr_thread: threading.Thread | None = None
        self._frame_bytes = config.width * config.height * 3

    def __enter__(self) -> "FrameSource":
        self.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def start(self) -> None:
        if self._process is not None:
            return
        command = build_ffmpeg_command(self.config)
        try:
            self._process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=self._frame_bytes * 2,
            )
        except FileNotFoundError as exc:
            raise CaptureError(
                "ffmpeg was not found: %s (set 'ffmpeg' in the configuration)"
                % self.config.ffmpeg_path
            ) from exc
        assert self._process.stderr is not None
        self._stderr_thread = threading.Thread(
            target=self._drain_stderr, args=(self._process.stderr,), daemon=True
        )
        self._stderr_thread.start()

    def _drain_stderr(self, stream: object) -> None:
        try:
            for raw in stream:  # type: ignore[union-attr]
                line = raw.decode("utf-8", "replace").rstrip()
                if line:
                    self._stderr.append(line)
        except Exception:  # pragma: no cover - best effort logging
            pass

    def _error_tail(self) -> str:
        return " | ".join(list(self._stderr)[-4:])

    def frames(self) -> Iterator[np.ndarray]:
        if self._process is None or self._process.stdout is None:
            raise CaptureError("frame source has not been started")
        stdout = self._process.stdout
        while True:
            data = stdout.read(self._frame_bytes)
            if len(data) != self._frame_bytes:
                returncode = self._process.poll()
                if self.config.source == "video" and returncode == 0:
                    return
                tail = self._error_tail()
                raise CaptureError(
                    "ffmpeg stopped (exit %s)%s"
                    % (returncode, (": " + tail) if tail else "")
                )
            yield np.frombuffer(data, dtype=np.uint8).reshape(
                (self.config.height, self.config.width, 3)
            ).copy()

    def __iter__(self) -> Iterator[np.ndarray]:
        return self.frames()

    def close(self) -> None:
        process = self._process
        self._process = None
        if process is None:
            return
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
        finally:
            if process.stdout is not None:
                process.stdout.close()
            if process.stderr is not None:
                process.stderr.close()
