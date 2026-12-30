#!/usr/bin/env bash
# Clawd Studio Kit — One-click installer for macOS & Linux
set -euo pipefail

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPTS_DST="$HOME/.gemini/config/scripts"
BIN_DST="$HOME/.local/bin"
CFG_DIR="$HOME/.config/clawd-studio"
DAILY_DIR="${CLAWD_DAILY_DIR:-$HOME/clawd-daily}"
OS_NAME="$(uname -s)"

echo "🐾 Installing Clawd Studio Kit ($OS_NAME)..."

mkdir -p "$SCRIPTS_DST" "$BIN_DST" "$CFG_DIR" "$DAILY_DIR"

# 1. Save config
python3 - "$CFG_DIR/config.json" "$DAILY_DIR" << 'PY'
import json, sys
from pathlib import Path
cfg_path = Path(sys.argv[1])
daily_dir = sys.argv[2]
data = {}
if cfg_path.exists():
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        data = {}
data.setdefault("daily_dir", daily_dir)
cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
PY

# 2. Copy core scripts
mkdir -p "$SCRIPTS_DST/reports"
cp "$KIT_DIR"/scripts/reports/{index.html,style.css,app.js} "$SCRIPTS_DST/reports/"
cp "$KIT_DIR/scripts/clawd_reports.py" "$SCRIPTS_DST/"
for f in clawd_sessions.py clawd_daily_db.py session-tracker.py todo agy-board clawd-daily-recap agy-hud-web; do
  cp "$KIT_DIR/scripts/$f" "$SCRIPTS_DST/$f"
  chmod +x "$SCRIPTS_DST/$f"
done

ln -sf "$SCRIPTS_DST/todo" "$BIN_DST/todo"
ln -sf "$SCRIPTS_DST/agy-board" "$BIN_DST/agy-board"
ln -sf "$SCRIPTS_DST/clawd-daily-recap" "$BIN_DST/clawd-daily-recap"
ln -sf "$SCRIPTS_DST/agy-hud-web" "$BIN_DST/agy-hud"

# 3. Create cross-platform agy-start and agy-stop
cat > "$BIN_DST/agy-start" << 'EOF'
#!/usr/bin/env bash
set -euo pipefail
OS_NAME="$(uname -s)"

if [[ "$OS_NAME" == "Darwin" ]]; then
  if [[ -d "/Applications/Clawd on Desk.app" ]]; then
    open -a "Clawd on Desk" 2>/dev/null || true
    echo "✔ 已启动 Clawd on Desk"
  fi
  if pgrep -f "agy-hud-web" >/dev/null 2>&1; then
    echo "✔ Clawd Studio HUD 已在运行 (http://127.0.0.1:23338)"
    open "http://127.0.0.1:23338" 2>/dev/null || true
  else
    nohup python3 "$HOME/.gemini/config/scripts/agy-hud-web" >/tmp/clawd-studio-hud.log 2>&1 </dev/null &
    echo "🚀 已启动 Clawd Studio HUD (http://127.0.0.1:23338)"
  fi
  if [[ "${1:-}" == "--all" ]] && [[ -f "$HOME/Library/LaunchAgents/com.clawd.daily-recap.plist" ]]; then
    launchctl load -w "$HOME/Library/LaunchAgents/com.clawd.daily-recap.plist" 2>/dev/null || true
    echo "✔ 已启用每天 20:00 定时日报 (launchd)"
  fi
else
  if pgrep -f "agy-hud-web" >/dev/null 2>&1; then
    echo "✔ Clawd Studio HUD 已在运行 (http://127.0.0.1:23338)"
  else
    nohup python3 "$HOME/.gemini/config/scripts/agy-hud-web" >/tmp/clawd-studio-hud.log 2>&1 </dev/null &
    echo "🚀 已启动 Clawd Studio HUD (http://127.0.0.1:23338)"
  fi
  if [[ "${1:-}" == "--all" ]]; then
    systemctl --user enable --now clawd-daily-recap.timer 2>/dev/null || true
    echo "✔ 已启用每天 20:00 定时日报 (systemd)"
  fi
fi
EOF
chmod +x "$BIN_DST/agy-start"

cat > "$BIN_DST/agy-stop" << 'EOF'
#!/usr/bin/env bash
set -euo pipefail
OS_NAME="$(uname -s)"

pkill -TERM -f "agy-hud-web" 2>/dev/null && echo "✔ 已关闭 Clawd Studio HUD" || echo "○ Clawd Studio HUD 未在运行"

if [[ "$OS_NAME" == "Darwin" ]]; then
  osascript -e 'tell application "Clawd on Desk" to quit' 2>/dev/null || true
  if [[ "${1:-}" == "--all" ]] && [[ -f "$HOME/Library/LaunchAgents/com.clawd.daily-recap.plist" ]]; then
    launchctl unload -w "$HOME/Library/LaunchAgents/com.clawd.daily-recap.plist" 2>/dev/null || true
    echo "✔ 已停用每天 20:00 定时日报 (launchd)"
  fi
else
  if [[ "${1:-}" == "--all" ]]; then
    systemctl --user disable --now clawd-daily-recap.timer 2>/dev/null || true
    echo "✔ 已停用每天 20:00 定时日报 (systemd)"
  fi
fi
EOF
chmod +x "$BIN_DST/agy-stop"

