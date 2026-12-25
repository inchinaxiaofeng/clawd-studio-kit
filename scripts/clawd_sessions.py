"""Shared session cache access, classification and display labels."""
from contextlib import closing, contextmanager
import errno
import json
import os
from pathlib import Path
import re
import sqlite3
import time


SUGGESTION = "This is an app-generated request for a suggested next user message."
_CONSOLIDATION = "## Memory Writing Agent: Phase 2 (Consolidation) You are a Memory Writing Agent."
# AGY also sends a shortened <parent UUID>/<worktree> as the workspace.
_CHILD_DIR = re.compile(
    r"^(?:.*/\.gemini/antigravity(?:-cli)?/worktrees/)?"
    r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}/subagent-[^/]+-self-[0-9a-f]{8}/?$",
    re.I,
)


@contextmanager
def session_lock(path):
    """Serialize cache writers across hooks, HUD and the terminal board."""
    with open(path, "a+b") as lock:
        if os.name == "nt":
            import msvcrt

            # Lock the same first byte even on an empty file. LK_LOCK's default
            # ten one-second attempts would exceed the five-second hook timeout.
            lock.seek(0)
            deadline = time.monotonic() + 3
            while True:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno != errno.EACCES or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.02)
            try:
                yield
            finally:
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def replace_cache(tmp, destination):
    """On Windows, a concurrent reader can briefly prevent an atomic rename."""
    for attempt in range(6):
        try:
            os.replace(tmp, destination)
            return
        except PermissionError:
            if os.name != "nt" or attempt == 5:
                raise
            time.sleep(0.01 * 2 ** attempt)


def is_suggestion(text):
    return isinstance(text, str) and text.lstrip().startswith(SUGGESTION)


def internal_codex_prompt(text, workspace):
    """Match the generated prompt and memory directory together, including short HUD paths."""
    if is_suggestion(text):
        return True
    if not isinstance(text, str) or not workspace:
        return False
    if Path(os.path.normcase(workspace)).parts[-2:] != (".codex", "memories"):
        return False
    prefix = " ".join(text[:256].split())
    # The 80-character event feed replaces the last period with an ellipsis.
    return prefix.startswith(_CONSOLIDATION) or prefix == _CONSOLIDATION[:-1] + "…"


def is_child_workspace(path):
    return bool(_CHILD_DIR.fullmatch(str(path).replace("\\", "/")))


def _agy_indexes():
    for client in ("antigravity", "antigravity-cli"):
        db = Path.home() / ".gemini" / client / "conversation_summaries.db"
        if db.is_file():
            yield db


def child_ids(ids):
    """Read only the AGY parent relation. Missing metadata is not proof of a child."""
    ids = list(ids)
    found = set()
    if not ids:
        return found
    for db in _agy_indexes():
        try:
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.05)) as conn:
                for start in range(0, len(ids), 500):
                    batch = ids[start:start + 500]
                    marks = ",".join("?" for _ in batch)
                    rows = conn.execute(
                        f"SELECT conversation_id FROM conversation_summaries WHERE conversation_id IN ({marks}) "
                        "AND parent_conversation_id != '' AND parent_conversation_id != conversation_id", batch)
                    found.update(row[0] for row in rows)
        except (OSError, sqlite3.Error, ValueError):
            continue
    return found


def hidden_ids():
    # Separate from agy-sessions.json, which is also rewritten by HUD and agy-board.
    try:
        data = json.loads((Path.home() / ".cache/agy-internal-sessions.json").read_text(encoding="utf-8"))
        return {k: v for k, v in data.items() if isinstance(v, (float, int))}
    except (OSError, ValueError, AttributeError):
        return {}


def excluded_agy(workspaces):
    """Also cover children with the same workspace as their parent."""
    children = child_ids(workspaces)
    hidden = hidden_ids()
    return children | {cid for cid, path in workspaces.items()
                       if cid in hidden or is_child_workspace(path)}


