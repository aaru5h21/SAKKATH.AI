@echo off
setlocal
cd /d "%~dp0"

if not exist backend\.venv\Scripts\python.exe (
  echo Run setup.bat first.
  exit /b 1
)

call backend\.venv\Scripts\activate.bat
python run_sakkath.py %*
