"""结论墙存储。

结论是文档不是事务数据：单人写、十几条、要能整体备份和手改。所以存成一个
JSON 文件而不是 SQLite 表——写坏最坏丢一次编辑，不会影响任何回测结果。

位置跟 quantlab.db 同级（`data/meta/findings.json`）。文件丢了会用下面的内置
18 条重建，所以不需要额外备份。

写盘用「临时文件 + rename」：中途崩溃不会留下半个 JSON。
"""
from __future__ import annotations

import json
import threading
import uuid
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.config import PROJECT_DIR, settings

_LOCK = threading.Lock()
VERDICTS = ("yes", "no", "open")

DEFAULT_FINDINGS: list[dict[str, Any]] = [
    # ---------- 成立 ----------
    {
        "id": "s01", "verdict": "yes",
        "claim": "20 日动量存在状态依赖：涨势里有效，跌势里反向",
        "evidence": "沪深300 在 MA200 上方：ρ=+0.90、多空 +18.74%/年、t=+5.04；下方：ρ=−1.00、−29.99%/年、t=−9.30。换 120/250 日均线结论不变。",
        "doc": "docs/24", "repro": "scripts/state_split.py --ma 200",
    },
    {
        "id": "s02", "verdict": "yes",
        "claim": '3% 切换缓冲能把状态择时从"被交易成本吃掉"救回来',
        "evidence": "无缓冲年化 7.04%、年换手 8.19、费用 8.7 万；加 3% 缓冲后 28.57%、换手 1.43、费用 2.7 万。差 21.5pp，机制是少交易而不是信号变准。",
        "doc": "docs/26", "repro": "state_switch_mom，buffer=0 vs 0.03",
    },
    {
        "id": "s03", "verdict": "yes",
        "claim": "趋势择时降低回撤，但不增加收益",
        "evidence": "纯择时（上行持有全池等权、下行空仓）年化 4.99%、超额 0.79%，和买入持有指数 4.21% 差不多；但回撤从 −45.6% 压到 −12.5%。",
        "doc": "docs/26", "repro": None,
    },
    {
        "id": "s04", "verdict": "yes",
        "claim": '同池等权是比"市值加权指数"更干净的对照基准',
        "evidence": 'hs300 池内等权买入本身比全市场等权每年多赚 5.59%，这部分是池子效应不是选股能力。对指数的"超额 24.37%"里很大一块是等权 vs 市值加权。',
        "doc": "docs/16", "repro": None,
    },
    {
        "id": "s05", "verdict": "yes",
        "claim": "ROE 反向不是数据滞后造成的，是市场事实",
        "evidence": "用公告日版本重跑，roe_ttm 的 t 从 −8.08 变 −8.56（几乎一致）；而 PB 的 ρ 从 −0.90 变 +0.30（散掉），说明时点错配真正毁掉的是 PB。",
        "doc": "docs/22", "repro": None,
    },
    # ---------- 证伪 ----------
    {
        "id": "s06", "verdict": "no",
        "claim": "20 日动量在全样本横截面上有预测力",
        "evidence": 'ρ=0.00、多空不显著。原因是上行 +18.74% 与下行 −29.99% 互相抵消——"无效"是状态混合的假象。',
        "doc": "docs/19 / docs/24", "repro": None,
    },
    {
        "id": "s07", "verdict": "no",
        "claim": "低波动组合跑赢高波动",
        "evidence": "强分离但方向反了：波动最低组比最高组每年少赚 13.25%，t=−3.80。",
        "doc": "docs/19", "repro": None,
    },
    {
        "id": "s08", "verdict": "no",
        "claim": "高 ROE 组合跑赢",
        "evidence": '多空 t=−7.66、最高组超额 −7.14%（t=−8.08）。且上行/下行两种状态都是负的，不存在"某种行情下有效"。',
        "doc": "docs/22 / docs/24", "repro": None,
    },
    {
        "id": "s09", "verdict": "no",
        "claim": "高毛利、高成长、现金流质量有效",
        "evidence": "gross_margin ρ=−0.30；g_ttm ρ=−0.70、t=−5.08；ocf_to_profit ρ=+0.10。7 个财务因子 0 个正向。",
        "doc": "docs/22", "repro": None,
    },
    {
        "id": "s10", "verdict": "no",
        "claim": "买便宜股（低 PB）能跑赢",
        "evidence": "方向是对的（ρ=−0.90，便宜的好），但多空 t 只有 1.34，不显著；换成公告日口径后 ρ 直接散到 +0.30。",
        "doc": "docs/22", "repro": None,
    },
    {
        "id": "s11", "verdict": "no",
        "claim": "多因子打分（动量+波动+换手）有效",
        "evidence": "ρ=−0.80、t=−3.15，整体反向。加权合成没有把三个因子的方向问题修好。",
        "doc": "docs/19", "repro": None,
    },
    {
        "id": "s12", "verdict": "no",
        "claim": "RSI 超卖反转有效",
        "evidence": "ρ=−0.30，五分组不单调。",
        "doc": "docs/19", "repro": None,
    },
    {
        "id": "s13", "verdict": "no",
        "claim": "策略超额来自小市值暴露",
        "evidence": "β_smb=−0.06、多空 t=−0.32；top10 持仓市值中位 373 亿 vs 全样本 347 亿——反而更大。小市值解释不了。",
        "doc": "docs/18", "repro": None,
    },
    {
        "id": "s14", "verdict": "no",
        "claim": "mom_20d 的样本内表现能在样本外延续",
        "evidence": "walk-forward 样本外夏普为负，保留率 −0.43。",
        "doc": "docs/17", "repro": None,
    },
    {
        "id": "s15", "verdict": "no",
        "claim": "把这套逻辑放进更多参数里扫，能找到稳定最优",
        "evidence": "库里 28 组参数，相对 α 达到 |t|≥2 的 0 组；超额极差 24.9pp；显著性还取决于截止日期（2025-12 时 t=0.79，延到 2026-11 变 t=2.21）。",
        "doc": "docs/17", "repro": None,
    },
    # ---------- 待定 ----------
    {
        "id": "s16", "verdict": "open",
        "claim": "状态切换策略的 α（37%/年，t=3.53）是真实 alpha",
        "evidence": '四因子只解释了 39% 的波动，策略一半时间空仓、β 是时变的；它的两个组成部分单独看 t 只有 0.89 和 1.55。更像"模型不适用"，不是"发现 alpha"。',
        "doc": "docs/26", "repro": None,
    },
    {
        "id": "s17", "verdict": "open",
        "claim": "高波动状态里动量仍然有效",
        "evidence": "预注册的高波动格子只有 16 个月，样本不足，无法判定。放宽分位阈值属于改规则，需要重新预注册。",
        "doc": "docs/23", "repro": None,
    },
    {
        "id": "s18", "verdict": "open",
        "claim": "2025 年 +101% 来自策略能力而非单边行情",
        "evidence": "剔除 2025 后年化从 28.6% 降到 17.8%；样本外四折夏普 0.00 / −0.63 / 1.18 / 3.82，两折不赚钱。收益的时间分布不支持外推。",
        "doc": "docs/26", "repro": None,
    },
]