def request_preview(text):
    """Extract the actual request before a long attachment list gets truncated."""
    if not isinstance(text, str):
        return ""
    text = text.strip()
    if text.startswith("# Files mentioned by the user:"):
        marker = re.search(r"## My request(?: for Codex)?:", text)
        if not marker:
            return ""  # Legacy cache may contain only the first 120 characters.
        text = text[marker.end():]
    text = re.sub(r'<image\s+name="\[Image #\d+\]"[^>]*>\s*</image>', " ", text)
    text = " ".join(text.split())
    return text[:119] + "…" if len(text) > 120 else text


def _card_index(ids, codex):
    """One read-only query per client, restricted to IDs in the visible page."""
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    try:
        if codex:
            home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
            indexes = [p for p in home.glob("state_*.sqlite") if p.stem[6:].isdigit()]
            if not indexes:
                return {}
            databases = [max(indexes, key=lambda p: int(p.stem[6:]))]
            table, key = "threads", "id"
        else:
            databases = list(_agy_indexes())
            table, key = "conversation_summaries", "conversation_id"
    except OSError:
        return {}
    result = {}
    for db in databases:
        try:
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.05)) as conn:
                columns = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
                fields = ["name", "title", "source", "originator"] if codex else ["title", "source"]
                select = ", ".join(f if f in columns else "NULL" for f in fields)
                rows = conn.execute(f"SELECT {key}, {select} FROM {table} WHERE {key} IN ({marks})", ids)
                for row in rows:
                    result.setdefault(row[0], dict(zip(fields, row[1:])))
        except (OSError, sqlite3.Error, ValueError):
            continue
    return result


def _experiment_label(workspace):
    """Relay uses <run>/workspaces/<number> or <case>/<run>/fork/workspaces/<number>."""
    path = Path(workspace)
    if path.parent.name != "workspaces" or not path.name.isdigit():
        return ""
    run = path.parent.parent
    label = run.name
    if label == "fork" and run.parent.name:
        label = "/".join(filter(None, (run.parent.parent.name, run.parent.name)))
    return f"{label} · {path.name}" if label else ""


def add_card_labels(items):
    """Enrich the response only. A project name is never a conversation key."""
    groups = {True: [], False: []}
    for item in items:
        cid = item.get("id", "")
        source = item.get("source")
        if source == "claude" or (not source and isinstance(cid, str) and cid.startswith("claude:")):
            # Claude Code sends its customized title with SessionStart. Never
            # look up the session in another client's database or transcript.
            item.update(source="claude", isCLI=True)
            title = request_preview(item.get("title"))
            preview = item.get("requestPreview")
            if not isinstance(preview, str):
                preview = request_preview(item.get("task"))
            if title:
                item["conversationTitle"] = title
            item["requestPreview"] = "" if preview == title else preview
            continue
        if not isinstance(cid, str) or source not in (None, "codex", "antigravity"):
            continue
        codex = source == "codex" or (source is None and cid.startswith("codex:"))
        groups[codex].append((cid.removeprefix("codex:") if codex else cid, item))
    for codex, group in groups.items():
        index = _card_index([cid for cid, _ in group], codex)
        for cid, item in group:
            info = index.get(cid, {})
            cli = (info.get("source") in ("cli", "CORTEX_TRAJECTORY_SOURCE_CLI")
                   or info.get("originator") == "codex-tui")
            title = (request_preview(info.get("name")) or request_preview(info.get("title"))
                     or request_preview(item.get("title")))
            preview = item.get("requestPreview")
            if not isinstance(preview, str):
                preview = request_preview(item.get("task"))
            if cli:
                item["isCLI"] = True
                experiment = _experiment_label(item.get("workspacePath") or item.get("workspace") or "")
                title = title or experiment
                if experiment and preview.startswith("Edit only task files in the current directory. Do not delegate"):
                    preview = ""
            if title:
                item["conversationTitle"] = title
            if title or "task" in item or "requestPreview" in item:
                item["requestPreview"] = "" if preview == title else preview
