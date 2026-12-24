# Recorder face capture (ZUOFU L9 → Obsidian)

This tool watches the **ZUOFU/佐夫 L9 bike recorder** in either of its USB
modes:

- **PC Camera (UVC)** — captures portraits live from the stream while the
  recorder is connected (`run`).
- **Storage (SD card)** — scans the mounted card/folder for new **photos and
  videos** and processes the media recorded while riding (`watch`).  This is
  the mode for “connect the recorder after a ride and click once”.

In both modes it detects motion and faces, crops a head-and-torso portrait and
files the portrait into the Obsidian person archive through the archive's own
`档案.ps1` tool.

It does **not** modify the recorder firmware.  The L9 exposes a standard USB
video stream (`GENERAL - UVC`, 1280×720 MJPEG) or a USB mass-storage card;
motion detection and capture run on the computer.

## How it decides where a portrait goes

1. **Known person** – the face is compared with the photos referenced by the
   person notes in `人物/`.  If a match is found and the note still uses
   `_默认头像.png` (or has no photo), the portrait is copied into `照片/` and
   the note is updated with `档案.ps1 photo`.
2. **Unknown face** – the portrait is stored in `人物档案/待确认/` and listed
   in `待确认.md`.  This is the default (`stranger_policy: "stage"`) because
   the archive currently has **no real reference photos**: every one of the
   existing notes points at the default avatar, so the tool cannot know who
   is who.  Name a queued capture with the `name` command (or tell the DSH
   bot “这是某某”) and the person is created/filled; future frames match them.
3. **Automatic stranger profiles** – set `"stranger_policy": "create"` to let
   the tool create a placeholder note named `陌生人-<timestamp>` with the tag
   `待确认` when an unknown face cannot be matched.  This is off by default
   because it can create many notes and because a placeholder name is not a
   real identity; it also follows the archive rule “don't fabricate fields”.

## Requirements

- Python 3.10+ on the computer that runs the service (WSL is fine).
- `pip install -r requirements.txt` (OpenCV contrib is used for LBPH matching).
- `ffmpeg` available to the process.  On this machine the Windows build is
  `/mnt/d/oopz/ffmpeg.exe`; set `"ffmpeg"` in the config to that path.
- The Obsidian vault at `D:\dataBase\本地数据库\人物档案` and its
  `工具\档案.ps1` (already present).
- The recorder connected by USB and set to **PC Camera** mode.  `ffmpeg`
  should list the device as `GENERAL - UVC ` (note the trailing space).

## Quick start

```bash
cp config.example.json recorder-face-capture.json
# edit "ffmpeg" (and the vault paths if they differ)
python -m recorder_face_capture doctor
python -m recorder_face_capture snapshot --out captures/snapshot.jpg
python -m recorder_face_capture run --dry-run      # verify before writing
python -m recorder_face_capture run                # live service
```

`run` keeps running until Ctrl+C.  It writes matched photos to the archive and
unknown portraits to `待确认/`.  Use `--dry-run` to log matches without writing
anything.

## SD-card import (photos and videos)

Set `watch_dirs` to the folder(s) that appear when the recorder is plugged in
in **storage/USB** mode.  For a typical card the `DCIM` folder is enough;
scanning is recursive and only the configured extensions are used (videos and
photos):

```json
"watch_dirs": ["E:\\DCIM"],
"watch_extensions": [".mp4", ".mov", ".avi", ".m4v", ".mkv", ".jpg", ".jpeg", ".png", ".webp", ".bmp"],
"watch_poll_seconds": 15,
"watch_settle_seconds": 5,
"watch_fps": 3,
"watch_process_existing": true
```

Then run:

```bash
python -m recorder_face_capture watch              # keep watching
python -m recorder_face_capture watch --once       # process everything now
python -m recorder_face_capture watch --once --dry-run
python -m recorder_face_capture watch --reset-state
```

The watcher records processed files (size + mtime) in
`人物档案/待确认/watch_state.json`; delete it or use `--reset-state` to
reprocess.  A file that is still being copied is retried until its size and
mtime stop changing (the `watch_settle_seconds` delay).  Use `--dry-run` first
if you want to see which faces would match without writing.

The recorder cannot be in PC Camera and storage mode at the same time: use
`watch` for the SD card after a ride, and `run` for the live PC Camera stream.

### Manual launcher (no auto-start)

Connect the recorder in storage/USB mode so the card appears as a drive (G: in
this installation), then double-click `scripts/start_watch.bat` (or the
installed copy).  The script checks for G:, mounts it into WSL if needed and
runs `watch --once`, which processes new photos/videos and exits.  It opens a
console while it runs and pauses at the end so you can read the result.  There
is no startup entry; nothing runs at Windows logon.  Edit `REPO` / `CONFIG` /
`PYTHON` in the script if your checkout or virtualenv differs.

