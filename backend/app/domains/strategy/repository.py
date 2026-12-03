"""策略仓库：文件 + Git 版本。

为什么是文件而不是数据库：
- 策略是代码，代码需要 diff、需要 code review、需要回滚 —— 这些 Git 天生就会。
- 数据库存 Python 字符串再 exec 是最差方案（不可 diff、不可调试、不可回溯）。
"""
from __future__ import annotations

import hashlib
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


def root_for(owner: str | None) -> Path:
    """owner=None → 共享（内置/管理员）仓库；owner=uid → 该用户私有仓库。

    B 档多用户的落点就在这里：**每个人一个目录、一个 git 历史**。
    内置策略对普通用户只读，用户改出来的是自己的副本，谁也不会覆盖谁。
    """
    base = strategy_root()
    if not owner:
        return base
    # owner 本身就是 auth 的 user id（形如 u_xxxx），别再拼一次 "u_" ——
    # 以前这里写成 f"u_{owner}"，落出来的目录是 u_u_9cc…，又难读又容易跟
    # "u_" 前缀的判定逻辑打架（契约检查按 u_ 跳用户目录时差点漏掉）。
    name = owner if owner.startswith("u_") else f"u_{owner}"
    d = base / name
    d.mkdir(parents=True, exist_ok=True)
    legacy = base / f"u_{owner}"
    if legacy.exists() and legacy != d:
        # 老目录（u_u_xxxx）就地搬家，不丢用户已经上传的策略。
        # 注意 d 可能已经被上一次调用建成了空目录，所以搬**子项**而不是搬目录本身。
        for child in sorted(legacy.iterdir()):
            target = d / child.name
            if not target.exists():
                child.rename(target)
        if not any(legacy.iterdir()):
            legacy.rmdir()
    return d


def path_of(sid: str, owner: str | None = None) -> Path:
    if not SID_RE.match(sid):
        raise ValueError(f"非法策略 ID: {sid}")
    return root_for(owner) / sid


def _git_rel(d: Path) -> str | None:
    """策略目录相对仓库根。测试会把策略目录指到临时目录，那时没有 git，返回 None。"""
    try:
        return str(d.relative_to(PROJECT_DIR))
    except ValueError:
        return None


def resolve_path(sid: str) -> Path:
    """按"先私有、后共享"的顺序找策略目录（读路径都走这里）。"""
    if not SID_RE.match(sid):
        raise ValueError(f"非法策略 ID: {sid}")
    from app.domains.auth import service as auth

    uid = auth.current_user_id()
    if uid:
        own = root_for(uid) / sid
        if (own / "meta.json").exists():
            return own
    return strategy_root() / sid


def _git(*args: str) -> tuple[int, str]:
    proc = subprocess.run(
        ["git", "-C", str(PROJECT_DIR), *args],
        capture_output=True, text=True, timeout=30,
    )
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def read_meta(sid: str) -> dict:
    p = resolve_path(sid) / "meta.json"
    if not p.exists():
        raise FileNotFoundError(sid)
    return json.loads(p.read_text(encoding="utf-8"))


