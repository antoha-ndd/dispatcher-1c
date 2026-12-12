@echo off
cd /d "%~dp0"
if exist "%~dp0Dispatcher1C.exe" if exist "%~dp0runtime\pythonw.exe" (
  "%~dp0Dispatcher1C.exe" %*
  exit /b
)
if exist "%~dp0runtime\python.exe" (
  "%~dp0runtime\python.exe" -B "%~dp0launch.py" %*
) else (
  python -B "%~dp0launch.py" %*
)
if errorlevel 1 pause
