#!/usr/bin/env python3
"""SQLite task & AI-session index store + protected Markdown daily report exporter."""

from contextlib import closing, contextmanager
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unicodedata
from datetime import datetime, date, timedelta
from pathlib import Path

from clawd_sessions import excluded_agy, internal_codex_prompt, replace_cache

DATA_DIR = Path.home() / ".local" / "share" / "clawd-daily"
DB_PATH = DATA_DIR / "tasks.db"
CONFIG_FILE = Path.home() / ".config" / "clawd-studio" / "config.json"


def _resolve_daily_dir() -> Path:
    env_dir = os.environ.get("CLAWD_DAILY_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    try:
        if CONFIG_FILE.exists():
            cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
            if cfg.get("daily_dir"):
                return Path(cfg["daily_dir"]).expanduser()
    except Exception:
        pass
    return Path.home() / "clawd-daily"


DAILY_DIR = _resolve_daily_dir()

PLAN_REMIND_HOUR = 10
PLAN_REMIND_MINUTE = 40
EVENING_REVIEW_HOUR = 20
EVENING_REVIEW_MINUTE = 0

AI_START = "<!-- AI_SUMMARY_START -->"
AI_END = "<!-- AI_SUMMARY_END -->"
NOTES_START = "<!-- USER_NOTES_START -->"
NOTES_END = "<!-- USER_NOTES_END -->"

PRIO_ORDER = {"P0": 0, "P1": 1, "P2": 2}


def today_str() -> str:
    return date.today().strftime("%Y-%m-%d")


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'P1',
            status TEXT NOT NULL DEFAULT 'todo',
            task_date TEXT NOT NULL,
            due_time TEXT DEFAULT '',
            snooze_until TEXT DEFAULT '',
            last_nagged_at TEXT DEFAULT '',
            pomo_count INTEGER NOT NULL DEFAULT 0,
            is_daily INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            completed_at TEXT DEFAULT ''
        )
        """
    )
    # Safe migration for existing DBs
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
    if "is_daily" not in cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN is_daily INTEGER NOT NULL DEFAULT 0")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_sessions (
            session_id TEXT NOT NULL,
            work_date TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'antigravity',
            workspace TEXT DEFAULT '',
            transcript_path TEXT DEFAULT '',
            title TEXT DEFAULT '',
            turns INTEGER NOT NULL DEFAULT 0,
            active_seconds REAL NOT NULL DEFAULT 0,
            last_status TEXT DEFAULT '',
            first_ts TEXT DEFAULT '',
            last_ts TEXT DEFAULT '',
            PRIMARY KEY (session_id, work_date)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


@contextmanager
def transaction():
    # sqlite3's built-in context manager commits or rolls back but never closes.
    with closing(get_conn()) as conn, conn:
        yield conn


def get_meta(key: str, default: str = "") -> str:
    with transaction() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def set_meta(key: str, value: str) -> None:
    with transaction() as conn:
        conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        conn.commit()


def rollover_and_reset_daily() -> None:
    """Carry over unfinished tasks & reset daily recurring tasks each morning."""
    today = today_str()
    with transaction() as conn:
        # 1. Rollover normal unfinished tasks to today
        conn.execute(
            "UPDATE tasks SET task_date = ? WHERE status = 'todo' AND task_date < ?",
            (today, today),
        )
        # 2. Reset daily recurring tasks that were completed/dated before today
        conn.execute(
            """
            UPDATE tasks
            SET status = 'todo',
                task_date = ?,
                completed_at = '',
                snooze_until = '',
                last_nagged_at = ''
            WHERE is_daily = 1 AND task_date < ?
            """,
            (today, today),
        )
        conn.commit()


def parse_quick_input(raw: str, default_prio: str = "P1") -> tuple:
    text = raw.strip()
    prio = default_prio
    due = ""

    m_prio = re.search(r"\b(P0|P1|P2)\b", text, re.IGNORECASE)
    if m_prio:
        prio = m_prio.group(1).upper()
        text = (text[: m_prio.start()] + " " + text[m_prio.end() :]).strip()

    m_time = re.search(r"\b(\d{1,2}[:：]\d{2})\b", text)
    if m_time:
        hh, mm = m_time.group(1).replace("：", ":").split(":")
        h_i, m_i = int(hh), int(mm)
        if 0 <= h_i <= 23 and 0 <= m_i <= 59:
            due = f"{h_i:02d}:{m_i:02d}"
            text = (text[: m_time.start()] + " " + text[m_time.end() :]).strip()

    title = " ".join(text.split()) or raw.strip()
    return title, prio, due


def add_task(title: str, priority: str = "P1", due_time: str = "", is_daily: bool = False) -> int:
    priority = priority.upper() if priority.upper() in PRIO_ORDER else "P1"
    today = today_str()
    with transaction() as conn:
        cur = conn.execute(
            """
            INSERT INTO tasks (title, priority, status, task_date, due_time, is_daily, created_at)
            VALUES (?, ?, 'todo', ?, ?, ?, ?)
            """,
            (title.strip(), priority, today, due_time.strip(), 1 if is_daily else 0, now_iso()),
        )
        task_id = cur.lastrowid
        conn.commit()
    export_daily_markdown()
    return int(task_id)


def _task_name(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def capture_task(title: str, source: str, project: str, session: str = "",
                 key: str = "", priority: str = "P1") -> dict:
    """Record a session's explicit handoff. Do not rewrite a user's existing task."""
    title, project = " ".join(title.split()), " ".join(project.split())
    if not 1 <= len(title) <= 200 or not 1 <= len(project) <= 64:
        raise ValueError("标题须为 1–200 字，项目名须为 1–64 字")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,31}", source) or priority not in PRIO_ORDER:
        raise ValueError("来源或优先级无效")
    if any(not re.fullmatch(r"[a-zA-Z0-9_.:-]{0,128}", value) for value in (session, key)):
        raise ValueError("会话 ID 和事项标识只支持字母、数字及 _ . : -，最多 128 字符")
    source = source.lower()
    name, scope = _task_name(title), _task_name(project)
    # Without an explicit identity, limit replay protection to the current day.
    identity = [source, scope, session or ("" if key else today_str()),
                ["key", key] if key else ["title", name]]
    token = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    with transaction() as conn:
        # One writer checks both the original handoff and the current editable title.
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""CREATE TABLE IF NOT EXISTS task_captures(
            token TEXT PRIMARY KEY, task INTEGER NOT NULL UNIQUE, source TEXT NOT NULL,
            project TEXT NOT NULL, session TEXT NOT NULL)""")
        previous = conn.execute("""SELECT c.task, t.status FROM task_captures c
            LEFT JOIN tasks t ON t.id=c.task WHERE c.token=?""", (token,)).fetchone()
        if previous:
            return dict(created=False, id=previous["task"], status=previous["status"] or "deleted")
        for row in conn.execute("""SELECT t.id,t.title,c.project FROM tasks t
                LEFT JOIN task_captures c ON c.task=t.id WHERE t.status='todo'"""):
            if _task_name(row["title"]) == name and (
                    not row["project"] or _task_name(row["project"]) == scope):
                return dict(created=False, id=row["id"], status="todo")
        tid = conn.execute("""INSERT INTO tasks(title,priority,status,task_date,created_at)
                              VALUES(?,?,'todo',?,?)""",
                           (title, priority, today_str(), now_iso())).lastrowid
        conn.execute("INSERT INTO task_captures(token,task,source,project,session) VALUES(?,?,?,?,?)",
                     (token, tid, source, project, session))
        return dict(created=True, id=tid, status="todo")


