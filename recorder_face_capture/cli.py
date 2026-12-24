"""Command line entry point for the recorder face capture service."""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

from .capture import CaptureError
from .config import Config, to_posix_path
from .queue import CaptureQueue
from .recognition import ReferenceIndex
from .service import RecorderService
from .vision import FaceDetector, crop_half_body, load_image, save_jpeg
from .vault import VaultClient, VaultError
from .watch import VideoWatcher, WatchState

LOGGER = logging.getLogger("recorder_face_capture")


def _load_config(args: argparse.Namespace) -> Config:
    path = args.config
    if path is None:
        default = Path("recorder-face-capture.json")
        if default.is_file():
            path = str(default)
    return Config.load(path)


def _configure_logging(config: Config, verbose: bool) -> None:
    level = logging.DEBUG if verbose else getattr(logging, config.log_level.upper(), logging.INFO)
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if config.log_file:
        handlers.append(logging.FileHandler(config.log_file, encoding="utf-8"))
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


def _print_json(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


# -- commands --------------------------------------------------------------
def command_init_config(args: argparse.Namespace) -> int:
    target = Path(args.path or "recorder-face-capture.example.json")
    if target.exists() and not args.force:
        print("refusing to overwrite %s (use --force)" % target)
        return 1
    Config().write(target)
    print("wrote %s" % target)
    return 0


def _list_dshow_video_devices(config: Config) -> list[str]:
    command = [
        config.ffmpeg_path,
        "-hide_banner",
        "-list_devices",
        "true",
        "-f",
        "dshow",
        "-i",
        "dummy",
    ]
    completed = subprocess.run(
        command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30
    )
    devices: list[str] = []
    for line in completed.stderr.splitlines():
        if "(video)" in line:
            name = line.split('"')[1] if '"' in line else line
            devices.append(name)
    return devices


def command_doctor(args: argparse.Namespace) -> int:
    config = _load_config(args)
    report: dict[str, object] = {
        "opencv": cv2.__version__,
        "numpy": np.__version__,
        "has_cv2_face": hasattr(cv2, "face"),
    }

    ffmpeg = shutil.which(config.ffmpeg_path) or (
        config.ffmpeg_path if Path(config.ffmpeg_path).is_file() else ""
    )
    report["ffmpeg"] = ffmpeg or "NOT FOUND"
    if ffmpeg:
        try:
            version = subprocess.run(
                [config.ffmpeg_path, "-version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
            ).stdout.splitlines()
            report["ffmpeg_version"] = version[0] if version else ""
        except (OSError, subprocess.TimeoutExpired) as exc:
            report["ffmpeg_version"] = "error: %s" % exc

    if config.source == "dshow":
        try:
            report["video_devices"] = _list_dshow_video_devices(config)
        except (OSError, subprocess.TimeoutExpired, IndexError) as exc:
            report["video_devices"] = "error: %s" % exc
    else:
        report["video_devices"] = "n/a (source=%s)" % config.source

    vault = VaultClient(config)
    available, reason = vault.available()
    report["vault"] = {"available": available, "reason": reason, "root": str(vault.root)}
    report["staging_dir"] = str(config.staging_posix)
    report["staging_exists"] = config.staging_posix.is_dir()
    report["watch_dirs"] = [
        {"path": directory, "exists": Path(to_posix_path(directory)).is_dir()}
        for directory in config.watch_dirs
    ]
    report["watch_state"] = str(WatchState.for_config(config).path)

    try:
        detector = FaceDetector(config)
        references = ReferenceIndex(config, detector).load()
        report["reference_photos"] = references.size
    except Exception as exc:  # noqa: BLE001 - doctor reports everything
        report["reference_photos"] = "error: %s" % exc

    try:
        report["pending_captures"] = len(CaptureQueue(config).pending)
    except Exception as exc:  # noqa: BLE001
        report["pending_captures"] = "error: %s" % exc

    _print_json(report)
    return 0 if report.get("ffmpeg") != "NOT FOUND" else 1


def command_snapshot(args: argparse.Namespace) -> int:
    config = _load_config(args)
    _configure_logging(config, args.verbose)
    service = RecorderService(config, dry_run=True)
    output = args.out or str(Path("captures") / "snapshot.jpg")
    _print_json(service.snapshot(output))
    return 0


def command_run(args: argparse.Namespace) -> int:
    config = _load_config(args)
    _configure_logging(config, args.verbose)
    service = RecorderService(config, dry_run=args.dry_run)
    try:
        captures = service.run(max_captures=args.max_captures)
    except CaptureError as exc:
        LOGGER.error("capture failed: %s", exc)
        return 1
    except KeyboardInterrupt:
        LOGGER.info("interrupted")
        return 0
    if args.max_captures:
        LOGGER.info("stopped after %d capture(s)", captures)
    return 0


def _watch_progress(dry_run: bool):
    def callback(event: str, **data: object) -> None:
        if event == "start":
            total = int(data["total"])
            skipped = int(data["skipped"])
            videos = int(data["videos"])
            images = int(data["images"])
            print(
                "卡里共 %d 个媒体文件：已处理过 %d 个，本次待处理 %d 个（视频 %d，照片 %d）。"
                % (total + skipped, skipped, total, videos, images),
                flush=True,
            )
            if total == 0:
                print("没有新的照片或视频需要处理。", flush=True)
        elif event == "file-start":
            print(
                "[%s/%s] 正在处理%s：%s"
                % (data["index"], data["total"], data["kind"], data["name"]),
                flush=True,
            )
        elif event == "file-done":
            if data["failed"]:
                print("  -> 处理失败，已跳过。", flush=True)
            elif int(data["captures"]) > 0:
                print("  -> 完成，新增待确认 %s 个。" % data["captures"], flush=True)
            else:
                print("  -> 完成。", flush=True)
        elif event == "done":
            total = int(data["total"])
            captures = int(data["captures"])
            failed = int(data["failed"])
            if total == 0:
                print("全部完成：没有新文件需要处理。", flush=True)
            else:
                suffix = "（dry-run，未写入档案）" if dry_run else ""
                print(
                    "全部处理完成：%d 个文件，新增待确认 %d 个，失败 %d 个%s。"
                    % (total, captures, failed, suffix),
                    flush=True,
                )
                if captures and not dry_run:
                    print(
                        "新抓拍的半身像在 人物档案/待确认/，可以看 待确认.md 或让我命名。",
                        flush=True,
                    )
    return callback


def command_watch(args: argparse.Namespace) -> int:
    config = _load_config(args)
    _configure_logging(config, args.verbose)
    if not config.watch_dirs:
        print(
            "watch_dirs 为空：请把记录仪 SD 卡目录填进配置（例如 [\"E:\\\\\"]），再运行 watch。",
            file=sys.stderr,
        )
        return 1
    if not args.verbose:
        logging.getLogger("recorder_face_capture").setLevel(logging.WARNING)
    service = RecorderService(config, dry_run=args.dry_run)
    watcher = VideoWatcher(config, service)
    if args.reset_state:
        watcher.reset_state()
        print("已清空处理记录：%s" % watcher.state.path, flush=True)
    try:
        if args.once:
            watcher.run(once=True, progress=_watch_progress(args.dry_run))
            return 0
        processed = watcher.run(once=False)
    except KeyboardInterrupt:
        LOGGER.info("interrupted")
        return 0
    print("处理了 %d 个文件。" % processed)
    return 0


def command_queue(args: argparse.Namespace) -> int:
    config = _load_config(args)
    queue = CaptureQueue(config)
    rows = [
        {
            "id": record.id,
            "time": record.time,
            "cluster": record.cluster,
            "image": str(queue.locate(record)),
        }
        for record in queue.pending
    ]
    if args.json:
        _print_json(rows)
    else:
        for row in rows:
            print("%s  cluster=%-3s  %s  %s" % (row["id"], row["cluster"], row["time"], row["image"]))
        if not rows:
            print("队列为空。")
    return 0


def command_name(args: argparse.Namespace) -> int:
    config = _load_config(args)
    _configure_logging(config, args.verbose)
    queue = CaptureQueue(config)
    record = queue.find(args.id)
    if record is None:
        print("找不到抓拍记录：%s" % args.id, file=sys.stderr)
        return 1
    if not record.pending:
        print("抓拍 %s 已命名：%s" % (args.id, record.name), file=sys.stderr)
        return 1
    photo = queue.locate(record)
    if not photo.is_file():
        print("抓拍图不存在：%s" % photo, file=sys.stderr)
        return 1

    vault = VaultClient(config)
    available, reason = vault.available()
    if not available:
        print("人物档案工具不可用：%s" % reason, file=sys.stderr)
        return 1

    fields = {}
    for item in args.field or []:
        if "=" not in item:
            print("--field 需要 键=值：%s" % item, file=sys.stderr)
            return 1
        key, value = item.split("=", 1)
        fields[key] = value

    try:
        if vault.exists(args.name):
            vault.set_photo(args.name, str(photo))
            if fields:
                vault.set_fields(args.name, fields=fields)
            action = "已补充照片"
        else:
            vault.add(
                args.name,
                photo_path=str(photo),
                relation=args.relation,
                tags=args.tags,
                fields=fields,
            )
            action = "已新建人物"
    except VaultError as exc:
        print("写入人物档案失败：%s" % exc, file=sys.stderr)
        return 1

    changed = queue.mark_named(args.id, args.name)
    print("%s：%s（同时标记了 %d 条待确认抓拍）" % (action, args.name, changed))
    return 0


def command_enroll(args: argparse.Namespace) -> int:
    config = _load_config(args)
    _configure_logging(config, args.verbose)
    photo = Path(to_posix_path(args.photo))
    if not photo.is_file():
        print("照片不存在：%s" % photo, file=sys.stderr)
        return 1
    vault = VaultClient(config)
    available, reason = vault.available()
    if not available:
        print("人物档案工具不可用：%s" % reason, file=sys.stderr)
        return 1
    try:
        if vault.exists(args.name):
            vault.set_photo(args.name, str(photo))
            print("已为 %s 设置参考照片" % args.name)
        else:
            vault.add(
                args.name,
                photo_path=str(photo),
                relation=args.relation,
                tags=args.tags,
            )
            print("已新建人物 %s 并设置参考照片" % args.name)
    except VaultError as exc:
        print("写入人物档案失败：%s" % exc, file=sys.stderr)
        return 1
    return 0


def command_test_image(args: argparse.Namespace) -> int:
    config = _load_config(args)
    _configure_logging(config, args.verbose)
    image = load_image(to_posix_path(args.image))
    if image is None:
        print("无法读取图片：%s" % args.image, file=sys.stderr)
        return 1
    detector = FaceDetector(config)
    faces = detector.detect(image)
    result: dict[str, object] = {
        "image": args.image,
        "faces": [{"x": f.x, "y": f.y, "w": f.w, "h": f.h} for f in faces],
    }
    if faces and args.out:
        crop = crop_half_body(image, faces[0], config)
        if crop is not None:
            save_jpeg(args.out, crop)
            result["portrait"] = args.out
    _print_json(result)
    return 0


# -- parser ----------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m recorder_face_capture",
        description="Capture half-body portraits from the ZUOFU L9 UVC stream and file them into the Obsidian person archive.",
    )
    parser.add_argument("-c", "--config", help="JSON configuration file")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init-config", help="write an example configuration")
    init_parser.add_argument("path", nargs="?")
    init_parser.add_argument("--force", action="store_true")
    init_parser.set_defaults(handler=command_init_config)

    doctor_parser = subparsers.add_parser("doctor", help="check the local setup")
    doctor_parser.set_defaults(handler=command_doctor)

    snapshot_parser = subparsers.add_parser("snapshot", help="grab one frame and detect faces")
    snapshot_parser.add_argument("--out", help="output preview path")
    snapshot_parser.set_defaults(handler=command_snapshot)

    run_parser = subparsers.add_parser("run", help="run the capture loop")
    run_parser.add_argument("--dry-run", action="store_true", help="do not write to the archive")
    run_parser.add_argument("--max-captures", type=int, default=0)
    run_parser.set_defaults(handler=command_run)

    watch_parser = subparsers.add_parser(
        "watch", help="process new photos/videos from watch_dirs (for example the SD card)"
    )
    watch_parser.add_argument("--once", action="store_true", help="scan and process once, then exit")
    watch_parser.add_argument("--dry-run", action="store_true", help="do not write to the archive")
    watch_parser.add_argument(
        "--reset-state", action="store_true", help="forget previously processed files"
    )
    watch_parser.set_defaults(handler=command_watch)

    queue_parser = subparsers.add_parser("queue", help="list pending captures")
    queue_parser.add_argument("--json", action="store_true")
    queue_parser.set_defaults(handler=command_queue)

    name_parser = subparsers.add_parser("name", help="name a pending capture")
    name_parser.add_argument("id")
    name_parser.add_argument("name")
    name_parser.add_argument("--relation", default="朋友")
    name_parser.add_argument("--tags", nargs="*", default=[])
    name_parser.add_argument("--field", action="append")
    name_parser.set_defaults(handler=command_name)

    enroll_parser = subparsers.add_parser("enroll", help="add a reference photo for a person")
    enroll_parser.add_argument("name")
    enroll_parser.add_argument("photo")
    enroll_parser.add_argument("--relation", default="朋友")
    enroll_parser.add_argument("--tags", nargs="*", default=[])
    enroll_parser.set_defaults(handler=command_enroll)

    test_parser = subparsers.add_parser("test-image", help="detect faces in a still image")
    test_parser.add_argument("image")
    test_parser.add_argument("--out", help="write the half-body crop here")
    test_parser.set_defaults(handler=command_test_image)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except (CaptureError, VaultError, ValueError, FileNotFoundError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
