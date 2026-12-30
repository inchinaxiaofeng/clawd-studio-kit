"""Shared session cache access, classification and display labels."""
from contextlib import closing, contextmanager
from datetime import datetime
import errno
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time


SUGGESTION = "This is an app-generated request for a suggested next user message."
_AMBIENT_PROMPTS = (
    "# Overview Generate 0 to 3 hyperpersonalized suggestions for what this user can do with Codex in ",
    "You are an expert at upholding safety and compliance standards for Codex ambient suggestions.",
)
WAITING = ("WAITING_FOR_INPUT", "WAITING_FOR_APPROVAL")
ACTIVE = ("RUNNING", "BG_WAIT", *WAITING)
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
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
    """Recognize Codex background prompts in hooks, cached cards and reports."""
    if is_suggestion(text):
        return True
    if not isinstance(text, str):
        return False
    prefix = " ".join(text[:256].split())
    # The event feed keeps the first 79 characters and an ellipsis.
    if any(prefix.startswith(prompt) or prefix == prompt[:79] + "…" for prompt in _AMBIENT_PROMPTS):
        return True
    if not workspace:
        return False
    if Path(os.path.normcase(workspace)).parts[-2:] != (".codex", "memories"):
        return False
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
    text = re.sub(r'<image\s+name="\[Image #\d+\]"[^>]*>\s*</image>', " ", text).strip()
    # A desktop export may put image placeholders in a separate content block,
    # or truncate a tag before its closing delimiter.
    text = re.split(r"(?i)</?image\b|\[Image #\d+\]|(?:\r?\n)+# Files mentioned by the user:|"
                    r"(?:\r?\n)+## codex-clipboard-|(?:\r?\n)+Image attachment:", text, maxsplit=1)[0].strip()
    # CLI notifications and desktop envelopes are not new user assignments.
    # Match incomplete tags as well, for old 120-character cache entries.
    if is_suggestion(text) or text.startswith(("# AGENTS.md", _CONSOLIDATION)) or re.match(
            r"(?i)^</?(?:task-notification|task-id|local-command-\w+|system-reminder|environment_context|"
            r"send_user_message_question_reply|instructions|command-\w+|teammate-message|hook_event|image)\b", text):
        return ""
    text = " ".join(text.split())
    return text[:119] + "…" if len(text) > 120 else text


_SMALL_TURN = re.compile(
    r"(?i)(?:好(?:的|了)?|嗯+|行|可以(?:了)?|没问题|确认|同意|收到|谢谢|对|是的?|不用了|"
    r"已(?:经)?(?:授权|审核|完成)(?:了)?|继续(?:吧|做|执行|完成|加油)?|再试(?:一下|一次)?|"
    r"推(?:上去|一下|送)|加一下|ok(?:ay)?|yes|no|thanks?|continue|go ahead|keep going|retry|push)"
)


def titles_enabled():
    path = Path.home() / ".config/clawd-studio/session-titles.json"
    try:
        return json.loads(path.read_text(encoding="utf-8-sig")).get("enabled") is True
    except (OSError, ValueError, AttributeError):
        return False


def title_request(text):
    """A small, plain-text hint. Reject sensitive turns rather than quoting part of a secret."""
    if not isinstance(text, str):
        return ""
    # Long duplicated Markdown URLs can fill the entire legacy preview before
    # the user's first sentence. Remove links before enforcing the short limit.
    text = re.sub(r"(?i)\[https?://[^\]\s]+\]\(https?://[^)\s]+\)", " ", text)
    text = re.sub(r"(?i)(?:https?|ftp|file|vscode|codex)://[^\s，。；、<>]+|www\.[^\s，。；、]+", " ", text)
    text = request_preview(text)
    if not text or re.search(
            r"(?i)-----BEGIN|(?:api[_ -]?key|token|secret|password|passwd|authorization|cookie|"
            r"密钥|验证码|密码|口令|私钥|凭证)\s*(?:[:=：]|是|为|\s+\S)|bearer\s+|"
            r"(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA)[a-z0-9_-]{5,}|"
            r"(?:[A-Za-z0-9+/=_-]{32,})|<[^>]*>|^\s*(?:ssh |curl |powershell |git |/[\w-]+\s)", text):
        return ""
    text = re.sub(r"""(?i)(?:[a-z]:[\\/]|\\\\|(?<![\w.])(?:~/|/|\.\.?/))[^，。；、"'<>]*""", " ", text)
    text = re.sub(r"(?i)\S+@[\w.-]+\.[a-z]{2,}|(?:ou|oc|om|img|file)_[\w-]{5,}|"
                  r"(?<!\d)(?:\d{1,3}\.){3}\d{1,3}(?!\d)|\d{7,}|"
                  r"(?<!\w)@[\w.-]+|[a-fA-F0-9]{8}-[a-fA-F0-9-]{24,}", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" \t\n[]()<>。！.!？?，,;；…")
    if not re.search(r"[^\W\d_]", text) or _SMALL_TURN.fullmatch(text) or re.fullmatch(
            r"(?i)[^a-z0-9]*(?:https?|www)[:./…\s]*", text):
        return ""
    return text


