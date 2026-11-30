"""策略仓库：文件 + Git 版本。

为什么是文件而不是数据库：
- 策略是代码，代码需要 diff、需要 code review、需要回滚 —— 这些 Git 天生就会。
- 数据库存 Python 字符串再 exec 是最差方案（不可 diff、不可调试、不可回溯）。
"""
from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

from app.core.config import PROJECT_DIR, settings

SID_RE = re.compile(r"^[a-z0-9_\-]{2,40}$")


def strategy_root() -> Path:
    settings.strategy_dir.mkdir(parents=True, exist_ok=True)
    return settings.strategy_dir


def path_of(sid: str) -> Path:
    if not SID_RE.match(sid):
        raise ValueError(f"非法策略 ID: {sid}")
    return strategy_root() / sid


def _git(*args: str) -> tuple[int, str]:
    proc = subprocess.run(
        ["git", "-C", str(PROJECT_DIR), *args],
        capture_output=True, text=True, timeout=30,
    )
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def read_meta(sid: str) -> dict:
    p = path_of(sid) / "meta.json"
    if not p.exists():
        raise FileNotFoundError(sid)
    return json.loads(p.read_text(encoding="utf-8"))


def write_meta(sid: str, meta: dict) -> None:
    meta["updated_at"] = datetime.now().isoformat(timespec="seconds")
    (path_of(sid) / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def read_code(sid: str) -> str:
    p = path_of(sid) / "strategy.py"
    if not p.exists():
        raise FileNotFoundError(sid)
    return p.read_text(encoding="utf-8")


def write_code(sid: str, code: str) -> None:
    (path_of(sid) / "strategy.py").write_text(code, encoding="utf-8")


def create(sid: str, meta: dict, code: str) -> None:
    d = path_of(sid)
    if d.exists():
        raise FileExistsError(sid)
    d.mkdir(parents=True)
    write_meta(sid, meta)
    write_code(sid, code)


def list_all() -> list[dict]:
    out = []
    for d in sorted(strategy_root().iterdir()):
        if not d.is_dir() or not (d / "meta.json").exists():
            continue
        try:
            meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        meta["id"] = d.name
        meta["params_schema"] = meta.get("params_schema") or {"type": "object", "properties": {}}
        out.append(meta)
    return out


# ---------------------------------------------------------------- Git

def commit_strategy(sid: str, message: str) -> str | None:
    """保存即提交：只提交该策略目录，不碰工作区其它改动。"""
    if not settings.strategy_git_commit:
        return None
    rel = f"backend/strategies/{sid}"
    code, out = _git("add", "--", rel)
    if code != 0:
        return None
    code, out = _git("commit", "-m", message, "--", rel)
    if code != 0:
        return None
    short, _ = _git("rev-parse", "--short", "HEAD")
    return short or None


def head_version(sid: str) -> str:
    code, out = _git("log", "-1", "--format=%h", "--", f"backend/strategies/{sid}")
    return out.splitlines()[0] if code == 0 and out else "untracked"


def history(sid: str, limit: int = 20) -> list[dict]:
    rel = f"backend/strategies/{sid}"
    code, out = _git("log", f"-{limit}", "--format=%h|%ad|%s", "--date=format:%Y-%m-%d %H:%M", "--", rel)
    if code != 0 or not out:
        return []
    items = []
    for line in out.splitlines():
        parts = line.split("|")
        if len(parts) >= 3:
            items.append({"commit": parts[0], "date": parts[1], "message": "|".join(parts[2:])})
    return items


def file_at_commit(sid: str, commit: str, filename: str = "strategy.py") -> str | None:
    if not re.match(r"^[0-9a-f]{4,40}$", commit):
        return None
    code, out = _git("show", f"{commit}:backend/strategies/{sid}/{filename}")
    return out if code == 0 else None


def diff_against_head(sid: str) -> str:
    code, out = _git("diff", "HEAD", "--", f"backend/strategies/{sid}/strategy.py")
    return out if code == 0 else ""