# 4. Merge Antigravity global hooks (~/.gemini/config/hooks.json)
python3 - "$HOME/.gemini/config/hooks.json" "$SCRIPTS_DST/session-tracker.py" << 'PY'
import json, sys
from pathlib import Path
hooks_path = Path(sys.argv[1])
tracker = sys.argv[2]
hooks_path.parent.mkdir(parents=True, exist_ok=True)
data = {}
if hooks_path.exists():
    try:
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
    except Exception:
        data = {}
cmd = f"python3 {tracker}"
data["session-board"] = {
    "SessionStart": [{"type": "command", "command": cmd, "timeout": 5}],
    "PreInvocation": [{"type": "command", "command": cmd, "timeout": 5}],
    "PreToolUse": [{"matcher": "^ask_question$", "hooks": [{"type": "command", "command": cmd, "timeout": 5}]}],
    "PostToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": cmd, "timeout": 5}]}],
    "Stop": [{"type": "command", "command": cmd, "timeout": 5}],
}
hooks_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
print("✔ 已配置 Antigravity 全局 Hook:", hooks_path)
PY

# 5. Merge Codex hooks (~/.codex/hooks.json) if ~/.codex exists
if [[ -d "$HOME/.codex" ]]; then
  python3 - "$HOME/.codex/hooks.json" "$SCRIPTS_DST/session-tracker.py" << 'PY'
import json, sys
from pathlib import Path
path = Path(sys.argv[1])
tracker = f"python3 {sys.argv[2]} --source codex"
data = {}
if path.exists():
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        data = {}
hooks = data.setdefault("hooks", {})
for ev in ("SessionStart", "UserPromptSubmit", "PostToolUse", "Stop", "Interrupt", "SessionEnd"):
    groups = hooks.setdefault(ev, [])
    exists = any(any(h.get("command") == tracker for h in g.get("hooks", [])) for g in groups if isinstance(g, dict))
    if not exists:
        groups.append({"hooks": [{"type": "command", "command": tracker, "timeout": 5}]})
path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
print("✔ 已配置 Codex 全局 Hook:", path)
PY
fi

# 6. Install daily 20:00 scheduled recap (launchd on macOS / systemd on Linux)
if [[ "$OS_NAME" == "Darwin" ]]; then
  LA_DIR="$HOME/Library/LaunchAgents"
  mkdir -p "$LA_DIR"
  PLIST="$LA_DIR/com.clawd.daily-recap.plist"
  cat > "$PLIST" << EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.clawd.daily-recap</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/env</string>
    <string>python3</string>
    <string>$SCRIPTS_DST/clawd-daily-recap</string>
    <string>--skip-if-exists</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$BIN_DST</string>
  </dict>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>20</integer>
    <key>Minute</key>
    <integer>0</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>/tmp/clawd-daily-recap.log</string>
  <key>StandardErrorPath</key>
  <string>/tmp/clawd-daily-recap.err</string>
</dict>
</plist>
EOF
  launchctl unload "$PLIST" 2>/dev/null || true
  launchctl load -w "$PLIST" 2>/dev/null || true
  echo "✔ 已配置 macOS 每天 20:00 定时总结 (launchd)"
else
  SD_DIR="$HOME/.config/systemd/user"
  mkdir -p "$SD_DIR"
  cat > "$SD_DIR/clawd-daily-recap.service" << EOF
[Unit]
Description=Clawd Daily AI Work Summary via Codex (skip if today HTML exists)

[Service]
Type=oneshot
TimeoutStartSec=1800
Environment=PATH=/usr/local/node/bin:$BIN_DST:/usr/local/bin:/usr/bin:/bin
ExecStart=$BIN_DST/clawd-daily-recap --skip-if-exists
EOF
  cat > "$SD_DIR/clawd-daily-recap.timer" << EOF
[Unit]
Description=Run Clawd Daily Codex Recap every evening at 20:00

[Timer]
OnCalendar=*-*-* 20:00:00
Persistent=true

[Install]
WantedBy=timers.target
EOF
  systemctl --user daemon-reload 2>/dev/null || true
  systemctl --user enable --now clawd-daily-recap.timer 2>/dev/null || true
  echo "✔ 已配置 Linux 每天 20:00 定时总结 (systemd --user)"
fi

echo ""
echo "🎉 安装完成！"
echo "   日报目录: $DAILY_DIR (可在 ~/.config/clawd-studio/config.json 修改)"
echo "   启动面板: agy-start"
echo "   关闭面板: agy-stop   (彻底停用: agy-stop --all)"
echo "   终端看板: agy-board -w"
echo "   待办命令: todo add \"写完周报 18:00 P0\" && todo ls"
if [[ ":$PATH:" != *":$BIN_DST:"* ]]; then
  echo ""
  echo "⚠️  请将 ~/.local/bin 加入 PATH（加到 ~/.zshrc 或 ~/.bashrc 后重开终端）："
  echo '   export PATH="$HOME/.local/bin:$PATH"'
fi
if [[ "$OS_NAME" == "Darwin" ]] && [[ ! -d "/Applications/Clawd on Desk.app" ]]; then
  echo ""
  echo "🐾 可选安装桌面宠物 Clawd on Desk (macOS):"
  echo "   https://github.com/rullerzhou-afk/clawd-on-desk/releases/latest"
  echo "   下载 Clawd-on-Desk-*-arm64.dmg (M 芯片) 或 x64.dmg (Intel) 拖进「应用程序」即可！"
fi
