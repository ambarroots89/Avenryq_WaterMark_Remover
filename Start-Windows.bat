@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto run
py -3 -c "import sys" >nul 2>&1
if not errorlevel 1 (
    py -3 -m venv .venv
) else (
    python -c "import sys" >nul 2>&1
    if errorlevel 1 goto missing
    python -m venv .venv
)
if errorlevel 1 goto failed
:run
".venv\Scripts\python.exe" -c "import imageio_ffmpeg, PIL, av, cv2; imageio_ffmpeg.get_ffmpeg_exe()" >nul 2>&1
if errorlevel 1 (
    echo One-time setup: downloading the free local video engine...
    ".venv\Scripts\python.exe" -m pip install "imageio-ffmpeg==0.6.0" "pillow==13.0.0" "av==19.1.0" "opencv-python-headless==5.1.0.95"
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" cleaner.py
if errorlevel 1 goto failed
exit /b
:missing
echo Install Python 3 from https://www.python.org/downloads/windows/
echo Include tkinter and the Python launcher during installation, then run this file again.
pause
exit /b 1
:failed
echo Setup or launch failed. Read the error above. Internet is needed only for first setup.
pause
exit /b 1
