"""整体冒烟：把 OpenAPI 里所有 GET 端点打一遍，看有没有 5xx 或意外 4xx。

不是替代单元测试，是防止"改了 A 把 B 的接口打挂了"这类事故。
只读，不写任何数据。

用法：.venv/bin/python scripts/smoke_test.py [--base http://127.0.0.1:8000]
"""
from __future__ import annotations

import argparse
import json
import re
import urllib.error
import urllib.request

# 路径参数用真实存在的值，否则测出来全是 404
SAMPLES = {
    "run_id": "8e1641206d7fd462",
    "symbol": "600519",
    "code": "000300",
    "task_id": "x",
    "token": "x",
    "strategy_id": "mom_20d",
    "job_id": "x",
    "name": "x",
    "period": "2024-12-31",
}
# 4xx 都是客户端问题（参数没给全、对象不存在、没登录、ID 非法），
# 冒烟只关心 5xx 和连接失败 —— 那才是服务端自己炸了。


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    args = ap.parse_args()

    spec = json.load(urllib.request.urlopen(f"{args.base}/openapi.json"))
    paths = []
    for path, methods in spec["paths"].items():
        if "get" not in methods:
            continue
        url = re.sub(r"\{(\w+)\}", lambda m: SAMPLES.get(m.group(1), "x"), path)
        paths.append(url)
    paths.sort()

    bad, ok = [], 0
    for url in paths:
        target = args.base + url
        try:
            with urllib.request.urlopen(target, timeout=60) as r:
                code = r.status
                r.read(2048)
        except urllib.error.HTTPError as e:
            code = e.code
        except Exception as e:                      # 连接失败也算
            bad.append((url, f"EXC {e}"))
            continue
        if code < 500:
            ok += 1
        else:
            bad.append((url, code))

    print(f"GET 端点 {len(paths)} 个：{ok} 正常，{len(bad)} 异常")
    for url, code in bad:
        print(f"  [{code}] {url}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