def write_meta(sid: str, meta: dict) -> None:
    meta["updated_at"] = datetime.now().isoformat(timespec="seconds")
    (resolve_path(sid) / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def read_code(sid: str) -> str:
    p = resolve_path(sid) / "strategy.py"
    if not p.exists():
        raise FileNotFoundError(sid)
    return p.read_text(encoding="utf-8")


def write_code(sid: str, code: str) -> None:
    (resolve_path(sid) / "strategy.py").write_text(code, encoding="utf-8")


def create(sid: str, meta: dict, code: str, owner: str | None = None) -> None:
    d = path_of(sid, owner)
    # 只拦"自己这一层已存在"：用户可以用同名策略覆盖内置策略（存的是自己那份副本，
    # 内置版本不动），这是有意的——改内置策略最自然的方式就是同名 fork。
    if d.exists():
        raise FileExistsError(sid)
    d.mkdir(parents=True)
    meta = {**meta, "updated_at": datetime.now().isoformat(timespec="seconds")}
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (d / "strategy.py").write_text(code, encoding="utf-8")


def _scan(root: Path, owned: bool) -> list[dict]:
    if not root.exists():
        return []
    out = []
    for d in sorted(root.iterdir()):
        if not d.is_dir() or not (d / "meta.json").exists():
            continue
        try:
            meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        meta["id"] = d.name
        meta["params_schema"] = meta.get("params_schema") or {"type": "object", "properties": {}}
        meta["owned"] = owned                     # 前端据此决定"可编辑 / 只读复制"
        out.append(meta)
    return out


def list_all() -> list[dict]:
    """共享策略 + 当前用户私有策略；同 id 时私有版本覆盖共享版本。"""
    from app.domains.auth import service as auth

    uid = auth.current_user_id()
    # 单机模式（还没建任何账号）或管理员：共享策略也是可写的，不要给用户看一排"只读"
    shared_editable = not auth.auth_required() or auth.is_admin()
    own = _scan(root_for(uid), True) if uid else []
    own_ids = {m["id"] for m in own}
    shared = [m for m in _scan(strategy_root(), shared_editable) if m["id"] not in own_ids]
    return own + shared


# ---------------------------------------------------------------- Git

def commit_strategy(sid: str, message: str) -> str | None:
    """保存即提交：只提交该策略目录，不碰工作区其它改动。"""
    if not settings.strategy_git_commit:
        return None
    rel = _git_rel(resolve_path(sid))
    if not rel:
        return None
    code, out = _git("add", "--", rel)
    if code != 0:
        return None
    code, out = _git("commit", "-m", message, "--", rel)
    if code != 0:
        return None
    short, _ = _git("rev-parse", "--short", "HEAD")
    return short or None


def head_version(sid: str) -> str:
    """策略版本号 = git 提交号 + 代码内容指纹。

    只取 git 提交号是不够的：改了 strategy.py 还没 commit 时版本号不变，
    回测缓存（run_id 含 version）会直接复用旧结果 —— 开发者会对着新代码看旧数字。
    所以把 strategy.py 的内容哈希并进去，改一个字符就是一个新版本。
    """
    path = resolve_path(sid)
    rel = _git_rel(path)
    digest = ""
    code_file = path / "strategy.py"
    if code_file.exists():
        digest = hashlib.sha1(code_file.read_bytes()).hexdigest()[:6]
    base = "untracked"
    if rel:
        code, out = _git("log", "-1", "--format=%h", "--", rel)
        if code == 0 and out:
            base = out.splitlines()[0]
    return f"{base}-{digest}" if digest else base


def version_seq(sid: str) -> int:
    """策略被改过多少次（git 提交数）。给"v1 / v2"这种给人看的版本号用。

    `head_version()` 的 `c40c634-67414b` 是给机器算缓存键的，人看不出这是第几版。
    """
    rel = _git_rel(resolve_path(sid))
    if not rel:
        return 0
    code, out = _git("rev-list", "--count", "HEAD", "--", rel)
    if code != 0 or not out:
        return 0
    try:
        return int(out.splitlines()[0])
    except ValueError:
        return 0


def history(sid: str, limit: int = 20) -> list[dict]:
    rel = _git_rel(resolve_path(sid))
    if not rel:
        return []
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
    rel = _git_rel(resolve_path(sid))
    if not rel:
        return None
    code, out = _git("show", f"{commit}:{rel}/{filename}")
    return out if code == 0 else None


def diff_against_head(sid: str) -> str:
    rel = _git_rel(resolve_path(sid))
    if not rel:
        return ""
    code, out = _git("diff", "HEAD", "--", f"{rel}/strategy.py")
    return out if code == 0 else ""
