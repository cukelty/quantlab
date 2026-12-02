"""应用入口。

架构约定：main.py 只负责"装配"，不含业务逻辑。
每个 domain 自带 router，将来拆微服务时把 domain 目录整体搬走即可。
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

import asyncio
import base64
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.core.config import settings
from app.domains.backtest.router import report_router
from app.domains.backtest.router import router as backtest_router
from app.domains.experiment.router import router as experiment_router
from app.domains.factor.router import router as factor_router
from app.domains.live.router import router as live_router
from app.domains.market.router import router as market_router
from app.domains.market.universe_router import router as universe_router
from app.domains.paper.router import router as paper_router
from app.domains.strategy.router import router as strategy_router
from app.domains.strategy.service import seed_defaults
from app.domains.system.router import router as system_router
from app.infra import scheduler
from app.domains.auth import service as _auth
from app.domains.auth.router import router as auth_router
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
    # 过期会话行只增不清会一直堆着；启动时清一次，代价可忽略。
    try:
        purged = _auth.purge_expired()
        if purged:
            logger.info("清理过期会话 %s 条", purged)
    except Exception:  # noqa: BLE001 —— 清理失败不该拦住启动
        logger.warning("清理过期会话失败", exc_info=True)
    seed_defaults()

    # 数据源探测要 40–60 秒（baostock 登录超时），启动时就在后台跑掉，
    # 免得第一个打开首页的人替全站等这一次。
    import threading as _threading
    from app.domains.market import providers as _providers
    _threading.Thread(target=lambda: _providers.provider_status(wait=True),
                      name="provider-probe", daemon=True).start()

    task = None
    if settings.scheduler_enabled:
        task = asyncio.create_task(scheduler.loop())
    logger.info("%s 启动完成｜数据目录 %s", settings.app_name, settings.data_dir)
    yield
    if task:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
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

@app.middleware("http")
async def security_headers(request: Request, call_next):
    """几个零成本的响应头：防 MIME 嗅探、防被别的站点套 iframe、少漏 referer。

    没上 CSP——报告页有内联样式，硬加会把渲染搞坏，要单独排期。
    """
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    return resp


def _same_origin(request: Request) -> bool:
    """Origin/Referer 是否属于本站，供 cookie 会话的写请求做 CSRF 兜底。

    - 有 Origin/Referer：netloc 必须等于 Host，或命中独立配置的 csrf_trusted_origins；
      不复用 cors_origins——开发端口不该在生产里被当成可信源。
    - 没有 Origin/Referer：看浏览器的 Sec-Fetch-Site；cross-site / same-site 一律拒。
      连这个头都没有（curl、老客户端）才放行，否则脚本和测试全挂。
    """
    raw = request.headers.get("origin") or request.headers.get("referer")
    if raw:
        parsed = urlparse(raw)
        if parsed.netloc and parsed.netloc == request.headers.get("host", ""):
            return True
        origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
        return origin in {o.rstrip("/") for o in settings.csrf_trusted_origins}
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site:
        return fetch_site in ("same-origin", "none")
    return True


OPEN_PATHS = ("/api/system/health", "/favicon.ico")
# /report 由 handler 自己校验分享 token，中间件不再重复拦
OPEN_PREFIXES = ("/report/",)


@app.middleware("http")
async def access_control(request: Request, call_next):
    """访问控制：三种模式，按"麻烦程度"递增自动升级。

    1. `users` 表为空 → 开放（单机自用，localhost）。
    2. 表里没人但设了 AUTH_PASSWORD → 走 HTTP Basic，兼容老配置。
    3. 表里有人 → 会话 token（Bearer 或 HttpOnly cookie），并按用户隔离数据。

    中间件在这一层做三件事：解析身份 → 写进 ContextVar → 决定放不放行。
    业务代码不碰 request，直接 `auth.current_user_id()` 取当前用户。
    """
    path = request.url.path
    auth_svc = _auth
    token = None

    header = request.headers.get("authorization", "")
    bearer = header[7:].strip() if header.startswith("Bearer ") else ""
    cookie_token = request.cookies.get("ql_session") or ""
    token = bearer or cookie_token
    used_cookie = bool(cookie_token) and not bearer

    user = auth_svc.resolve_session(token)
    auth_svc.set_current_user(user)
    try:
        # cookie 会话要防 CSRF：浏览器跨站发起的写请求带 Origin/Referer，必须同源。
        # Bearer 不受影响（跨站脚本拿不到 Authorization）。
        if used_cookie and request.method in ("POST", "PUT", "PATCH", "DELETE") \
                and not _same_origin(request):
            return JSONResponse({"detail": "跨站请求被拒绝"}, status_code=403)
        if path in OPEN_PATHS or path.startswith(OPEN_PREFIXES) or path.startswith("/api/auth/"):
            # /report 由 handler 自己校验分享 token；/api/auth 是登录入口本身
            if path.startswith("/report/") and not user:
                pass
            return await call_next(request)

        # 只保护 /api：页面本身（/settings 这类 SPA 路由）和打包后的 js/css 必须能拿到，
        # 否则一开鉴权，刷新任何子路由都变成一坨 401 JSON，整站等于打不开。
        if not path.startswith("/api/"):
            return await call_next(request)

        if auth_svc.auth_required():
            if not user:
                return JSONResponse({"detail": "未登录或会话已过期"}, status_code=401)
            return await call_next(request)

        if settings.auth_password:            # 兼容：没人建账号时用 Basic
            if header.startswith("Basic "):
                try:
                    raw = base64.b64decode(header[6:]).decode("utf-8")
                    u, _, pwd = raw.partition(":")
                    if u == settings.auth_user and pwd == settings.auth_password:
                        return await call_next(request)
                except Exception:  # noqa: BLE001
                    pass
            return PlainTextResponse("需要认证", status_code=401,
                                     headers={"WWW-Authenticate": 'Basic realm="QuantLab"'})

        return await call_next(request)
    finally:
        auth_svc.set_current_user(None)


@app.exception_handler(PermissionError)
async def permission_error_handler(request: Request, exc: PermissionError):
    return JSONResponse({"detail": str(exc) or "没有权限"}, status_code=403)


for r in (system_router, market_router, universe_router, strategy_router, backtest_router,
          experiment_router, factor_router, paper_router, live_router, report_router,
          auth_router):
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
        if full_path:
            # 只允许命中 dist 内部的真实文件。之前直接拼 DIST / full_path，
            # 靠 ../ 就能把这台机器上的任意文件读出来（含 .env、数据库）。
            target = (DIST / full_path).resolve()
            root = DIST.resolve()
            if target.is_file() and target.is_relative_to(root):
                return FileResponse(target)
        return FileResponse(index)