def _path() -> Path:
    # 跟着 db_path 走：测试里 monkeypatch db_path 就会自动隔离到 tmp
    return settings.db_path.parent / "findings.json"


def _normalize(item: dict) -> dict:
    verdict = item.get("verdict")
    if verdict not in VERDICTS:
        raise ValueError(f"verdict 只能是 {'/'.join(VERDICTS)}")
    claim = (item.get("claim") or "").strip()
    evidence = (item.get("evidence") or "").strip()
    doc = (item.get("doc") or "").strip()
    if not claim:
        raise ValueError("claim 不能为空")
    if not evidence:
        raise ValueError("evidence 不能为空——一条结论必须带可复核的数字")
    if not doc:
        raise ValueError("doc 不能为空——要能追到文档出处")
    repro = (item.get("repro") or "").strip()
    return {"verdict": verdict, "claim": claim, "evidence": evidence,
            "doc": doc, "repro": repro or None}


def _read() -> dict:
    p = _path()
    if not p.exists():
        data = {"version": 1, "updated_at": datetime.now().isoformat(timespec="seconds"),
                "items": deepcopy(DEFAULT_FINDINGS)}
        _write(data)
        return data
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        # 文件坏了不要静默重建——那会丢掉用户改过的结论。报错让用户自己看。
        raise ValueError(f"结论文件解析失败：{p}") from None


