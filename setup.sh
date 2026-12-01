#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

echo "=== LyricSync Studio 로컬 환경 설치 (macOS / Linux) ==="

if ! command -v python3 >/dev/null 2>&1; then
  echo "[오류] python3 (3.10 이상)가 필요합니다."
  exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "[안내] ffmpeg가 설치되어 있지 않습니다."
  echo "  - macOS:  brew install ffmpeg"
  echo "  - Ubuntu: sudo apt update && sudo apt install -y ffmpeg"
fi

if [ ! -d ".venv" ]; then
  echo "[1/3] 가상환경(.venv) 생성 중..."
  python3 -m venv .venv
fi

source .venv/bin/activate
python -m pip install --upgrade pip

echo "[2/3] PyTorch / torchaudio 설치 중..."
if command -v nvidia-smi >/dev/null 2>&1; then
  echo "  → NVIDIA GPU 감지됨: CUDA 가속 PyTorch 설치"
  pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu124
elif [ "$(uname -s)" = "Darwin" ]; then
  echo "  → macOS 감지됨: 표준 PyTorch 설치"
  pip install torch torchaudio
else
  echo "  → CPU 전용 환경 감지됨: 경량 CPU PyTorch 설치"
  pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
fi

echo "[3/3] Faster-Whisper / stable-ts / 웹 서버 패키지 설치 중..."
pip install -r requirements.txt

echo ""
echo "설치 완료! 아래 명령으로 실행하세요:"
echo "  ./run.sh"
