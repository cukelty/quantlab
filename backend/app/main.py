"""应用入口。

架构约定：main.py 只负责"装配"，不含业务逻辑。
每个 domain 自带 router，将来拆微服务时把 domain 目录整体搬走即可。
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

import base64

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.core.config import settings
from app.domains.backtest.router import report_router
from app.domains.backtest.router import router as backtest_router
from app.domains.experiment.router import router as experiment_router
from app.domains.factor.router import router as factor_router
from app.domains.market.router import router as market_router
from app.domains.market.universe_router import router as universe_router
from app.domains.paper.router import router as paper_router
from app.domains.strategy.router import router as strategy_router
from app.domains.strategy.service import seed_defaults
from app.domains.system.router import router as system_router
from app.infra.db import init_db
from app.infra.tasks import runner

from app.core.logging import setup as setup_logging

setup_logging(settings.data_dir / "logs", logging.INFO
              if not settings.debug else logging.DEBUG)
logger = logging.getLogger("quantlab")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.ensure_dirs()
    init_db()
    runner.recover_stale()
    seed_defaults()
    logger.info("QuantLab 启动完成｜数据目录 %s", settings.data_dir)
    yield
    logger.info("QuantLab 退出")


app = FastAPI(
    title="QuantLab API",
    version=settings.app_version,
    description="本地 A 股量化研究与回测平台：行情 → 策略 → 回测 → 实验。",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

OPEN_PATHS = ("/api/system/health", "/favicon.ico")


@app.middleware("http")
async def basic_auth(request: Request, call_next):
    """轻量访问控制：设了密码就全线保护（含 /docs、/report），只放行健康检查。

    这不是多用户权限系统 —— 单机自用场景下，目的只是别把研究接口暴露在
    局域网/公网上裸奔。
    """
    if not settings.auth_password or request.url.path in OPEN_PATHS:
        return await call_next(request)

    header = request.headers.get("authorization", "")
    if header.startswith("Basic "):
        try:
            raw = base64.b64decode(header[6:]).decode("utf-8")
            user, _, pwd = raw.partition(":")
            if user == settings.auth_user and pwd == settings.auth_password:
                return await call_next(request)
        except Exception:  # noqa: BLE001
            pass

    return PlainTextResponse("需要认证", status_code=401,
                             headers={"WWW-Authenticate": 'Basic realm="QuantLab"'})


for r in (system_router, market_router, universe_router, strategy_router, backtest_router,
          experiment_router, factor_router, paper_router, report_router):
    app.include_router(r)


@app.get("/api", include_in_schema=False)
def api_root():
    return {"name": settings.app_name, "docs": "/docs", "openapi": "/openapi.json"}


# ---- 前端静态资源（构建后由后端直接托管，单端口即可演示）----
DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith(("api", "docs", "openapi")):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        index = DIST / "index.html"
        target = DIST / full_path
        if full_path and target.is_file():
            return FileResponse(target)
        return FileResponse(index)
