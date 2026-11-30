#!/usr/bin/env bash
# 一键常驻：把 QuantLab 注册成 macOS LaunchAgent（开机自启、崩溃重拉）。
# 卸载：launchctl unload ~/Library/LaunchAgents/com.quantlab.app.plist && rm 该 plist
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.quantlab.app"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PORT="${PORT:-8000}"

if [ ! -x "$ROOT/backend/.venv/bin/uvicorn" ]; then
  echo "未找到虚拟环境，请先运行 ./scripts/setup.sh" >&2
  exit 1
fi

mkdir -p "$ROOT/data/logs" "$HOME/Library/LaunchAgents"

cat > "$PLIST" <<PLISTEOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$ROOT/backend/.venv/bin/uvicorn</string>
    <string>app.main:app</string>
    <string>--host</string><string>127.0.0.1</string>
    <string>--port</string><string>$PORT</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT/backend</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$ROOT/data/logs/launchd.out.log</string>
  <key>StandardErrorPath</key><string>$ROOT/data/logs/launchd.err.log</string>
  <key>EnvironmentVariables</key>
  <dict><key>PYTHONUNBUFFERED</key><string>1</string></dict>
</dict>
</plist>
PLISTEOF

launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
echo "已注册 $LABEL，访问 http://127.0.0.1:$PORT"
echo "日志：$ROOT/data/logs/"
