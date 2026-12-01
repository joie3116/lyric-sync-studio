@echo off
setlocal
cd /d "%~dp0"

echo === LyricSync Studio Setup - Windows ===

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.10-3.12 is required: https://www.python.org/downloads/
    pause
    exit /b 1
)

where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo [WARN] FFmpeg was not found in PATH.
    echo        Install it with: winget install Gyan.FFmpeg
    echo.
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creating virtual environment in .venv...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv
        pause
        exit /b 1
    )
)

".venv\Scripts\python.exe" -m pip install --upgrade pip

echo [2/3] Installing PyTorch and torchaudio...
where nvidia-smi >nul 2>&1
if errorlevel 1 (
    echo   - CPU environment detected: installing CPU PyTorch
    ".venv\Scripts\python.exe" -m pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
) else (
    echo   - NVIDIA GPU detected: installing CUDA PyTorch
    ".venv\Scripts\python.exe" -m pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu124 || ".venv\Scripts\python.exe" -m pip install torch torchaudio
)
if errorlevel 1 (
    echo [ERROR] PyTorch installation failed.
    pause
    exit /b 1
)

echo [3/3] Installing Faster-Whisper, stable-ts, and FastAPI...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Package installation failed.
    pause
    exit /b 1
)

echo.
echo Setup complete! Double-click run.bat to start LyricSync Studio.
pause