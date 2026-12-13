"""Motion detection, face detection and portrait cropping."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .config import Config


@dataclass(frozen=True)
class Face:
    """A face rectangle in full-frame pixels."""

    x: int
    y: int
    w: int
    h: int

    @property
    def area(self) -> int:
        return self.w * self.h

    @property
    def center(self) -> tuple[int, int]:
        return self.x + self.w // 2, self.y + self.h // 2


class MotionDetector:
    """Cheap frame-difference motion detector.

    It works on a downscaled grayscale copy of each frame and reports the
    fraction of pixels that changed by more than ``motion_pixel_delta``.
    """

    def __init__(self, config: Config) -> None:
        self.config = config
        self._previous: np.ndarray | None = None

    def reset(self) -> None:
        self._previous = None

    def update(self, frame: np.ndarray) -> tuple[bool, float]:
        height, width = frame.shape[:2]
        scale = self.config.detect_width / width
        target = (self.config.detect_width, max(1, int(height * scale)))
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray = cv2.resize(gray, target, interpolation=cv2.INTER_AREA)
        gray = cv2.GaussianBlur(gray, (5, 5), 0)

        if self._previous is None or self._previous.shape != gray.shape:
            self._previous = gray
            return False, 0.0

        difference = cv2.absdiff(self._previous, gray)
        _, changed = cv2.threshold(
            difference, self.config.motion_pixel_delta, 255, cv2.THRESH_BINARY
        )
        ratio = float(cv2.countNonZero(changed)) / float(changed.size)
        self._previous = gray
        return ratio >= self.config.motion_threshold, ratio


class FaceDetector:
    """Haar cascade face detector.

    OpenCV ships the cascade data, so no model download is required.
    """

    CASCADE_NAME = "haarcascade_frontalface_default.xml"

    def __init__(self, config: Config) -> None:
        cascade_path = Path(cv2.data.haarcascades) / self.CASCADE_NAME
        self.config = config
        self.cascade = cv2.CascadeClassifier(str(cascade_path))
        if self.cascade.empty():
            raise RuntimeError("could not load the OpenCV face cascade: %s" % cascade_path)

    def detect(self, frame: np.ndarray) -> list[Face]:
        height, width = frame.shape[:2]
        scale = self.config.detect_width / width
        small_size = (self.config.detect_width, max(1, int(height * scale)))
        small = cv2.resize(frame, small_size, interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        gray = cv2.equalizeHist(gray)

        min_side = max(20, int(self.config.min_face_width * scale))
        boxes = self.cascade.detectMultiScale(
            gray,
            scaleFactor=1.1,
            minNeighbors=5,
            minSize=(min_side, min_side),
        )

        faces: list[Face] = []
        for x, y, w, h in boxes:
            full_x = int(round(x / scale))
            full_y = int(round(y / scale))
            full_w = int(round(w / scale))
            full_h = int(round(h / scale))
            full_x = max(0, min(full_x, width - 1))
            full_y = max(0, min(full_y, height - 1))
            full_w = max(1, min(full_w, width - full_x))
            full_h = max(1, min(full_h, height - full_y))
            faces.append(Face(full_x, full_y, full_w, full_h))

        faces.sort(key=lambda face: face.area, reverse=True)
        return faces


def crop_half_body(
    frame: np.ndarray, face: Face, config: Config
) -> np.ndarray | None:
    """Return a head-and-torso crop around ``face``.

    The rectangle is relative to the face size: 0.9 face-heights above, 4.2
    below (head plus shoulders and chest) and 1.8 face-widths on each side.
    Returns ``None`` when the resulting crop would be degenerate.
    """
    height, width = frame.shape[:2]
    center_x = face.x + face.w / 2.0
    left = center_x - config.crop_side_margin * face.w
    right = center_x + config.crop_side_margin * face.w
    top = face.y - config.crop_top_margin * face.h
    bottom = face.y + face.h + config.crop_bottom_margin * face.h

    x0 = max(0, int(round(left)))
    y0 = max(0, int(round(top)))
    x1 = min(width, int(round(right)))
    y1 = min(height, int(round(bottom)))
    if x1 - x0 < 40 or y1 - y0 < 40:
        return None
    return frame[y0:y1, x0:x1].copy()


def face_quality(
    frame: np.ndarray, face: Face, config: Config
) -> tuple[bool, float, float]:
    """Return ``(acceptable, sharpness, brightness)`` for a face rectangle."""
    crop = frame[face.y : face.y + face.h, face.x : face.x + face.w]
    if crop.size == 0:
        return False, 0.0, 0.0
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    brightness = float(gray.mean())
    acceptable = (
        sharpness >= config.min_sharpness
        and config.min_brightness <= brightness <= config.max_brightness
    )
    return acceptable, sharpness, brightness


def face_chip(frame: np.ndarray, face: Face) -> np.ndarray | None:
    """Return an equalised 100x100 grayscale chip used for matching."""
    crop = frame[face.y : face.y + face.h, face.x : face.x + face.w]
    if crop.size == 0:
        return None
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    chip = cv2.resize(gray, (100, 100), interpolation=cv2.INTER_AREA)
    return cv2.equalizeHist(chip)


def dhash(image: np.ndarray) -> int:
    """64-bit difference hash used for cheap duplicate detection."""
    gray = image
    if gray.ndim == 3:
        gray = cv2.cvtColor(gray, cv2.COLOR_BGR2GRAY)
    resized = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    bits = (resized[:, 1:] > resized[:, :-1]).flatten()
    value = 0
    for bit in bits:
        value = (value << 1) | int(bool(bit))
    return value


def load_image(path: str | Path) -> np.ndarray | None:
    """Read an image from a path that may contain non-ASCII characters."""
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
    except OSError:
        return None
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def save_jpeg(path: str | Path, image: np.ndarray, quality: int = 92) -> None:
    """Write a JPEG to a path that may contain non-ASCII characters."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    suffix = path.suffix.lower() or ".jpg"
    parameters = [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)]
    ok, encoded = cv2.imencode(suffix, image, parameters)
    if not ok:
        raise RuntimeError("could not encode image for %s" % path)
    encoded.tofile(str(path))