def _archive(item: dict) -> None:
    """删除前留一份。

    硬删除在页面上不可撤销，而一条结论是几十次回测换来的。留一份
    JSONL 成本接近零，误删时能手抄回来。
    """
    p = _path().with_name("findings_deleted.jsonl")
    line = json.dumps({"deleted_at": datetime.now().isoformat(timespec="seconds"),
                       "item": item}, ensure_ascii=False)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def _write(data: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def list_findings() -> dict:
    with _LOCK:
        data = _read()
    # 结论是全局共享的研究笔记，没有用户维度；显式声明，避免多人部署时误解
    return {"items": data["items"], "updated_at": data.get("updated_at"), "scope": "global"}


def create_finding(payload: dict) -> dict:
    fields = _normalize(payload)
    with _LOCK:
        data = _read()
        item = {"id": uuid.uuid4().hex[:10], **fields}
        data["items"].append(item)
        data["updated_at"] = datetime.now().isoformat(timespec="seconds")
        _write(data)
    return item


def update_finding(finding_id: str, payload: dict) -> dict:
    fields = _normalize(payload)
    with _LOCK:
        data = _read()
        for i, item in enumerate(data["items"]):
            if item["id"] == finding_id:
                data["items"][i] = {"id": finding_id, **fields}
                data["updated_at"] = datetime.now().isoformat(timespec="seconds")
                _write(data)
                return data["items"][i]
    raise KeyError("结论不存在")


def delete_finding(finding_id: str) -> None:
    with _LOCK:
        data = _read()
        target = next((x for x in data["items"] if x["id"] == finding_id), None)
        if target is None:
            raise KeyError("结论不存在")
        _archive(target)
        data["items"] = [x for x in data["items"] if x["id"] != finding_id]
        data["updated_at"] = datetime.now().isoformat(timespec="seconds")
        _write(data)


VERDICT_ORDER = ("no", "yes", "open")
VERDICT_TITLE = {"no": "证伪", "yes": "成立", "open": "待定"}
VERDICT_SIGN = {"no": "✕", "yes": "✓", "open": "?"}


def export_markdown() -> dict:
    """把结论墙渲染成 docs/findings.md。

    为什么要有这个：findings.json 在 data/ 下、被 gitignore 忽略，改过的结论
    进不了版本历史。导出成 Markdown 后再 commit，结论就有了留痕。
    """
    data = _read()
    items = data["items"]
    lines = [
        "# 研究结论墙",
        "",
        "> 本文件由 `/findings` 页面导出，**不要手改**——改结论去页面，页面写 `data/meta/findings.json`。",
        f"> 最后导出：{datetime.now().isoformat(timespec='seconds')} ｜ 共 {len(items)} 条",
        "",
    ]
    for v in VERDICT_ORDER:
        rows = [x for x in items if x["verdict"] == v]
        if not rows:
            continue
        lines.append(f"## {VERDICT_SIGN[v]} {VERDICT_TITLE[v]}（{len(rows)}）")
        lines.append("")
        for f in rows:
            lines.append(f"### {VERDICT_SIGN[v]} {f['claim']}")
            lines.append("")
            lines.append(f["evidence"])
            lines.append("")
            tail = f"出处：`{f['doc']}`"
            if f.get("repro"):
                tail += f" ｜ 重跑：`{f['repro']}`"
            lines.append(tail)
            lines.append("")

    out = PROJECT_DIR / "docs" / "findings.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return {"path": "docs/findings.md", "count": len(items)}
