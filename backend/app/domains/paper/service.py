"""纸面交易（paper trading）：把策略接到"每天真跑一遍"的流程上，但不投真钱。

和回测的区别就一句话：**回测是一次性算完历史，纸面交易是每天只走一步。**
它检验的不是收益，而是"这套信号在真实时间流里能不能落地"——
信号多久出一次、下单要几手、涨跌停买不进怎么办、隔夜跳空吃掉多少。

成交假设（刻意保守）：
- 信号在收盘后生成，次一交易日按**当日开盘价**成交（与回测一致）
- 若最新可得行情已是若干天前（长期未跑），拒绝用旧价成交，只生成待成交订单
- 费用口径复用 rules.py，保证与回测同源
"""
from __future__ import annotations

import json
import uuid
from datetime import date, datetime

import pandas as pd

from app.domains.auth import service as auth
from app.domains.backtest.context import Context
from app.domains.backtest.rules import CostConfig, buy_cost, sell_cost
from app.domains.market import storage
from app.domains.strategy import loader
from app.domains.strategy import service as strategy_service
from app.infra.db import get_db


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _owner_filter() -> str | None:
    uid = auth.current_user_id()
    if not uid or auth.is_admin():
        return None
    return uid


def list_accounts() -> list[dict]:
    owner = _owner_filter()
    sql = "SELECT * FROM paper_accounts"
    args: list = []
    if owner:
        # 不给 owner_id IS NULL 留口子：老账户要么归到具体人，要么只有管理员能看
        sql += " WHERE owner_id=?"
        args.append(owner)
    sql += " ORDER BY created_at DESC"
    with get_db() as db:
        rows = db.execute(sql, args).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["params"] = json.loads(d.get("params") or "{}")
        out.append(d)
    return out


def create_account(strategy_id: str, params: dict, universe: str, cash: float) -> dict:
    """建账户前先把参数补齐并校验。

    UAT-A 实测：只传策略 id 就被 `KeyError: window` 打成 500 —— 缺参本该用 schema
    默认值补，补不上再给 400 人话。`universe="=evil"` 也被照单全收（面板里根本
    没有这个池，第一次 rebalance 才炸）。
    """
    try:
        meta = strategy_service.get_strategy(strategy_id)
    except FileNotFoundError:
        raise ValueError(f"策略不存在: {strategy_id}") from None
    schema = meta.get("params_schema") or {}
    params = {**strategy_service.defaults_from_schema(schema), **(params or {})}
    checked = strategy_service.validate_params(schema, params)
    if not checked.get("valid", True):
        raise ValueError("参数不合法：" + "；".join(checked.get("errors") or [])[:200])
    from app.domains.market import service as market_service

    try:
        market_service.resolve_universe(universe)
    except ValueError as exc:  # 拼错的池名这里就要拒绝，别等第一次调仓才炸
        raise ValueError(str(exc)) from None
    aid = uuid.uuid4().hex[:12]
    with get_db() as db:
        db.execute(
            """INSERT INTO paper_accounts(id,strategy_id,params,universe,cash,created_at,updated_at,owner_id)
               VALUES(?,?,?,?,?,?,?,?)""",
            (aid, strategy_id, json.dumps(params, ensure_ascii=False), universe, cash, _now(), _now(),
             auth.current_user_id() or "local"),
        )
    return get_account(aid)


def require_visible(aid: str) -> dict:
    """按 id 取账户，并校验当前会话能不能看它。

    单机/管理员直接放行；普通成员只能碰自己名下的账户。
    不存在和无权访问都报同一个"账户不存在"，避免拿 id 探测别人有哪些账户。
    """
    acc = get_account(aid)
    owner = _owner_filter()
    if owner and acc.get("owner_id") != owner:
        raise ValueError("账户不存在")
    return acc


