#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  echo "가상환경이 없습니다. 먼저 ./setup.sh 를 실행해주세요."
  exit 1
fi

source .venv/bin/activate
exec python app.py --open "$@"
