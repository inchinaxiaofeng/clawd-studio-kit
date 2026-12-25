"""Optional Windows session labels. Keep all I/O and inference off the hook path."""
from collections import Counter
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import time

from clawd_sessions import replace_cache, title_request, titles_enabled
from clawd_title_model import generate

REVIEW_DELAY = 600
FAILURE_DELAY = 900
_ID = re.compile(r"[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}", re.I)


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=True).encode()).hexdigest()


def _hints(values):
    result = []
    for raw in values:
        text = title_request(raw)
        if text and text not in result:
            result.append(text)
    return [result[0], *result[-3:]] if len(result) > 4 else result


def _claude(ids):
    """Bootstrap only visible Claude IDs. Never read transcripts or tool results."""
    if not ids:
        return {}
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    result = {key: {"requests": []} for key in ids}
    try:
        for file in (root / "sessions").glob("*.json"):
            if not file.stem.isdecimal():
                continue
            try:
                if file.is_symlink() or file.stat().st_size > 262144:
                    continue
                row = json.loads(file.read_bytes())
                if not isinstance(row, dict) or row.get("sessionId") not in ids:
                    continue
                entry = result[row["sessionId"]]
                entry["label"] = title_request(row.get("name"))
                if row.get("nameSource") in ("manual", "user", "rename", "custom", "custom-title"):
                    entry["manual"] = entry["label"]
            except (OSError, ValueError, TypeError):
                continue
    except OSError:
        pass

    # Old hooks only kept the latest prompt, which may be a task notification.
    # History stores user input separately. Filter by session ID before decoding.
    needles = [key.encode("ascii") for key in ids]
    try:
        with (root / "history.jsonl").open("rb") as f:
            size = os.fstat(f.fileno()).st_size
            if size > 4*1024*1024:
                f.seek(size - 4*1024*1024)
                f.readline(4*1024*1024)
            for line in f:
                if len(line) > 65536 or not any(key in line for key in needles):
                    continue
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict) or row.get("sessionId") not in ids:
                        continue
                    text = row.get("display")
                    if isinstance(text, str) and not text.strip().startswith(("/", "[Pasted text", "[Image")):
                        item = result[row["sessionId"]]
                        item["requests"] = _hints([*item["requests"], text])
                        if item["requests"]:
                            item["recent"] = item["requests"][-1]
                except (ValueError, TypeError):
                    continue
    except OSError:
        pass
    return result


def _recent_requests(home, key, path):
    """Read just the user's text in the two desktop rollout formats."""
    if not isinstance(path, str) or not _ID.fullmatch(key):
        return []
    result = []
    try:
        src = Path(path)
        if (not src.is_absolute() or src.drive.startswith("\\\\") or not src.name.startswith("rollout-")
                or not src.name.endswith("-" + key + ".jsonl") or src.is_symlink()
                or not src.resolve().is_relative_to((home / "sessions").resolve())):
            return []
        with src.open("rb") as f:
            size = os.fstat(f.fileno()).st_size
            if size > 4*1024*1024:
                f.seek(size - 4*1024*1024)
                f.readline(4*1024*1024)
            for line in f:
                if len(line) > 65536 or not (b'"user_message"' in line[:400] or b'"user"' in line[:400]):
                    continue
                try:
                    row = json.loads(line)
                    data = row.get("payload")
                    if row.get("type") == "event_msg" and data.get("type") == "user_message":
                        result = _hints([*result, data.get("message")])
                    elif (row.get("type") == "response_item" and data.get("type") == "message"
                          and data.get("role") == "user" and isinstance(data.get("content"), list)):
                        parts = [c["text"] for c in data["content"] if isinstance(c, dict)
                                 and c.get("type") == "input_text" and isinstance(c.get("text"), str)]
                        # Additional input_text blocks carry the accompanying
                        # attachment placeholders. Only use the actual request.
                        if parts:
                            result = _hints([*result, parts[0]])
                except (ValueError, AttributeError):
                    continue
    except (OSError, ValueError):
        pass
    return result


def _codex(ids):
    """Read only IDs explicitly present on the local session page."""
    if not ids:
        return {}
    root = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        db = max((p for p in root.glob("state_*.sqlite") if p.stem[6:].isdigit()),
                 key=lambda file: int(file.stem[6:]))
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=.1)) as conn:
            marks = ",".join("?" for _ in ids)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(threads)")}
            path = "rollout_path" if "rollout_path" in columns else "NULL"
            first = "substr(first_user_message,1,4096)" if "first_user_message" in columns else "NULL"
            rows = conn.execute(f"SELECT id, {first}, {path} FROM threads WHERE id IN ({marks})",
                                list(ids)).fetchall()
        result = {}
        for key, text, path in rows:
            recent = _recent_requests(root, key, path)
            result[key] = {"requests": _hints([text, *recent]), "recent": recent[-1] if recent else ""}
        return result
    except (OSError, sqlite3.Error, ValueError):
        return {}


def _collect(items, manual):
    """Make local lookup keys distinct even when two clients use the same UUID."""
    result = {}
    for item in items[:10]:
        hints = item.pop("titleHints", [])
        cid = item.get("id")
        source = item.get("source") or ("codex" if str(cid).startswith("codex:") else "antigravity")
        if not isinstance(cid, str) or source not in ("claude", "codex", "antigravity"):
            continue
        key = cid.removeprefix(source + ":")
        if not key or len(key) > 160:
            continue
        raw_label = item.get("conversationTitle")
        label = title_request(raw_label)
        if isinstance(raw_label, str) and re.search(r"(?i)https?://|^https?-", raw_label):
            label = ""
        preview = title_request(item.get("requestPreview", item.get("task")))
        name = label if manual.get(cid) and label else ""
        requests = _hints([*(hints[:4] if isinstance(hints, list) else []), preview])
        # A follow-up such as "continue" is neither a new goal nor a reason to pay for inference.
        version = _digest([name, label, requests])
        identity = _digest([source, key])
        result[identity] = dict(key=key, source=source, version=version, manual=name, label=label,
                                requests=requests, preview=preview, item=item)
    return result


