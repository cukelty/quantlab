"""策略加载与实例化。

独立成模块是为了让策略子进程只依赖这一小块，不必把整个 service 层拉进去
（子进程 imports 越少，spawn 越快、越不容易踩到循环依赖）。
"""
from __future__ import annotations

import importlib.util
import inspect
from pathlib import Path
from types import ModuleType


def load_module(path: Path, sid: str) -> ModuleType:
    mod_name = f"quantlab_strategy_{sid}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载策略 {sid}: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def instantiate(module: ModuleType, params: dict):
    """支持两种写法：Strategy() 和 Strategy(params)。"""
    cls = getattr(module, "Strategy", None)
    if cls is None:
        raise ValueError("策略文件缺少 Strategy 类")
    try:
        sig = inspect.signature(cls.__init__)
        if len(list(sig.parameters)) > 1:      # 除 self 外还接收参数
            return cls(params)
    except (ValueError, TypeError):
        pass
    return cls()
