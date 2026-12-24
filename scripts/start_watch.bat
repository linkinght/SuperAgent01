@echo off
chcp 936 >nul
REM Manual launcher: process the recorder SD card (G:) photos and videos.
REM Edit REPO / CONFIG / PYTHON if your checkout or virtualenv differs.
set REPO=/home/zy/src/recorder-face-capture
set CONFIG=%REPO%/recorder-face-capture.json
set PYTHON=/home/zy/.venvs/recorder/bin/python
if not exist G:\ (
  echo 未检测到 G: 盘。请先把记录仪切到存储模式并连接电脑，再双击此文件。
  pause
  exit /b 1
)
echo 正在处理 G: 卡里的照片和视频，请保持窗口打开，完成后会提示...
echo.
wsl.exe -u root -e sh -c "mkdir -p /mnt/g; mount | grep -q ' /mnt/g ' || mount -t drvfs G: /mnt/g"
wsl.exe -e bash -lc "cd %REPO% && PYTHONIOENCODING=gbk %PYTHON% -m recorder_face_capture -c %CONFIG% watch --once"
set RC=%ERRORLEVEL%
echo.
if not "%RC%"=="0" (
  echo 处理过程中出现错误（返回码 %RC%），请把上面的输出发给 DSH。
) else (
  echo ==========================================
  echo 全部处理完成！可以关闭本窗口了。
  echo ==========================================
)
powershell -NoProfile -Command "[console]::beep(1000,700); [console]::beep(1300,700)" >nul 2>&1
pause
