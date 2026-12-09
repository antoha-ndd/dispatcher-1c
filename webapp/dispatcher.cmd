@echo off
if exist "%~dp0runtime\python.exe" (
  "%~dp0runtime\python.exe" -B "%~dp0cli.py" %*
) else (
  python -B "%~dp0cli.py" %*
)
exit /b %errorlevel%