def _has_desk_links(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='desk_link'").fetchone()


def _tasks_with_deadlines(conn, rows):
    """Preserve the existing HH:MM field and add absolute inbox dates separately."""
    items = [dict(r) for r in rows]
    if items and _has_desk_links(conn):
        for item in items:
            if not item["due_time"]:
                linked = conn.execute("SELECT due FROM desk_link WHERE task=? AND source GLOB 'om_*'",
                                      (item["id"],)).fetchone()
                if linked and linked["due"]:
                    item["inbox_due"] = linked["due"]
    return items


def list_today_tasks() -> list:
    rollover_and_reset_daily()
    today = today_str()
    with transaction() as conn:
        rows = conn.execute(
            """
            SELECT * FROM tasks
            WHERE status != 'archived'
              AND (task_date = ?
               OR (status = 'todo' AND task_date <= ?)
               OR (status = 'done' AND substr(completed_at, 1, 10) = ?))
            """,
            (today, today, today),
        ).fetchall()
        items = _tasks_with_deadlines(conn, rows)
    items.sort(
        key=lambda t: (
            1 if t["status"] == "done" else 0,
            PRIO_ORDER.get(t["priority"], 9),
            t["due_time"] or "99:99",
            -t["id"],
        )
    )
    return items


def has_planned_today() -> bool:
    today = today_str()
    with transaction() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM tasks WHERE substr(created_at, 1, 10) = ?",
            (today,),
        ).fetchone()
        return (row["c"] if row else 0) > 0


