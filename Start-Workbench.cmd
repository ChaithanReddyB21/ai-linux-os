@echo off
setlocal
cd /d "%~dp0" || exit /b 1
python -B -m aios --state-dir ".state" --open %*
if errorlevel 1 (
  echo Workbench could not start.
  pause
  exit /b 1
)
