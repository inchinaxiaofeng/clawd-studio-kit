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
    codex = root / ".codex"
    codex.mkdir()
    def uid(n):
        return str(uuid.UUID(int=n))
    with sqlite3.connect(codex / "state_5.sqlite") as index:
        index.executescript("""
            CREATE TABLE threads (id TEXT PRIMARY KEY, archived INTEGER, rollout_path TEXT,
                cwd TEXT, created_at INTEGER, updated_at INTEGER, attached_thread_parent_id TEXT,
                source TEXT, originator TEXT, title TEXT);
            CREATE TABLE thread_spawn_edges (parent_thread_id TEXT, child_thread_id TEXT);
        """)
        for number, cwd in [(1, "/work/shared"), (3, "/work/shared"), (4, "/work/only"),
                            (5, "/work/gone"), (6, "/work/archive"), (7, "/work/child"),
                            (14, "/work/only"), (15, "/work/exec")]:
            file = codex / ("rollout-test-" + uid(number) + ".jsonl")
            if number != 5:
                file.touch()
            index.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?)",
                          (uid(number), number == 6, str(file), cwd, 1000, 1100, uid(4) if number == 7 else None,
                           "exec" if number == 15 else "vscode",
                           {14: "codex-tui", 15: "codex_exec"}.get(number, "Codex Desktop"), "确认下一步"))
        index.execute("INSERT INTO thread_spawn_edges VALUES (?,?)", (uid(1),uid(8)))
        index.executemany("INSERT INTO thread_spawn_edges VALUES (?,?)", [(uid(9),uid(10)), (uid(10),uid(9))])
    with sqlite3.connect(codex / "thread_history_1.sqlite") as history:
        history.execute("CREATE TABLE thread_turns (thread_id TEXT, turn_id TEXT, rollout_byte_offset INTEGER, started_at INTEGER, status TEXT, rollout_ordinal INTEGER)")
        history.execute("INSERT INTO thread_turns VALUES (?,?,?,?,?,?)", (uid(4), "turn4", 0, int(time.time()), "inProgress", 1))
        history.execute("INSERT INTO thread_turns VALUES (?,?,?,?,?,?)", (uid(1), "turn1", 0, int(time.time()), "inProgress", 1))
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