def toggle_task(task_id: int) -> dict:
    with transaction() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            return {}
        new_status = "todo" if row["status"] == "done" else "done"
        completed_at = now_iso() if new_status == "done" else ""
        conn.execute(
            "UPDATE tasks SET status = ?, completed_at = ?, snooze_until = '' WHERE id = ?",
            (new_status, completed_at, task_id),
        )
        conn.commit()
        updated = dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone())
    export_daily_markdown()
    return updated


def delete_task(task_id: int) -> None:
    with transaction() as conn:
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        conn.commit()
    export_daily_markdown()


def update_task(task_id: int, title: str, priority: str, due_time: str, is_daily: bool) -> None:
    priority = priority.upper() if priority.upper() in PRIO_ORDER else "P1"
    with transaction() as conn:
        if _has_desk_links(conn):
            # A manually changed (or subsequently cleared) clock wins. Keep
            # the source/version so an accepted item cannot reappear.
            conn.execute("""UPDATE desk_link SET due='' WHERE source GLOB 'om_*'
                            AND task IN (SELECT id FROM tasks WHERE id=? AND due_time<>?)""",
                         (task_id, due_time.strip()))
        conn.execute(
            """
            UPDATE tasks
            SET title = ?, priority = ?, due_time = ?, is_daily = ?, snooze_until = ''
            WHERE id = ?
            """,
            (title.strip(), priority, due_time.strip(), 1 if is_daily else 0, task_id),
        )
        conn.commit()
    export_daily_markdown()


