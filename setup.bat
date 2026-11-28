@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo Python not found. Install Python 3.11+ and try again.
  exit /b 1
)
where npm >nul 2>nul
if errorlevel 1 (
  echo Node.js/npm not found. Install Node.js 18+ and try again.
  exit /b 1
)

if not exist backend\.venv (
  echo Creating virtual environment...
  python -m venv backend\.venv
  if errorlevel 1 exit /b 1
)

echo Installing backend dependencies...
call backend\.venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r backend\requirements.txt
if errorlevel 1 exit /b 1

echo Installing frontend dependencies...
pushd frontend
call npm install
if errorlevel 1 (
  popd
  exit /b 1
)
popd

if not exist backend\.env (
  copy backend\.env.example backend\.env >nul
  echo Created backend\.env - add your API key there.
)

echo.
echo Setup done. Run start.bat, then open http://127.0.0.1:8765/
