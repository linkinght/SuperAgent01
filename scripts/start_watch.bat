@echo off
REM Start the recorder SD-card watcher from WSL.
REM Edit REPO / CONFIG / PYTHON if your checkout or virtualenv differs.
set REPO=/home/zy/src/recorder-face-capture-80c56eb3caa7
set CONFIG=%REPO%/recorder-face-capture.json
set PYTHON=/home/zy/.venvs/recorder/bin/python
wsl.exe -e bash -lc "cd %REPO% && %PYTHON% -m recorder_face_capture -c %CONFIG% watch"
pause