def snooze_task(task_id: int, minutes: int = 15) -> None:
    until = (datetime.now() + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
    with transaction() as conn:
        conn.execute("UPDATE tasks SET snooze_until = ? WHERE id = ?", (until, task_id))
        conn.commit()


def increment_pomo(task_id: int) -> None:
    with transaction() as conn:
        conn.execute("UPDATE tasks SET pomo_count = pomo_count + 1 WHERE id = ?", (task_id,))
        conn.commit()
    export_daily_markdown()


def clear_completed_today() -> int:
    today = today_str()
    with transaction() as conn:
        # Don't archive recurring daily tasks — keep them so they reset tomorrow
        cur = conn.execute(
            """
            UPDATE tasks SET status = 'archived'
            WHERE status = 'done' AND is_daily = 0
              AND (task_date = ? OR substr(completed_at, 1, 10) = ?)
            """,
            (today, today),
        )
        conn.commit()
        return cur.rowcount


def mark_nagged(task_id: int) -> None:
    with transaction() as conn:
        conn.execute("UPDATE tasks SET last_nagged_at = ? WHERE id = ?", (now_iso(), task_id))
        conn.commit()


def record_ai_session(
    session_id: str,
    workspace: str = "",
    transcript_path: str = "",
    title: str = "",
    add_turn: bool = False,
    add_seconds: float = 0.0,
    last_status: str = "",
    source: str = "antigravity",
) -> None:
    """Store only a lightweight pointer row (~150 bytes) to today's AI session."""
    if not session_id:
        return
    day = today_str()
    ts_str = now_iso()
    with transaction() as conn:
        row = conn.execute(
            "SELECT * FROM ai_sessions WHERE session_id = ? AND work_date = ?",
            (session_id, day),
        ).fetchone()
        if row:
            turns = row["turns"] + (1 if add_turn else 0)
            secs = row["active_seconds"] + max(0.0, float(add_seconds))
            ws = workspace or row["workspace"]
            tp = transcript_path or row["transcript_path"]
            ttl = title or row["title"]
            st = last_status or row["last_status"]
            conn.execute(
                """
                UPDATE ai_sessions
                SET workspace = ?, transcript_path = ?, title = ?,
                    turns = ?, active_seconds = ?, last_status = ?, last_ts = ?
                WHERE session_id = ? AND work_date = ?
                """,
                (ws, tp, ttl, turns, secs, st, ts_str, session_id, day),
            )
        else:
            conn.execute(
                """
                INSERT INTO ai_sessions
                (session_id, work_date, source, workspace, transcript_path, title,
                 turns, active_seconds, last_status, first_ts, last_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    day,
                    source,
                    workspace,
                    transcript_path,
                    title,
                    1 if add_turn else 0,
                    max(0.0, float(add_seconds)),
                    last_status,
                    ts_str,
                    ts_str,
                ),
            )
        conn.commit()


def list_ai_sessions(target_date: str = "") -> list:
    day = target_date or today_str()
    with transaction() as conn:
        rows = conn.execute(
            "SELECT * FROM ai_sessions WHERE work_date = ? ORDER BY first_ts ASC",
            (day,),
        ).fetchall()
    # Keep historical index rows intact, including any user-authored turns.
    excluded = excluded_agy({r["session_id"]: r["workspace"] for r in rows if r["source"] == "antigravity"})
    return [dict(r) for r in rows if r["session_id"] not in excluded
            and not (r["source"] == "codex" and internal_codex_prompt(r["title"], r["workspace"]))]


def due_state(task: dict, now: datetime = None) -> str:
    if task.get("status") != "todo":
        return "normal"
    due = (task.get("due_time") or task.get("inbox_due") or "").strip()
    if not due or ":" not in due:
        return "normal"
    now = now or datetime.now()
    snooze = task.get("snooze_until") or ""
    if snooze:
        try:
            if now < datetime.strptime(snooze, "%Y-%m-%d %H:%M:%S"):
                return "normal"
        except Exception:
            pass
    try:
        if not task.get("due_time") and task.get("inbox_due"):
            due_dt = datetime.strptime(due, "%Y-%m-%d %H:%M")
        else:
            hh, mm = map(int, due.split(":", 1))
            due_dt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        diff = (due_dt - now).total_seconds()
        if diff <= 0:
            return "overdue"
        if diff <= 15 * 60:
            return "soon"
    except Exception:
        pass
    return "normal"


def _windows_notify(title: str, body: str) -> None:
    # Use the registered Windows PowerShell identity. Keep private text out
    # of the command line and insert it as text, never as code or markup.
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = """
$manager = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime]
$xml = $manager::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$nodes = $xml.GetElementsByTagName('text')
$nodes.Item(0).InnerText = $env:CLAWD_TITLE
$nodes.Item(1).InnerText = $env:CLAWD_BODY
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
$manager::CreateToastNotifier('Microsoft.Windows.PowerShell').Show($toast)
"""
    subprocess.Popen(
        [shell, "-NoProfile", "-NonInteractive", "-Command", script],
        env=dict(os.environ, CLAWD_TITLE=title[:200], CLAWD_BODY=body[:500]),
        creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def send_desktop_notify(title: str, body: str, urgency: str = "normal") -> None:
    try:
        if sys.platform == "win32":
            _windows_notify(title, body)
        elif sys.platform == "darwin":
            t_esc = title.replace("\\", "\\\\").replace('"', '\\"')
            b_esc = body.replace("\\", "\\\\").replace('"', '\\"')
            script = f'display notification "{b_esc}" with title "{t_esc}"'
            subprocess.Popen(["osascript", "-e", script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(
                ["notify-send", "-u", urgency, "-a", "Clawd Studio", title, body],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
    except Exception:
        pass


def open_path(path: Path, prefer_editor: bool = False) -> bool:
    try:
        editor = shutil.which("code") if prefer_editor else None
        if sys.platform == "win32":
            # VS Code puts bin/code.cmd on PATH. Invoke the adjacent GUI
            # directly so user-selected paths never pass through cmd.exe.
            exe = Path(editor) if editor else None
            if exe and exe.name.lower() == "code.cmd":
                exe = exe.parent.parent / "Code.exe"
            if exe and exe.is_absolute() and exe.suffix.lower() == ".exe" and exe.is_file():
                subprocess.Popen([str(exe), str(path)])
            else:
                os.startfile(str(path))
            return True
        opener = editor or ("open" if sys.platform == "darwin" else shutil.which("xdg-open") or shutil.which("code"))
        if not opener:
            return False
        subprocess.Popen([opener, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def check_and_fire_reminders() -> dict:
    """Check 10:40 planning, evening review, and deadline reminders."""
    now = datetime.now()
    today = today_str()
    result = {"plan_needed": False, "nagged_ids": []}

    # 1. Daily 10:40 planning reminder
    plan_dt = now.replace(hour=PLAN_REMIND_HOUR, minute=PLAN_REMIND_MINUTE, second=0, microsecond=0)
    if now >= plan_dt and not has_planned_today():
        result["plan_needed"] = True
        if get_meta("last_plan_reminded_date") != today:
            set_meta("last_plan_reminded_date", today)
            send_desktop_notify(
                "☀️ Clawd 提醒：该制定今日任务啦",
                "已经 10:40 了，花 1 分钟在 Clawd Studio 写下今天的 3 件核心任务吧！",
                urgency="normal",
            )

    # 2. An evening review reminder is independent of recap generation.
    rev_dt = now.replace(hour=EVENING_REVIEW_HOUR, minute=EVENING_REVIEW_MINUTE, second=0, microsecond=0)
    if now >= rev_dt and get_meta("last_evening_reminded_date") != today:
        set_meta("last_evening_reminded_date", today)
        send_desktop_notify(
            "🌙 Clawd 晚间复盘提醒",
            "打开 Clawd Studio 的日报中心，回顾今天的工作或生成日报。",
            urgency="normal",
        )

    # 3. Task deadline nagging (every 20m if overdue/soon and not snoozed)
    for t in list_today_tasks():
        ds = due_state(t, now)
        if ds not in ("soon", "overdue"):
            continue
        last_nag = t.get("last_nagged_at") or ""
        should_nag = True
        if last_nag:
            try:
                last_dt = datetime.strptime(last_nag, "%Y-%m-%d %H:%M:%S")
                if (now - last_dt).total_seconds() < 20 * 60:
                    should_nag = False
            except Exception:
                pass
        if should_nag:
            mark_nagged(t["id"])
            result["nagged_ids"].append(t["id"])
            if ds == "overdue":
                send_desktop_notify(
                    f"⏰ Clawd 催办：任务已到点 ({t['due_time'] or t.get('inbox_due')})",
                    f"[{t['priority']}] {t['title']}",
                    urgency="critical",
                )
            else:
                send_desktop_notify(
                    f"🔔 Clawd 提醒：距离截止不到 15 分钟 ({t['due_time'] or t.get('inbox_due')})",
                    f"[{t['priority']}] {t['title']}",
                    urgency="normal",
                )
    return result


def _extract_block(text: str, start_marker: str, end_marker: str) -> str:
    s = text.find(start_marker)
    e = text.find(end_marker)
    if s != -1 and e != -1 and e > s:
        return text[s + len(start_marker) : e].strip("\n")
    return ""


def _fmt_secs(secs: float) -> str:
    s = max(0, int(secs))
    if s < 60:
        return f"{s}s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m}m{s:02d}s"
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}m"


def export_daily_markdown(target_date: str = "", ai_summary_md: str = None) -> Path:
    """Write/update DAILY_DIR/YYYY-MM-DD.md preserving AI & user sections."""
    day = target_date or today_str()
    DAILY_DIR.mkdir(parents=True, exist_ok=True)
    out_path = DAILY_DIR / f"{day}.md"

    existing_text = out_path.read_text(encoding="utf-8") if out_path.exists() else ""
    existing_ai = _extract_block(existing_text, AI_START, AI_END)
    existing_notes = _extract_block(existing_text, NOTES_START, NOTES_END)

    with transaction() as conn:
        rows = conn.execute(
            """
            SELECT * FROM tasks
            WHERE task_date = ?
               OR substr(completed_at, 1, 10) = ?
               OR (status = 'todo' AND task_date <= ?)
            """,
            (day, day, day),
        ).fetchall()
        items = _tasks_with_deadlines(conn, rows)

    done_items = [t for t in items if t["status"] in ("done", "archived") and (t["completed_at"] or "").startswith(day)]
    todo_items = [t for t in items if t["status"] == "todo"]
    done_items.sort(key=lambda t: (PRIO_ORDER.get(t["priority"], 9), t["completed_at"]))
    todo_items.sort(key=lambda t: (PRIO_ORDER.get(t["priority"], 9), t["due_time"] or "99:99"))

    ai_rows = list_ai_sessions(day)
    total_pomo = sum(int(t.get("pomo_count") or 0) for t in done_items + todo_items)

    lines = [
        f"# {day} 每日工作记录",
        "",
        f"> 更新时间：{now_iso()} · 待办已完成 **{len(done_items)}** 项 · 待推进 **{len(todo_items)}** 项"
        + (f" · AI 会话 **{len(ai_rows)}** 个" if ai_rows else "")
        + (f" · 专注 🍅×{total_pomo}" if total_pomo else ""),
        "",
        "## 今日待办",
        f"### 已完成 ({len(done_items)})",
    ]
    if done_items:
        for t in done_items:
            daily_tag = " 🔁" if t.get("is_daily") else ""
            pomo = f" (🍅×{t['pomo_count']})" if t.get("pomo_count") else ""
            done_hm = (t.get("completed_at") or "")[11:16]
            ts_str = f" `{done_hm}`" if done_hm else ""
            lines.append(f"- [x] **[{t['priority']}]**{daily_tag} {t['title']}{pomo}{ts_str}")
    else:
        lines.append("- （暂无）")

    lines.extend(["", f"### 待推进 ({len(todo_items)})"])
    if todo_items:
        for t in todo_items:
            daily_tag = " 🔁" if t.get("is_daily") else ""
            deadline = t.get("due_time") or t.get("inbox_due")
            due = f" (截止 `{deadline}`)" if deadline else ""
            pomo = f" (🍅×{t['pomo_count']})" if t.get("pomo_count") else ""
            lines.append(f"- [ ] **[{t['priority']}]**{daily_tag} {t['title']}{due}{pomo}")
    else:
        lines.append("- 🎉 今日待办已全部清空！")

    # Protected AI Collaboration Summary section
    lines.extend(["", "## 今日 AI 协作记录", AI_START])
    if ai_summary_md is not None:
        lines.append(ai_summary_md.strip())
    elif existing_ai:
        lines.append(existing_ai)
    elif ai_rows:
        lines.append("_（当前为实时索引，可在日报中心用 Codex 生成深度总结）_")
        for r in ai_rows:
            ws = r.get("workspace") or "-"
            ttl = r.get("title") or r["session_id"][:8]
            dur = _fmt_secs(r.get("active_seconds") or 0)
            lines.append(f"- **[{ws}]** {ttl} · {r['turns']} 轮 · 运行 `{dur}`")
    else:
        lines.append("_（可运行 `clawd-daily-recap`，由 Codex 读取今日 Antigravity 和 Codex 会话生成总结）_")
    lines.append(AI_END)

    # Protected User Notes section
    lines.extend(["", "## 今日随记 / 复盘", NOTES_START])
    if existing_notes:
        lines.append(existing_notes)
    else:
        lines.append("<!-- 在此手写你的今日思考或明日计划，自动更新日报时不会覆盖本区域 -->")
    lines.extend([NOTES_END, ""])

    write_report(out_path, "\n".join(lines))
    return out_path


def write_report(path: Path, contents: str) -> None:
    """Stage each writer separately and tolerate brief Windows reader locks."""
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8")
    try:
        with tmp:
            tmp.write(contents)
        replace_cache(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
