@echo off
setlocal
set "APP_HOME=%LOCALAPPDATA%\WatermarkRemover"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Update-And-Launch.ps1" -InstallSource "%~dp0"
if errorlevel 1 pause
