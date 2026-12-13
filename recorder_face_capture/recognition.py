"""Face matching against the Obsidian person archive.

The archive currently has no real reference photos (every note uses the
default avatar), so the reference index is usually empty.  The code is written
so that dropping a real photo into ``照片/`` and referencing it from a person
note immediately makes that person recognisable.

Matching uses OpenCV's LBPH recogniser.  It is small, runs on the CPU and needs
no downloaded model, which keeps the tool self-contained.  The trade-off is
that it is less robust than a deep embedding model; the review queue makes
mistakes cheap to correct.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .config import Config, to_posix_path
from .vision import FaceDetector, face_chip, load_image

LOGGER = logging.getLogger(__name__)

_DEFAULT_PHOTO_MARKERS = ("_默认头像", "默认头像")


@dataclass(frozen=True)
class Reference:
    name: str
    photo: str
    chip: np.ndarray


def parse_frontmatter(text: str) -> dict[str, str]:
    """Parse the small YAML front matter block used by the vault notes."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    data: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        data[key.strip()] = value.strip()
    return data


def _photo_field(raw: str) -> str:
    if not raw:
        return ""
    match = re.search(r"\[\[([^\]|]+)", raw)
    if match:
        return match.group(1).strip()
    return raw.strip().strip('"').strip("'")


def _is_default_photo(name: str) -> bool:
    stem = Path(name).stem
    return any(marker in stem for marker in _DEFAULT_PHOTO_MARKERS)


class ReferenceIndex:
    """Recognise a face chip as one of the people already in the archive."""

    def __init__(self, config: Config, detector: FaceDetector) -> None:
        self.config = config
        self.detector = detector
        self.references: list[Reference] = []
        self.labels: dict[int, str] = {}
        self._name_to_label: dict[str, int] = {}
        self._recogniser: "cv2.face.LBPHFaceRecognizer | None" = None

    @property
    def size(self) -> int:
        return len(self.references)

    def load(self) -> "ReferenceIndex":
        self.references = []
        self.labels = {}
        self._name_to_label = {}
        self._recogniser = None

        person_dir = to_posix_path(self.config.vault_root) + "/人物"
        photo_dir = Path(to_posix_path(self.config.vault_root)) / "照片"
        person_path = Path(person_dir)
        if not person_path.is_dir():
            LOGGER.warning("person directory not found: %s", person_path)
            return self

        for note in sorted(person_path.glob("*.md")):
            try:
                fields = parse_frontmatter(note.read_text(encoding="utf-8"))
            except OSError:
                LOGGER.debug("could not read %s", note)
                continue
            photo_name = _photo_field(fields.get("照片", ""))
            if not photo_name or _is_default_photo(photo_name):
                continue
            photo_path = photo_dir / photo_name
            if not photo_path.is_file():
                LOGGER.debug("photo missing for %s: %s", note.stem, photo_path)
                continue
            image = load_image(photo_path)
            if image is None:
                continue
            faces = self.detector.detect(image)
            if not faces:
                LOGGER.info("no face in reference photo for %s: %s", note.stem, photo_path)
                continue
            chip = face_chip(image, faces[0])
            if chip is None:
                continue
            self.references.append(Reference(note.stem, str(photo_path), chip))
            LOGGER.info("reference loaded: %s", note.stem)

        self._rebuild()
        return self

    def _rebuild(self) -> None:
        self.labels = {}
        self._name_to_label = {}
        self._recogniser = None
        if not self.references:
            return
        chips = []
        labels = []
        for index, reference in enumerate(self.references, start=1):
            chips.append(reference.chip)
            labels.append(index)
            self.labels[index] = reference.name
            self._name_to_label[reference.name] = index
        recogniser = cv2.face.LBPHFaceRecognizer_create()
        recogniser.train(chips, np.asarray(labels, dtype=np.int32))
        self._recogniser = recogniser

    def match(self, chip: np.ndarray) -> tuple[str | None, float]:
        """Return ``(name, distance)``; name is ``None`` when below confidence."""
        if self._recogniser is None:
            return None, float("inf")
        label, distance = self._recogniser.predict(chip)
        distance = float(distance)
        name = self.labels.get(int(label))
        if name is None or distance > self.config.match_threshold:
            return None, distance
        return name, distance

    def add_live(self, name: str, chip: np.ndarray) -> None:
        """Add a just-named person so later frames in this run match them."""
        if name in self._name_to_label:
            return
        self.references.append(Reference(name, "", chip))
        self._rebuild()


class UnknownClusterer:
    """Group unknown faces so the same stranger is queued once."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.chips: list[np.ndarray] = []
        self.labels: list[int] = []
        self._recogniser: "cv2.face.LBPHFaceRecognizer | None" = None

    @property
    def next_label(self) -> int:
        return (max(self.labels) + 1) if self.labels else 1

    def add_known(self, chip: np.ndarray, label: int) -> None:
        self.chips.append(chip)
        self.labels.append(int(label))
        self._recogniser = None

    def _ensure(self) -> None:
        if self._recogniser is not None or not self.chips:
            return
        recogniser = cv2.face.LBPHFaceRecognizer_create()
        recogniser.train(self.chips, np.asarray(self.labels, dtype=np.int32))
        self._recogniser = recogniser

    def _remember(self, chip: np.ndarray, label: int) -> None:
        self.chips.append(chip)
        self.labels.append(label)
        self._recogniser = None

    def identify(self, chip: np.ndarray) -> tuple[int, float]:
        """Return ``(cluster_id, distance)`` for a new face chip."""
        if not self.chips:
            label = self.next_label
            self._remember(chip, label)
            return label, 0.0

        self._ensure()
        assert self._recogniser is not None
        label, distance = self._recogniser.predict(chip)
        distance = float(distance)
        label = int(label)
        if distance <= self.config.cluster_threshold:
            self._remember(chip, label)
            return label, distance

        new_label = self.next_label
        self._remember(chip, new_label)
        return new_label, distance