def _codex_index(prefix):
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    indexes = [p for p in home.glob(f"{prefix}_*.sqlite") if p.stem[len(prefix)+1:].isdigit()]
    return max(indexes, key=lambda p: int(p.stem[len(prefix)+1:]), default=None)


def _card_index(ids, codex):
    """One read-only query per client, restricted to IDs in the visible page."""
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    try:
        if codex:
            db = _codex_index("state")
            if not db:
                return {}
            databases = [db]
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
                fields = (["name", "title", "source", "originator", "rollout_path"] if codex else
                          ["title", "source", "status", "not_fully_idle", "killed", "last_modified_time"])
                select = ", ".join(f if f in columns else "NULL" for f in fields)
                rows = conn.execute(f"SELECT {key}, {select} FROM {table} WHERE {key} IN ({marks})", ids)
                for row in rows:
                    result.setdefault(row[0], dict(zip(fields, row[1:])))
        except (OSError, sqlite3.Error, ValueError):
            continue
    return result


def _codex_finishes(ids):
    """Only the latest turn of the indexed history segment can end a live card."""
    if not ids:
        return
    try:
        db = _codex_index("thread_history")
        if not db:
            return
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.05)) as conn:
            for cid, info in _card_index(ids, True).items():
                path = info.get("rollout_path") or ""
                match = re.search(r"-" + re.escape(cid) + r"(?:_([0-9a-f-]{36}))?\.jsonl$", path)
                if not match:
                    continue
                row = conn.execute(
                    "SELECT status, completed_at, turn_id FROM thread_turns WHERE thread_id=? "
                    "ORDER BY rollout_ordinal DESC LIMIT 1", (match[1] or cid,)).fetchone()
                if row and row[1]:
                    status = {"completed": "DONE", "failed": "ERROR", "interrupted": "CANCELED"}.get(row[0])
                    if status:
                        yield "codex:" + cid, status, row[1], row[2]
    except (OSError, sqlite3.Error, ValueError):
        return


def _agy_finishes(ids):
    for cid, info in _card_index(ids, False).items():
        # IDLE by itself also describes a turn waiting on background work.
        if info["status"] != "CASCADE_RUN_STATUS_IDLE" or info["not_fully_idle"] != 0:
            continue
        try:
            stamp = info["last_modified_time"]
            if not isinstance(stamp, str):
                continue
            end = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
        except (TypeError, ValueError, OSError, OverflowError):
            continue
        yield cid, "CANCELED" if info["killed"] else "DONE", end, None


TERMINAL = ("DONE", "ERROR", "CANCELED")
RECENT_FINISH = 120


def confirmed_finishes(sessions, now, repair_shutdowns=False):
    """Return corrections backed by local client records. Never finish by age alone."""
    codex, agy = [], []
    for cid, item in sessions.items():
        active = item.get("status") in ACTIVE
        shutdown = repair_shutdowns and item.get("lastEvent") == "SessionEnd" and item.get("status") == "DONE"
        if not (active or shutdown) or now - item.get("updatedAt", now) < 5:
            continue  # Let normal Stop hooks finish recording the turn first.
        if cid.startswith("codex:"):
            codex.append(cid[6:])
        elif active and not cid.startswith("claude:"):
            agy.append(cid)
    result = {}
    for cid, status, end, turn in (*_codex_finishes(codex), *_agy_finishes(agy)):
        item = sessions[cid]
        if end > now - 5 or (turn and item.get("turnId") and turn != item["turnId"]):
            continue
        if item.get("status") == "DONE":
            # A legacy SessionEnd stamped the shutdown time over a prior Stop.
            if end >= item["updatedAt"] or end < int(item.get("turnStartTs", 0)):
                continue
        elif end < item["updatedAt"]:
            continue  # A previous turn ended before this hook.
        corrected = dict(item, status=status, updatedAt=end, statusSince=end,
                         fullyIdle=True, lastEvent="IndexConfirmed")
        if item.get("status") != "DONE" and status != "CANCELED" and now - end <= RECENT_FINISH:
            corrected["unread"] = True
        result[cid] = corrected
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


def add_card_labels(items, manual=None):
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
                if manual is not None:
                    manual[cid] = title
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
                if (manual is not None and codex and request_preview(info.get("name"))
                        and not request_preview(info.get("title")).startswith(title.rstrip("…"))):
                    manual[item["id"]] = title
            if title or "task" in item or "requestPreview" in item:
                item["requestPreview"] = "" if preview == title else preview