def get_account(aid: str) -> dict:
    with get_db() as db:
        acc = db.execute("SELECT * FROM paper_accounts WHERE id=?", (aid,)).fetchone()
        if not acc:
            raise ValueError("账户不存在")
        holds = db.execute("SELECT * FROM paper_holdings WHERE account_id=?", (aid,)).fetchall()
        orders = db.execute(
            "SELECT * FROM paper_orders WHERE account_id=? ORDER BY created_at DESC LIMIT 200", (aid,)
        ).fetchall()

    d = dict(acc)
    d["params"] = json.loads(d.get("params") or "{}")
    holdings = [dict(h) for h in holds]

    # 用最新收盘价估市值
    total_mv = 0.0
    for h in holdings:
        bars = storage.read_symbol("cn", "1d", h["symbol"])
        px = float(bars["close"].dropna().iloc[-1]) if bars is not None and len(bars) else 0.0
        h["price"] = round(px, 2)
        h["value"] = round(px * h["shares"], 2)
        total_mv += h["value"]
    d["holdings"] = sorted(holdings, key=lambda x: -x["value"])
    d["market_value"] = round(total_mv, 2)
    d["equity"] = round(float(d["cash"]) + total_mv, 2)
    d["orders"] = [dict(o) for o in orders]
    return d


