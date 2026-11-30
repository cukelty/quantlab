# 部署与运维

目标：一台自己的机器上长期跑着，重启后自动起来，出问题能查日志。

## 三种运行方式

| 场景 | 命令 | 说明 |
|---|---|---|
| 开发 | `./scripts/dev.sh` | 前后端分别热重载（Vite 5173 + uvicorn 8000） |
| 临时演示 | `./scripts/start.sh` | 构建前端，单端口 8000 托管 |
| 长期常驻 | `./scripts/install-launchd.sh` | LaunchAgent，开机自启 + 崩溃重拉 |

## 访问控制

在 `backend/.env` 里设置：

```
AUTH_USER=quantlab
AUTH_PASSWORD=换成你自己的密码
```

设置后，除 `/api/system/health` 外全部要求 HTTP Basic（包括 `/docs` 和 `/report/...`）。
留空则不启用——**只在本机自用时才建议留空**。

## 日志

- 应用日志：`data/logs/quantlab.log`（5MB 滚动，保留 3 份）
- launchd 输出：`data/logs/launchd.out.log` / `launchd.err.log`
- 排查看实时：`tail -f data/logs/quantlab.log`

## 回测报告

`GET /report/{run_id}` 返回自包含 HTML（内联 SVG 净值图，不依赖 JS）。
浏览器 `Cmd/Ctrl + P` → 存为 PDF，即得到可归档的报告。

## 备份

真正需要备份的只有三样：

```
data/meta/quantlab.db      # 元数据、回测索引、纸面账户
data/runs/                 # 每次回测的 result.json
backend/strategies/        # 策略代码（本身就是 git 仓库）
```

行情 `data/bars/` 可以用 `python -m app.cli fetch` 重新拉，体积大，不必备份。

## 升级

```bash
git pull
cd backend && uv pip install -r requirements.txt
cd ../frontend && npm ci && npm run build
launchctl kickstart -k gui/$(id -u)/com.quantlab.app   # 重启
```

引擎版本（`app/domains/backtest/__init__.py`）一旦变化，历史回测不会命中缓存，
旧结果仍在，只是 run_id 不同——这是刻意的设计，避免"静默改口径"。
