"""Test a native build against a loopback HUD with a private database and HOME."""
from pathlib import Path
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import sqlite3

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    os.environ["HOME"] = str(root)
    os.environ["CLAWD_DAILY_DIR"] = str(root / "daily")
    with sqlite3.connect(root / "test.db") as fixture:
        fixture.execute("CREATE TABLE conversation_summaries (conversation_id TEXT PRIMARY KEY, parent_conversation_id TEXT)")
        fixture.executemany("INSERT INTO conversation_summaries VALUES (?,?)", [
            (str(uuid.UUID(int=i)), str(uuid.UUID(int=i+1))) for i in (2,3)])
    scripts = root / ".gemini/config/scripts"
    scripts.mkdir(parents=True)
    shutil.copy("../scripts/clawd_daily_db.py", scripts)
    hud = runpy.run_path("../scripts/agy-hud-web")
    # No test may raise a real desktop window via the legacy endpoint.
    def forbid_project_focus(workspace):
        assert not workspace, "direct jumps must not use title matching"
    hud["Handler"].do_POST.__globals__["focus_workspace_mac_or_linux"] = forbid_project_focus
    db = hud["db"]
    assert db.DB_PATH.is_relative_to(root) and hud["STATE_FILE"].is_relative_to(root)
    db.send_desktop_notify = lambda *_args, **_kw: None
    for index, title in enumerate(["整理交付说明", "完善侧栏折叠动效", "核对面板布局", "同步设计规范", "更新工作记录"]):
        tid = db.add_task(title, ["P0", "P1", "P1", "P2", "P2"][index],
                          "18:00" if index == 0 else "", index == 3)
    db.toggle_task(tid)
    sessions = [
        dict(id=("codex:" if source=="codex" else "") + str(uuid.UUID(int=i+1)), source=source, task=task, status=status, workspace=ws,
             updatedAt=time.time(), statusSince=time.time()-82, unread=status=="DONE")
        for i, (source, task, status, ws) in enumerate([
            ("codex","检查桌面面板的折叠与展开交互","RUNNING","Clawd Studio"),
            ("antigravity","同步今日的设计稿与进度","BG_WAIT","Design"),
            ("codex","补充使用说明和示例","DONE","Clawd Studio")])
    ]
    hud["STATE_FILE"].parent.mkdir(exist_ok=True)
    hud["STATE_FILE"].write_text(json.dumps({"sessions":{s["id"]: s for s in sessions}}))
    with hud["ThreadingHTTPServer"](("127.0.0.1", 0), hud["Handler"]) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        subprocess.run([sys.argv[1], str(server.server_port)], check=True, timeout=45)
        server.shutdown()