def plan_target(aid: str) -> tuple[list[dict], dict]:
    """算目标持仓 diff，**不落库**。

    单独抽出来是因为要给实盘复用：实盘和纸面跑的是同一份策略、同一套股数算法，
    唯一的区别在"下单给谁"——纸面按开盘价模拟成交，实盘生成人工/券商订单。
    两份实现各写一遍必然漂移，所以这里只留一份。

    返回 (orders, meta)：
    - orders: [{symbol, side, shares, price, amount, cur_shares, target_shares}]
    - meta: equity / cash / signal_date / stale_days / lot_size / warnings
    """
    acc = get_account(aid)
    sid = acc["strategy_id"]
    params = acc["params"] or {}
    universe = acc["universe"]

    from app.domains.backtest.service import _load_data, _load_index_series
    from app.domains.market.service import resolve_universe

    symbols = [s.symbol for s in resolve_universe(universe)]
    panel, keep, _bias = _load_data(symbols, "2015-01-01", date.today().isoformat(), universe)

    # 声明了 `index` 的策略（如 state_switch_mom）靠 ctx.index_close() 判状态。
    # 回测路径一直有注入（backtest/service.py:_generate），纸面这里漏了——
    # 结果是指数择时类策略在纸面/实盘一律 400："None has no attribute ..."，
    # 而它们恰恰是唯一能在 hs300/zz500 上跨池稳健的一类（docs/40 §6）。
    index_series = _load_index_series(sid, panel)
    module = loader.load_module(strategy_service.repo_path(sid), sid)
    strat = loader.instantiate(module, params)
    ctx = Context(params=params, data=panel, calendar=panel["open"].index,
                  index_data=index_series)
    weights = strat.generate(ctx)
    target = weights.reindex(columns=keep).fillna(0.0).iloc[-1]
    if target.max() > 1.5:                       # 布尔矩阵 -> 等权
        target = (target > 0).astype(float) / max(float((target > 0).sum()), 1.0)
    target = target.clip(lower=0.0)
    if target.sum() > 1.0:
        target = target / target.sum()

    last_date = panel["open"].index[-1]
    stale_days = (date.today() - last_date.date()).days
    prices = panel["open"].iloc[-1]
    cfg = CostConfig.from_settings()

    equity = acc["equity"]
    holdings = {h["symbol"]: int(h["shares"]) for h in acc["holdings"]}

    orders = []
    warnings = []
    for sym, w in target.items():
        raw = prices.get(sym)
        if raw is None or pd.isna(raw):
            continue                                  # 当日完全无价（停牌/未上市）
        px = float(raw)
        if px <= 0:
            continue
        cur = holdings.get(sym, 0)
        tgt_shares = int((equity * float(w)) // px // cfg.lot_size * cfg.lot_size)
        delta = tgt_shares - cur
        if delta == 0:
            continue
        # 只给"想买但一手都买不起"的情况告警：这是小资金账户最常踩的坑
        if cur == 0 and tgt_shares == 0 and w > 0:
            one_lot = px * cfg.lot_size
            warnings.append(f"{sym} 目标权重 {w:.1%}，但一手要 {one_lot:,.0f} 元，超出可用资金")
        orders.append({
            "symbol": sym, "side": "buy" if delta > 0 else "sell",
            "shares": abs(int(delta)), "price": round(px, 3),
            "amount": round(abs(int(delta)) * px, 2),
            "cur_shares": cur, "target_shares": tgt_shares,
        })

    # 先卖后买（和回测一致，避免现金不足导致买不进）
    orders.sort(key=lambda o: o["target_shares"] - o["cur_shares"])
    meta = {
        "equity": round(float(equity), 2), "cash": round(float(acc["cash"]), 2),
        "signal_date": last_date.strftime("%Y-%m-%d"), "stale_days": stale_days,
        "lot_size": cfg.lot_size, "warnings": warnings,
        "target_weight": {k: round(float(v), 4) for k, v in target.items() if v > 0},
    }
    return orders, meta


def rebalance(aid: str) -> dict:
    """走一步：算出目标权重 → 与现有持仓对比 → 按最新开盘价模拟成交 → 落账。"""
    orders, meta = plan_target(aid)
    stale_days = meta["stale_days"]
    cfg = CostConfig.from_settings()
    cash = meta["cash"]
    plan = [(o["symbol"], o["price"], o["cur_shares"], o["target_shares"]) for o in orders]
    last_date = pd.Timestamp(meta["signal_date"])

    with get_db() as db:
        for sym, px, cur, tgt in plan:
            delta = tgt - cur
            side = "buy" if delta > 0 else "sell"
            shares = min(abs(delta), cur) if side == "sell" else abs(delta)
            gross = shares * px
            fee = sell_cost(gross, cfg) if side == "sell" else buy_cost(gross, cfg)
            if side == "buy" and gross + fee > cash:
                continue
            status = "filled" if stale_days <= 5 else "pending"
            cash += (gross - fee) if side == "sell" else -(gross + fee)
            if status == "filled":
                new_sh = cur - shares if side == "sell" else cur + shares
                if new_sh <= 0:
                    db.execute("DELETE FROM paper_holdings WHERE account_id=? AND symbol=?", (aid, sym))
                else:
                    db.execute(
                        """INSERT INTO paper_holdings(account_id,symbol,shares,cost,updated_at)
                           VALUES(?,?,?,?,?)
                           ON CONFLICT(account_id,symbol) DO UPDATE SET shares=excluded.shares,
                             cost=excluded.cost, updated_at=excluded.updated_at""",
                        (aid, sym, new_sh, px, _now()),
                    )
            db.execute(
                """INSERT INTO paper_orders(id,account_id,trade_date,symbol,side,shares,price,amount,fee,status,note,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (uuid.uuid4().hex[:12], aid, last_date.strftime("%Y-%m-%d"), sym, side,
                 int(shares), round(px, 3), round(gross, 2), round(fee, 2), status,
                 f"信号日 {last_date.date()}，数据滞后 {stale_days} 天", _now()),
            )
        db.execute("UPDATE paper_accounts SET cash=?, updated_at=? WHERE id=?",
                   (round(cash, 2), _now(), aid))
        db.execute("UPDATE paper_orders SET status='expired' WHERE account_id=? AND status='pending' AND trade_date<?",
                   (aid, last_date.strftime("%Y-%m-%d")))

    out = get_account(aid)
    out["signal_date"] = last_date.strftime("%Y-%m-%d")
    out["stale_days"] = stale_days
    out["note"] = ("行情已滞后 %d 天，仅生成待成交订单，不按旧价成交" % stale_days) if stale_days > 5 else ""
    return out


def delete_account(aid: str) -> dict:
    with get_db() as db:
        db.execute("DELETE FROM paper_holdings WHERE account_id=?", (aid,))
        db.execute("DELETE FROM paper_orders WHERE account_id=?", (aid,))
        db.execute("DELETE FROM paper_accounts WHERE id=?", (aid,))
    return {"deleted": aid}
