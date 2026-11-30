#!/usr/bin/env bash
# 一条命令把前端打成后端静态托管的产物，避免"改了页面忘了 build"。
# 开发时用 `npm run dev`（热更新），演示/交付前跑这个。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT/frontend"
npx tsc --noEmit
npx vite build
echo "构建完成：$ROOT/frontend/dist"
echo "启动服务：cd backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000"