def _distinguish(entries):
    counts = Counter((e["source"], e["item"].get("conversationTitle")) for e in entries.values())
    for entry in entries.values():
        item = entry["item"]
        title = item.get("conversationTitle")
        if title and counts[entry["source"], title] > 1:
            item["conversationTitle"] = title + " · " + entry["key"][-5:]


class TitleService:
    def __init__(self, path=None, model=generate, enabled=titles_enabled):
        self.path = path or Path.home() / ".cache/clawd-session-titles.json"
        self.model = model
        self.enabled = enabled
        self.lock = threading.Lock()
        self.worker = None
        self.retry = 0
        self.visible = {}
        self.cache = {}
        self.context = {}
        try:
            data = json.loads(self.path.read_bytes())
            if isinstance(data, dict):
                self.cache = {key: v for key, v in data.items() if isinstance(v, dict)
                              and isinstance(v.get("at"), (float, int)) and isinstance(v.get("title"), str)
                              and time.time() - 7*86400 < v["at"] < time.time()+60}
        except (OSError, ValueError):
            pass

    def apply(self, items, manual, *, schedule=True):
        """Render immediately. Only a trusted local refresh may queue a batch."""
        if not self.enabled():
            return
        entries = _collect(items, manual)
        now = time.time()
        batch = {}
        with self.lock:
            if schedule:
                self.visible = {key: e["version"] for key, e in entries.items()}
                self.context = {k: v for k, v in self.context.items() if k in self.visible}
            for key, entry in entries.items():
                item = entry["item"]
                prior = self.cache.get(key, {})
                context = self.context.get(key, {})
                manual_name = entry["manual"] or context.get("manual")
                title = manual_name or prior.get("title")
                label = context.get("label") or entry["label"]
                if not title:
                    title = label or next(iter(entry["requests"]), "")
                    if len(title) > 30:
                        title = title[:29].rstrip() + "…"
                if not title:
                    title = "会话 " + entry["key"][-6:]
                item["conversationTitle"] = title
                item["summarizedTitle"] = bool(not manual_name and prior.get("generated"))
                preview = entry["preview"] or (entry["requests"] or [context.get("recent", "")])[-1]
                item["requestPreview"] = "" if preview == title else preview
                if not schedule or manual_name or self.retry > now or self.worker is not None:
                    continue
                reuse = (prior.get("version") == entry["version"]
                         or bool(prior.get("generated") and now - prior["at"] < REVIEW_DELAY))
                if reuse and (key in self.context or preview or entry["source"] not in ("codex", "claude")):
                    continue
                # Only copy approved, redacted values to the background thread.
                batch[key] = {k: entry[k] for k in ("key", "source", "label", "version", "requests")}
                batch[key]["previous"] = prior.get("title", "")
                batch[key]["reuse"] = reuse
            _distinguish(entries)
            if batch:
                self.worker = threading.Thread(target=self._run, args=(batch,), daemon=True, name="session-titles")
                self.worker.start()

    def _run(self, batch):
        try:
            def missing(source):
                return {row["key"] for key, row in batch.items() if row["source"] == source
                        and key not in self.context and _ID.fullmatch(row["key"])}
            extra = {"claude": _claude(missing("claude")), "codex": _codex(missing("codex"))}
            jobs = {}
            results = {}
            with self.lock:
                for key, row in batch.items():
                    if self.visible.get(key) != row["version"]:
                        continue
                    info = self.context.setdefault(key, extra.get(row["source"], {}).get(row["key"], {}))
                    if info.get("manual") or row["reuse"]:
                        continue
                    requests = _hints([*info.get("requests", []), *row["requests"]])
                    label = info.get("label") or row["label"]
                    if not label and not requests:
                        results[key] = ""
                        continue
                    jobs[key] = dict(requests=requests, label=label, previous=title_request(row["previous"]))
            if not self.enabled():
                return
            if not jobs and not results:
                return
            if jobs:
                answers = self.model(list(jobs.values()))
                if len(answers) != len(jobs):
                    raise ValueError("Incomplete title batch")
                results.update(zip(jobs, answers))
            if not self.enabled():
                return
            now = time.time()
            with self.lock:
                for key, title in results.items():
                    row = batch[key]
                    if self.visible.get(key) != row["version"]:
                        continue  # A new user request arrived while the model ran.
                    title = title_request(title) or row["previous"]
                    self.cache[key] = dict(at=now, title=title, generated=bool(title), version=row["version"])
                self.cache = {k: v for k, v in self.cache.items() if now-v["at"] < 7*86400}
                saved = dict(self.cache)
            self._save(saved)
        except Exception:
            # Never log hints, subprocess diagnostics or prompt content.
            self.retry = time.time() + FAILURE_DELAY
        finally:
            with self.lock:
                self.worker = None

    def _save(self, saved):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False) as f:
            json.dump(saved, f, ensure_ascii=False)
        try:
            replace_cache(Path(f.name), self.path)
        finally:
            Path(f.name).unlink(missing_ok=True)