def _codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _latest_codex_db(home, prefix):
    try:
        candidates = [p for p in home.glob(f"{prefix}_*.sqlite") if p.stem[len(prefix) + 1:].isdigit()]
    except OSError:
        return None
    if not candidates:
        return None
    return max(candidates, key=lambda p: int(p.stem[len(prefix) + 1:]))


def _normalize_rollout_path(raw):
    if not isinstance(raw, str) or not raw:
        return None
    cleaned = raw
    if os.name == "nt" and cleaned.startswith("\\\\?\\") and not cleaned.startswith("\\\\?\\UNC\\"):
        cleaned = cleaned[4:]
    path = Path(cleaned)
    if not path.is_absolute() or path.suffix.lower() != ".jsonl":
        return None
    return path


def _verified_codex_history(owner_id, raw_path):
    """Verify rollout filename and first session_meta header belong to owner_id."""
    if not isinstance(owner_id, str) or not _UUID_RE.fullmatch(owner_id):
        return None
    path = _normalize_rollout_path(raw_path)
    if path is None:
        return None
    stem = path.stem
    if stem.endswith("-" + owner_id):
        history_id = owner_id
    else:
        sep = stem.rfind("_")
        if sep <= 0 or not stem[:sep].endswith("-" + owner_id):
            return None
        suffix = stem[sep + 1:]
        if not _UUID_RE.fullmatch(suffix):
            return None
        history_id = suffix
    try:
        if path.is_symlink() or not path.is_file():
            return None
        with path.open("rb") as fh:
            first = fh.readline(1_048_576)
        if not first.endswith(b"\n") and len(first) >= 1_048_576:
            return None
        header = json.loads(first.decode("utf-8"))
        if (not isinstance(header, dict) or header.get("type") != "session_meta"
                or not isinstance(header.get("payload"), dict)
                or str(header["payload"].get("id") or "").lower() != owner_id):
            return None
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return history_id, path


class _CodexRolloutCursor:
    """Incrementally scan only the current turn's bytes; retain offsets & IDs only."""
    __slots__ = ("turn", "path", "offset", "confirmed", "requests")

    def __init__(self, turn, path, offset):
        self.turn = turn
        self.path = path
        self.offset = max(0, int(offset))
        self.confirmed = False
        self.requests = {}  # call_id -> is_async

    def _consume(self, line):
        if len(line) >= 1_048_576:
            return
        if not (
            b"task_started" in line
            or b"request_user_input" in line
            or (self.requests and (
                b"function_call_output" in line
                or b"send_user_message_question_reply" in line
                or b"task_complete" in line
                or b"turn_aborted" in line
            ))
        ):
            return
        try:
            obj = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return
        if not isinstance(obj, dict):
            return
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            return
        ptype = payload.get("type")
        otype = obj.get("type")
        if otype == "event_msg":
            if ptype == "task_started":
                self.confirmed = payload.get("turn_id") == self.turn
                self.requests.clear()
            elif ptype in ("task_complete", "turn_aborted"):
                self.requests.clear()
            return
        if not self.confirmed or otype != "response_item":
            return
        if ptype == "message" and payload.get("role") == "user":
            content = payload.get("content")
            if isinstance(content, list):
                for part in content:
                    if not isinstance(part, dict):
                        continue
                    text = part.get("text")
                    if isinstance(text, str) and text.startswith("<send_user_message_question_reply>"):
                        for cid in [k for k in self.requests if k in text]:
                            self.requests.pop(cid, None)
            return
        call_id = payload.get("call_id")
        if not isinstance(call_id, str) or not call_id:
            return
        if ptype == "function_call":
            name = payload.get("name")
            if name in ("request_user_input", "request_user_input_async"):
                self.requests[call_id] = name.endswith("_async")
        elif ptype == "function_call_output" and self.requests.get(call_id) is False:
            self.requests.pop(call_id, None)

    def scan(self):
        try:
            with self.path.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                end = fh.tell()
                if self.offset > end:
                    self.confirmed = False
                    self.requests.clear()
                    return False
                fh.seek(self.offset)
                remaining = end - self.offset
                limit = min(remaining, 4_194_304)
                if limit > 0:
                    data = fh.read(limit)
                    pos = 0
                    while True:
                        nl = data.find(b"\n", pos)
                        if nl < 0:
                            break
                        self._consume(data[pos:nl])
                        pos = nl + 1
                    self.offset += pos if pos > 0 or limit < 4_194_304 else limit
                    if limit < remaining:
                        return False
        except OSError:
            return False
        return self.confirmed and bool(self.requests)


