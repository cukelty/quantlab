#!/usr/bin/env bash
# 一键安装依赖（后端 + 前端）
set -euo pipefail
cd "$(dirname "$0")/.."

echo "==> 检查 uv"
if ! command -v uv >/dev/null 2>&1; then
  echo "请先安装 uv：curl -LsSf https://astral.sh/uv/install.sh | sh"
  exit 1
fi

echo "==> 创建 Python 3.12 虚拟环境"
cd backend
uv venv --python 3.12 .venv
uv pip install -r requirements.txt
cd ..

echo "==> 安装前端依赖"
cd frontend
npm install
cd ..

echo "==> 初始化数据目录"
mkdir -p data/bars data/runs data/meta

echo ""
echo "安装完成。启动方式："
echo "  ./scripts/dev.sh          # 同时启动后端 + 前端（开发模式）"
echo "  ./scripts/start.sh        # 构建前端并以单端口演示"
