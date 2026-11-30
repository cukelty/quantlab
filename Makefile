.PHONY: setup dev api web build test fetch clean

setup:      ## 安装依赖
	./scripts/setup.sh

dev:        ## 开发模式（前后端热更新）
	./scripts/dev.sh

api:        ## 只启动后端
	cd backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

web:        ## 只启动前端
	cd frontend && npm run dev

build:      ## 构建前端并由后端托管
	cd frontend && npm run build

start:      ## 生产模式单端口启动
	cd backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

test:       ## 后端单元测试
	cd backend && .venv/bin/python -m pytest -q

fetch:      ## 命令行拉取数据
	cd backend && .venv/bin/python -m app.cli fetch --universe demo --size 30

clean:      ## 清理构建产物（不动数据）
	rm -rf frontend/dist frontend/node_modules/.vite