def _short_cwd(raw):
    if not raw:
        return "-"
    p = Path(raw)
    name = p.name or str(p)
    parent = p.parent.name if p.parent and p.parent != p else ""
    if parent and parent not in ("home", os.environ.get("USER"), os.environ.get("USERNAME")):
        return f"{parent}/{name}"
    return name


class CodexWaitMonitor:
    """Read-only detector for in-progress Codex turns waiting on request_user_input."""

    def __init__(self):
        self._lock = threading.Lock()
        self._cursors = {}

    def waiting_threads(self, *, now=None):
        now = time.time() if now is None else now
        home = _codex_home()
        history_db = _latest_codex_db(home, "thread_history")
        state_db = _latest_codex_db(home, "state")
        if history_db is None or state_db is None:
            with self._lock:
                self._cursors.clear()
            return {}
        try:
            with closing(sqlite3.connect(history_db.as_uri() + "?mode=ro", uri=True, timeout=0.05)) as hconn:
                turns = hconn.execute(
                    """
                    SELECT thread_id, turn_id, rollout_byte_offset, started_at
                    FROM thread_turns t
                    WHERE status = 'inProgress' AND started_at >= ?
                      AND NOT EXISTS (
                          SELECT 1 FROM thread_turns t2
                          WHERE t2.thread_id = t.thread_id AND t2.rollout_ordinal > t.rollout_ordinal
                      )
                    """,
                    (int(now) - 86400,),
                ).fetchall()
        except (OSError, sqlite3.Error, ValueError):
            return {}
        if not turns:
            with self._lock:
                self._cursors.clear()
            return {}
        waiting = {}
        next_cursors = {}
        try:
            with closing(sqlite3.connect(state_db.as_uri() + "?mode=ro", uri=True, timeout=0.05)) as sconn:
                cols = {r[1] for r in sconn.execute("PRAGMA table_info(threads)")}
                fields = ["id", "rollout_path", "cwd", "title", "name", "source", "originator"]
                select = ", ".join(f if f in cols else "NULL" for f in fields)
                with self._lock:
                    old_cursors = dict(self._cursors)
                for hist_id, turn_id, offset, started_at in turns:
                    if (not isinstance(hist_id, str) or not _UUID_RE.fullmatch(hist_id)
                            or not isinstance(turn_id, str) or not turn_id
                            or not isinstance(offset, int) or offset < 0):
                        continue
                    rows = sconn.execute(
                        f"SELECT {select} FROM threads "
                        "WHERE archived = 0 AND source IN ('vscode', 'cli') "
                        "AND (id = ?1 OR rollout_path GLOB '*_' || ?1 || '.jsonl')",
                        (hist_id,),
                    ).fetchall()
                    verified = []
                    for row in rows:
                        info = dict(zip(fields, row))
                        checked = _verified_codex_history(info.get("id"), info.get("rollout_path"))
                        if checked and checked[0] == hist_id:
                            verified.append((info, checked[1]))
                    if len(verified) != 1:
                        continue
                    info, rollout_path = verified[0]
                    if internal_codex_prompt(info.get("title"), info.get("cwd")):
                        continue
                    owner_id = info["id"]
                    prev = old_cursors.get(owner_id)
                    if prev is not None and prev.turn == turn_id and prev.path == rollout_path:
                        cursor = prev
                    else:
                        cursor = _CodexRolloutCursor(turn_id, rollout_path, offset)
                    is_waiting = cursor.scan()
                    next_cursors[owner_id] = cursor
                    if is_waiting:
                        waiting[owner_id] = {
                            "id": "codex:" + owner_id,
                            "source": "codex",
                            "status": "WAITING_FOR_INPUT",
                            "workspace": _short_cwd(info.get("cwd") or ""),
                            "workspacePath": info.get("cwd") or "",
                            "title": request_preview(info.get("name")) or request_preview(info.get("title")),
                            "task": request_preview(info.get("title")),
                            "requestPreview": "",
                            "updatedAt": float(started_at or now),
                            "statusSince": float(started_at or now),
                            "unread": False,
                            "isCLI": info.get("source") == "cli" or info.get("originator") == "codex-tui",
                        }
        except (OSError, sqlite3.Error, ValueError):
            return {}
        with self._lock:
            self._cursors = next_cursors
        return waiting

    def apply(self, items, *, now=None):
        """Mark or insert Codex sessions currently awaiting request_user_input."""
        waiting = self.waiting_threads(now=now)
        if not waiting:
            return items
        by_id = {row.get("id"): idx for idx, row in enumerate(items) if isinstance(row, dict)}
        for card in waiting.values():
            cid = card["id"]
            if cid in by_id:
                row = dict(items[by_id[cid]])
                row["status"] = "WAITING_FOR_INPUT"
                if not row.get("statusSince"):
                    row["statusSince"] = card["statusSince"]
                items[by_id[cid]] = row
            else:
                items.append(card)
        return items
