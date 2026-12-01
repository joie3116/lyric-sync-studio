@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found. Please run setup.bat first.
    pause
    exit /b 1
)

echo Starting LyricSync Studio at http://127.0.0.1:8765 ...
".venv\Scripts\python.exe" app.py --open %*
pause