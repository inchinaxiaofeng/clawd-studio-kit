#!/usr/bin/env bash
# Cleanly uninstall Clawd Studio Kit (keeps your tasks.db and daily reports safe).
set -euo pipefail

"$HOME/.local/bin/agy-stop" --all 2>/dev/null || true
rm -f "$HOME/.local/bin"/{todo,agy-board,agy-hud,agy-hud-web,agy-hud-gtk,agy-start,agy-stop,clawd-daily-recap}
rm -f "$HOME/Library/LaunchAgents/com.clawd.daily-recap.plist"
rm -f "$HOME/.config/systemd/user/clawd-daily-recap."{service,timer}

python3 - << 'PY'
import json
from pathlib import Path
p = Path.home() / ".gemini/config/hooks.json"
if p.exists():
    d = json.loads(p.read_text(encoding="utf-8"))
    if d.pop("session-board", None) is not None:
        p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
PY

echo "✔ 已卸载 Clawd Studio Kit（你的待办数据库 ~/.local/share/clawd-daily 与日报文件均已保留）。"