The run prints the number of media files on the card, how many were already
processed, and how many are pending (videos vs. photos), then `[i/N] 正在处理...`
for each file, a per-file result and a final `全部处理完成...` summary.  The
launcher also shows a completion banner and beeps when the command exits.
Pass `-v` to `watch` for the detailed technical log.

The `.bat` is saved in **GBK/CP936** with CRLF line endings, sets `chcp 936`,
and runs Python with `PYTHONIOENCODING=gbk`, so the Chinese progress displays
correctly in the Chinese Windows console.  Keep that encoding when editing it;
if you switch the file to UTF-8, also switch to `chcp 65001` and
`PYTHONIOENCODING=utf-8`.  (A UTF-8 batch/console mismatch shows mojibake.)

For a persistent folder watcher (for example an always-on mini PC) use
`watch` without `--once`; for a one-off run after connecting the card use
`--once`.  The per-file state in `待确认/watch_state.json` means a second
click only processes newly added files; delete that file or use
`--reset-state` to force everything again.

### Reviewing and naming unknown faces

```bash
python -m recorder_face_capture queue
python -m recorder_face_capture name <capture-id> "李四" --relation 朋友
python -m recorder_face_capture enroll "李四" /path/to/photo.jpg
```

`name` adds the person if needed and attaches the queued portrait.  Once a
real photo exists in the vault, the next run indexes it automatically.
`enroll` is the fastest way to seed reference photos for people you already
know; with a few references per person, matching becomes useful.

## Configuration

| key | meaning |
| --- | --- |
| `source` | `dshow` (Windows UVC), `v4l2` (Linux camera) or `video` (recorded file) |
| `ffmpeg` | ffmpeg executable; a Windows path is translated for WSL |
| `device` | UVC device name, `GENERAL - UVC ` for the L9 |
| `width`, `height`, `fps` | capture resolution and processing rate |
| `realtime` | only for `source: video`: `true` plays in real time, `false` (watcher) processes fast |
| `detect_width` | width used for motion/face detection (the full frame is kept for crops) |
| `motion_threshold` | fraction of changed pixels that counts as motion |
| `min_face_width` | smallest accepted face, in full-frame pixels |
| `consecutive_frames` | face must be seen this many frames before a capture |
| `cooldown_seconds`, `dedup_seconds` | limits on repeated captures |
| `crop_*` | half-body crop margins, in face-box multiples |
| `match_threshold` | LBPH distance below which a known person is accepted |
| `fill_only_missing` | never overwrite a real photo (`true` by default) |
| `stranger_policy` | `stage` (default) or `create` |
| `vault_root`, `vault_script`, `vault_launcher`, `powershell` | archive tool access |
| `staging_dir` | review queue folder (default `人物档案/待确认`) |
| `watch_dirs` | folders scanned by `watch` (SD card path(s), e.g. `["E:\\"]`) |
| `watch_extensions` | video and photo suffixes to process (case-insensitive) |
| `watch_poll_seconds` | how often the watcher rescans |
| `watch_settle_seconds` | how long a file must stay unchanged before processing |
| `watch_fps` | frames per second used when decoding a recorded video |
| `watch_state` | processed-file state path; empty uses `<staging_dir>/watch_state.json` |
| `watch_process_existing` | `true` processes existing media on the first run; `false` starts from new files |

## Tests

```bash
python -m unittest discover -v
```

Tests skip the OpenCV-dependent cases when OpenCV is not installed; the
runtime requirements include it.

## Limitations

- The L9's UVC stream is 1280×720 MJPEG and the lens/room must have enough
  light.  A black frame usually means the lens cap/mount is on or the scene is
  dark.
- Face detection uses OpenCV's frontal-face cascade, so profile views and very
  small faces can be missed; the capture trigger also requires motion.
- Matching uses LBPH.  It is fast and needs no model download, but it is less
  robust than a deep face-embedding model, especially with profile angles and
  strong lighting changes.  The review queue is the safety net; you can add
  better reference photos or switch to a deep model later.
- If the archive has **no real reference photos**, the first captures all go
  to `待确认`; name them once (or use `enroll`) and later captures of the same
  people match.  The placeholder profiles created from group photos
  (`合影-001…`) already act as references; map their IDs to real names when
  convenient.
- Photos of strangers are sensitive personal information.  The tool is fully
  local (no upload); use it only where you have a lawful basis and the consent
  the archive's own usage note asks for.
- The computer must be on and the service running.  `run` needs PC Camera
  mode; `watch` needs storage mode with the card mounted.  The recorder alone
  cannot run the face/archive logic.
- The camera's own motion-detection mode still writes to the SD card; `watch`
  processes those photos/videos when the card is connected.  Nothing runs at
  Windows logon; the manual launcher is the default workflow.
