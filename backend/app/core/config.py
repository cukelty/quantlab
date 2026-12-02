"""全局配置。

约定：本项目所有路径都从 BACKEND_DIR 派生，避免硬编码绝对路径，
方便将来整体迁移（本机 -> 服务器）。
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_DIR / ".env", extra="ignore")

    # ---- 基础 ----
    app_name: str = "QuantLab"
    app_version: str = "0.1.0"
    debug: bool = False   # 默认关：DEBUG 会把 urllib3 每个请求都打出来，日志一天几十兆
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    # CSRF 同源判定额外的可信源（反代把 Host 改掉时才需要）。开发态 Vite 代理保留 Host，不需要这里配。
    csrf_trusted_origins: list[str] = []

    # ---- 路径 ----
    data_dir: Path = PROJECT_DIR / "data"
    strategy_dir: Path = BACKEND_DIR / "strategies"
    run_dir: Path = PROJECT_DIR / "data" / "runs"
    db_path: Path = PROJECT_DIR / "data" / "meta" / "quantlab.db"

    # ---- 数据源 ----
    # synthetic 用于离线演示与自检；real 时走 akshare/baostock
    default_provider: str = "auto"  # auto | synthetic | baostock | akshare
    default_universe: str = "demo"
    universe_sample_size: int = 30

    # ---- 回测默认参数（可在前端逐次覆盖）----
    initial_cash: float = 1_000_000.0
    commission_rate: float = 0.00025
    commission_min: float = 5.0
    stamp_duty_rate: float = 0.001
    transfer_fee_rate: float = 0.00001
    slippage_bps: float = 5.0
    max_volume_participation: float = 0.1
    lot_size: int = 100
    # 平方根冲击成本系数（bps），0 表示关闭
    impact_coef_bps: float = 50.0

    # ---- 定时任务 ----
    scheduler_enabled: bool = True
    daily_job_time: str = "17:30"          # 本地时间，收盘后跑
    daily_universe: str = "hs300"          # 日终增量更新哪个池

    # ---- 访问控制 ----
    # 为空表示不启用认证。一旦设置密码，除健康检查外全部要求 HTTP Basic。
    auth_user: str = "quantlab"
    auth_password: str = ""

    # ---- 任务执行 ----
    max_workers: int = 2
    # 拉数是网络 IO，回测是 CPU：分池子跑，否则白天的全市场补数会把回测全堵在队列里
    max_workers_market: int = 3
    max_workers_backtest: int = 2
    task_timeout_seconds: int = 1800
    strategy_mem_limit_mb: int = 2048
    # 策略是否在独立子进程执行（False 时退回线程内执行，仅用于排障）
    strategy_isolation: bool = True
    # 留出集起点：这段区间只用于最终验证，回测用到它会在结果里标记"已污染"
    holdout_start: str = "2026-01-01"

    # 向量引擎阈值已停用：auto 一律走逐日引擎（loop）。
    # 保留配置项只为兼容老 .env，不再参与引擎选择 —— 见 service._pick_engine。
    vector_engine_threshold: int = 300

    # ---- 策略版本 ----
    strategy_git_commit: bool = True

    @property
    def bars_dir(self) -> Path:
        return self.data_dir / "bars"

    def ensure_dirs(self) -> None:
        for p in [self.data_dir, self.bars_dir, self.run_dir, self.db_path.parent, self.strategy_dir]:
            p.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.ensure_dirs()
    return s


settings = get_settings()
