#!/usr/bin/env bash
# 开发模式：后端 8000 + 前端 5173（热更新）
set -euo pipefail
cd "$(dirname "$0")/.."

( cd backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload ) &
API_PID=$!

( cd frontend && npm run dev --host 127.0.0.1 ) &
WEB_PID=$!

trap 'kill $API_PID $WEB_PID 2>/dev/null || true' INT TERM
echo "后端 http://127.0.0.1:8000/docs ｜ 前端 http://127.0.0.1:5173"
wait
