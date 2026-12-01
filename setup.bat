@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo === LyricSync Studio 로컬 환경 설치 (Windows) ===

where python >nul 2>&1
if errorlevel 1 (
    echo [오류] Python 3.10 이상을 먼저 설치해주세요: https://www.python.org/downloads/
    pause
    exit /b 1
)

where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo [안내] FFmpeg가 PATH에 없습니다. 아래 명령으로 간편 설치할 수 있습니다:
    echo        winget install Gyan.FFmpeg
    echo.
)

if not exist ".venv" (
    echo [1/3] 가상환경(.venv) 생성 중...
    python -m venv .venv
)

call .venv\Scripts\activate.bat
python -m pip install --upgrade pip

echo [2/3] PyTorch / torchaudio 설치 중...
where nvidia-smi >nul 2>&1
if errorlevel 1 (
    echo   - CPU 환경 감지됨: 경량 CPU PyTorch 설치
    pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
) else (
    echo   - NVIDIA GPU 감지됨: CUDA 가속 PyTorch 설치
    pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu124
)

echo [3/3] Faster-Whisper / stable-ts / 웹 서버 패키지 설치 중...
pip install -r requirements.txt

echo.
echo 설치 완료! run.bat 파일을 더블클릭하여 실행하세요.
pause
