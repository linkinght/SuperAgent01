@echo off
REM Manual launcher: process the recorder SD card (G:) photos and videos.
REM Edit REPO / CONFIG / PYTHON if your checkout or virtualenv differs.
set REPO=/home/zy/src/recorder-face-capture
set CONFIG=%REPO%/recorder-face-capture.json
set PYTHON=/home/zy/.venvs/recorder/bin/python
if not exist G:\ (
  echo 未检测到 G: 盘。请先把记录仪切到存储模式并连接电脑，再双击本文件。
  pause
  exit /b 1
)
wsl.exe -u root -e sh -c "mkdir -p /mnt/g; mount | grep -q ' /mnt/g ' || mount -t drvfs G: /mnt/g"
wsl.exe -e bash -lc "cd %REPO% && %PYTHON% -m recorder_face_capture -c %CONFIG% watch --once"
pause
