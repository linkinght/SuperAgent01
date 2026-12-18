"""The capture loop that ties camera, vision, queue and archive together."""

from __future__ import annotations

import logging
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path

import numpy as np

from .capture import FrameSource
from .config import Config, to_posix_path, to_windows_path
from .queue import CaptureQueue, CaptureRecord
from .recognition import ReferenceIndex, UnknownClusterer
from .vision import (
    Face,
    FaceDetector,
    MotionDetector,
    crop_half_body,
    face_chip,
    face_quality,
    load_image,
    save_jpeg,
)
from .vault import VaultClient, VaultError

LOGGER = logging.getLogger(__name__)


class RecorderService:
    def __init__(self, config: Config, dry_run: bool = False) -> None:
        self.config = config
        self.dry_run = dry_run
        self.motion = MotionDetector(config)
        self.detector = FaceDetector(config)
        self.references = ReferenceIndex(config, self.detector).load()
        self.clusterer = UnknownClusterer(config)
        self.queue = CaptureQueue(config)
        self.vault = VaultClient(config)
        self._consecutive = 0
        self._last_motion = 0.0
        self._last_capture = 0.0
        self._active_source = config.source
        self._restore_clusters()

    # -- startup helpers ---------------------------------------------------
    def _restore_clusters(self) -> None:
        """Rebuild unknown-face clusters from pending queue images."""
        restored = 0
        for record in self.queue.pending:
            path = self.queue.locate(record)
            image = load_image(path)
            if image is None:
                continue
            faces = self.detector.detect(image)
            if not faces:
                continue
            chip = face_chip(image, faces[0])
            if chip is None:
                continue
            self.clusterer.add_known(chip, record.cluster)
            restored += 1
        if restored:
            LOGGER.info("restored %d pending face cluster samples", restored)

    def _vault_ready(self) -> bool:
        if self.dry_run:
            return False
        available, reason = self.vault.available()
        if not available:
            LOGGER.warning("archive unavailable, working in queue-only mode: %s", reason)
            return False
        return True

    # -- main loop ---------------------------------------------------------
    def run(self, max_captures: int = 0) -> int:
        """Run until interrupted (or until ``max_captures`` were saved)."""
        captures = 0
        self._active_source = self.config.source
        self._vault_ready()
        LOGGER.info(
            "starting capture: source=%s fps=%s references=%d",
            self.config.source,
            self.config.fps,
            self.references.size,
        )
        with FrameSource(self.config) as source:
            for frame in source:
                if self.process_frame(frame):
                    captures += 1
                    if max_captures and captures >= max_captures:
                        break
        return captures

    def process_video(self, path: str, fps: float | None = None, realtime: bool = False) -> int:
        """Process one recorded video (SD-card import) and return capture count.

        The motion/capture state is reset per file so a new clip starts clean;
        the reference index, queue and archive client are reused.
        """
        video_path = str(path)
        if (
            os.name == "posix"
            and self.config.ffmpeg_path.lower().endswith(".exe")
            and video_path.startswith("/mnt/")
        ):
            video_path = to_windows_path(video_path)
        video_config = self.config.with_overrides(
            {
                "source": "video",
                "video": video_path,
                "fps": fps if fps is not None else self.config.watch_fps,
                "realtime": realtime,
            }
        )
        self.motion.reset()
        self._consecutive = 0
        self._last_motion = 0.0
        self._last_capture = 0.0
        self._active_source = "video"
        captures = 0
        LOGGER.info(
            "processing video %s at %s fps (realtime=%s)",
            video_path,
            video_config.fps,
            realtime,
        )
        with FrameSource(video_config) as source:
            for frame in source:
                if self.process_frame(frame):
                    captures += 1
        return captures

    def process_image(self, path: str) -> int:
        """Process one still photo and capture every acceptable face.

        Used for the photos on the recorder SD card.  Unlike video frames
        there is no motion gate; each detected face is matched or queued.
        """
        image_path = to_posix_path(str(path))
        image = load_image(image_path)
        if image is None:
            raise ValueError("could not read image: %s" % path)
        self._active_source = "image"
        self._consecutive = 0
        self._last_motion = 0.0
        self._last_capture = 0.0
        faces = self.detector.detect(image)
        LOGGER.info("processing image %s: %d face(s)", image_path, len(faces))
        captures = 0
        for face in faces:
            if face.w < self.config.min_face_width:
                continue
            acceptable, sharpness, brightness = face_quality(image, face, self.config)
            if not acceptable:
                LOGGER.debug(
                    "face rejected in image: sharpness=%.1f brightness=%.1f",
                    sharpness,
                    brightness,
                )
                continue
            if self._capture(image, face) is not None:
                captures += 1
        return captures

    def process_frame(self, frame: np.ndarray) -> CaptureRecord | None:
        motion, ratio = self.motion.update(frame)
        now = time.monotonic()
        if motion:
            self._last_motion = now
        active = motion or (now - self._last_motion) <= self.config.active_seconds
        if not active:
            self._consecutive = 0
            return None

        faces = self.detector.detect(frame)
        if not faces:
            self._consecutive = 0
            return None

        face = faces[0]
        acceptable, sharpness, brightness = face_quality(frame, face, self.config)
        if not acceptable:
            LOGGER.debug(
                "face rejected: sharpness=%.1f brightness=%.1f", sharpness, brightness
            )
            self._consecutive = 0
            return None

        self._consecutive += 1
        if self._consecutive < self.config.consecutive_frames:
            return None
        if (now - self._last_capture) < self.config.cooldown_seconds:
            return None

        self._consecutive = 0
        self._last_capture = now
        LOGGER.info(
            "motion=%.3f face=%dx%d at (%d,%d) sharpness=%.1f brightness=%.1f",
            ratio,
            face.w,
            face.h,
            face.x,
            face.y,
            sharpness,
            brightness,
        )
        return self._capture(frame, face)

    # -- capture handling --------------------------------------------------
    def _capture(self, frame: np.ndarray, face: Face) -> CaptureRecord | None:
        crop = crop_half_body(frame, face, self.config)
        chip = face_chip(frame, face)
        if crop is None or chip is None:
            return None

        name, distance = (None, float("inf"))
        if self.references.size:
            name, distance = self.references.match(chip)

        if name is not None:
            LOGGER.info("matched %s (distance %.1f)", name, distance)
            self._fill_person_photo(name, crop)
            return None

        cluster, cluster_distance = self.clusterer.identify(chip)
        LOGGER.info(
            "unknown face: cluster=%d distance=%.1f (reference=%d)",
            cluster,
            cluster_distance,
            self.references.size,
        )
        if self.queue.recent_cluster(cluster, self.config.dedup_seconds):
            LOGGER.info("cluster %d captured recently, skipping", cluster)
            return None

        if self.dry_run:
            LOGGER.info("dry run: would queue a portrait for cluster %d", cluster)
            return None

        record = self.queue.add(
            crop,
            cluster,
            [face.x, face.y, face.w, face.h],
            source=self._active_source,
        )
        LOGGER.info("queued portrait %s", record.id)
        if self.config.stranger_policy == "create":
            self._create_placeholder(record, chip)
        return record

    def _fill_person_photo(self, name: str, crop: np.ndarray) -> None:
        if self.dry_run:
            LOGGER.info("dry run: would fill photo for %s", name)
            return
        if not self._vault_ready():
            return
        temporary_root = self.config.staging_posix / ".tmp"
        temporary_root.mkdir(parents=True, exist_ok=True)
        temporary_dir = Path(tempfile.mkdtemp(prefix="recorder-known-", dir=temporary_root))
        photo = temporary_dir / "portrait.jpg"
        try:
            save_jpeg(photo, crop)
            changed, message = self.vault.fill_missing_photo(name, str(photo))
            if changed:
                LOGGER.info("filled missing photo for %s", name)
            else:
                LOGGER.info("photo not changed for %s: %s", name, message.strip()[:200])
        except VaultError as exc:
            LOGGER.warning("could not update %s: %s", name, exc)
        finally:
            try:
                photo.unlink(missing_ok=True)
                temporary_dir.rmdir()
            except OSError:
                pass

    def _create_placeholder(self, record: CaptureRecord, chip: np.ndarray) -> None:
        if not self._vault_ready():
            return
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        name = "陌生人-%s" % stamp
        photo = str(self.queue.locate(record))
        try:
            self.vault.add(
                name,
                photo_path=photo,
                relation="陌生人",
                tags=["陌生人", "待确认"],
                fields={
                    "备注": "记录仪自动抓拍于 %s，待确认姓名"
                    % record.time.replace("T", " ")[:19]
                },
            )
        except VaultError as exc:
            LOGGER.warning("could not create placeholder profile: %s", exc)
            return
        self.queue.mark_named(record.id, name)
        self.references.add_live(name, chip)
        LOGGER.info("created placeholder profile %s", name)

    # -- one-shot helpers --------------------------------------------------
    def snapshot(self, output: str) -> dict[str, object]:
        """Grab one frame, detect faces and save a preview."""
        with FrameSource(self.config) as source:
            for frame in source:
                faces = self.detector.detect(frame)
                target = Path(output)
                target.parent.mkdir(parents=True, exist_ok=True)
                save_jpeg(target, frame)
                result: dict[str, object] = {
                    "frame": str(target),
                    "faces": len(faces),
                    "width": int(frame.shape[1]),
                    "height": int(frame.shape[0]),
                }
                if faces:
                    crop = crop_half_body(frame, faces[0], self.config)
                    if crop is not None:
                        crop_path = target.with_name(target.stem + "-portrait.jpg")
                        save_jpeg(crop_path, crop)
                        result["portrait"] = str(crop_path)
                    result["face_box"] = [
                        faces[0].x,
                        faces[0].y,
                        faces[0].w,
                        faces[0].h,
                    ]
                return result
        return {"faces": 0, "error": "no frame received"}
