@echo off
cd /d "%~dp0"
if exist "%~dp0runtime\python.exe" (
  "%~dp0runtime\python.exe" -B "%~dp0launch.py" %*
) else (
  python -B "%~dp0launch.py" %*
)
if errorlevel 1 pause
