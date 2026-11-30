#!/usr/bin/env bash
# 生产模式：构建前端后由后端单端口托管
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -d frontend/dist ]; then
  echo "==> 构建前端"
  ( cd frontend && npm run build )
fi

echo "==> 启动 QuantLab：http://127.0.0.1:8000"
cd backend && exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
