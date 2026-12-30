#!/usr/bin/env python3
"""Track Antigravity, Codex and Claude Code lifecycle events for Clawd Studio."""

import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clawd_sessions import (ACTIVE, RECENT_FINISH, WAITING, child_ids, confirmed_finishes, excluded_agy,
                            hidden_ids, is_child_workspace,
                            internal_codex_prompt, replace_cache, request_preview, session_lock,
                            title_request, titles_enabled)

try:
    import clawd_daily_db as daily_db
except Exception:
    daily_db = None

LONG_TASK_NOTIFY_SECONDS = 20.0

CACHE_DIR = Path.home() / ".cache"
HIDDEN_FILE = CACHE_DIR / "agy-internal-sessions.json"
STATE_FILE = CACHE_DIR / "agy-sessions.json"
LOCK_FILE = CACHE_DIR / "agy-sessions.lock"
EVENTS_FILE = CACHE_DIR / "agy-events.log"
CLAWD_RUNTIME_FILE = Path.home() / ".clawd" / "runtime.json"
MAX_EVENT_LINES = 200
PRUNE_AFTER_SECONDS = 7 * 24 * 3600  # 7 days


def island_running() -> bool:
    """Query the current macOS login session. Keep notifications on lookup failure."""
    if sys.platform != "darwin":
        return False
    try:
        result = subprocess.run(
            ["/usr/bin/lsappinfo", "find", "bundleID=local.clawdstudio.float"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=0.3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    # lsappinfo also exits successfully with empty output when no app matches.
    return result.returncode == 0 and result.stdout.strip().startswith(b"ASN:")


def get_clawd_port() -> int:
    try:
        if CLAWD_RUNTIME_FILE.exists():
            rt = json.loads(CLAWD_RUNTIME_FILE.read_text(encoding="utf-8"))
            port = int(rt.get("port", 0))
            if 1024 <= port <= 65535:
                return port
    except Exception:
        pass
    return 0


def forward_to_clawd(payload: dict) -> None:
    port = get_clawd_port()
    if not port:
        return
    event = payload.get("hookEventName") or ""
    cid = payload.get("conversationId") or ""
    if not cid or not event:
        return

    paths = payload.get("workspacePaths") or []
    cwd = paths[0] if paths else (payload.get("cwd") or "")
    has_err = bool(payload.get("error"))
    reason = str(payload.get("terminationReason") or "").lower()

    if event == "PreInvocation":
        state, ev_name = "thinking", "UserPromptSubmit"
    elif event == "PreToolUse":
        tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
        if (tool_call.get("name") or payload.get("tool_name")) == "ask_question":
            state, ev_name = "attention", "PreToolUse"
        else:
            return
    elif event == "PostToolUse":
        if has_err:
            state, ev_name = "error", "PostToolUseFailure"
        else:
            state, ev_name = "working", "PostToolUse"
    elif event == "Stop":
        if payload.get("fullyIdle") is False:
            state, ev_name = "working", "PostToolUse"
        elif has_err or "error" in reason or "fail" in reason:
            state, ev_name = "error", "StopFailure"
        else:
            state, ev_name = "attention", "Stop"
    else:
        return

    body = {
        "state": state,
        "session_id": f"antigravity:{cid}",
        "event": ev_name,
        "agent_id": "antigravity-cli",
    }
    if cwd:
        body["cwd"] = cwd

    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/state",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=0.3):
            pass
    except Exception:
        pass


def now_ts() -> float:
    return time.time()


def fmt_local_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S")


def short_workspace(payload: dict) -> str:
    paths = payload.get("workspacePaths") or []
    cwd = payload.get("cwd") or ""
    raw = paths[0] if paths else cwd
    if not raw:
        return "-"
    p = Path(raw)
    name = p.name or str(p)
    parent = p.parent.name if p.parent and p.parent != p else ""
    if parent and parent not in ("home", os.environ.get("USER"), os.environ.get("USERNAME")):
        return f"{parent}/{name}"
    return name


def clean_text(text: str, max_len: int = 120) -> str:
    if not text:
        return ""
    text = " ".join(text.split())
    if len(text) > max_len:
        return text[: max_len - 1] + "…"
    return text


def append_event(ts: float, status: str, workspace: str, cid: str, task: str, reason: str = "") -> None:
    line = json.dumps(
        {
            "ts": ts,
            "time": fmt_local_time(ts),
            "status": status,
            "workspace": workspace,
            "cid": cid[:8],
            "task": clean_text(task, 80),
            "reason": reason,
        },
        ensure_ascii=False,
    )
    existing = []
    if EVENTS_FILE.exists():
        try:
            existing = EVENTS_FILE.read_text(encoding="utf-8").splitlines()
        except Exception:
            existing = []
    existing.append(line)
    if len(existing) > MAX_EVENT_LINES:
        existing = existing[-MAX_EVENT_LINES:]
    tmp = EVENTS_FILE.with_suffix(".tmp")
    tmp.write_text("\n".join(existing) + "\n", encoding="utf-8")
    replace_cache(tmp, EVENTS_FILE)


def parse_rfc3339(val: str) -> float:
    if not val:
        return 0.0
    try:
        # Handle nanoseconds + trailing Z
        s = val.rstrip("Z")
        if "." in s:
            head, frac = s.split(".", 1)
            s = f"{head}.{frac[:6]}"
        dt = datetime.fromisoformat(s).replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return 0.0


def save_hidden(hidden: dict, ts: float) -> None:
    # Later tool and terminal events often have no prompt or workspace.
    recent = {k: v for k, v in hidden.items() if v >= ts - PRUNE_AFTER_SECONDS}
    tmp = HIDDEN_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(recent), encoding="utf-8")
    os.chmod(tmp, 0o600)
    replace_cache(tmp, HIDDEN_FILE)


def sync_from_ls(sessions: dict, ts: float, skip_cid: str = "") -> None:
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if addr and token:
        try:
            ep = CACHE_DIR / "agy-ls-endpoint.json"
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = ep.with_suffix(".tmp")
            tmp.write_text(json.dumps({"address": addr, "token": token}), encoding="utf-8")
            os.chmod(tmp, 0o600)
            replace_cache(tmp, ep)
        except Exception:
            pass
    if not addr or not token:
        return
    try:
        req = urllib.request.Request(
            f"http://{addr}/product.v1.ConversationService/ListConversations",
            data=json.dumps({"pageSize": 20, "includeArchived": False}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": token,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=0.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return

    conversations = data.get("conversations") or []
    hidden = hidden_ids()
    excluded = child_ids(c.get("id") for c in conversations if c.get("id"))
    changed = False
    for conv in conversations:
        cid = conv.get("id") or ""
        if not cid or cid == skip_cid:
            continue
        state = conv.get("state") or {}
        if (cid in hidden or cid in excluded or conv.get("parentConversationId") or state.get("parentConversationId")
                or conv.get("parent_conversation_id")):
            sessions.pop(cid, None)
            if cid not in hidden:
                hidden[cid] = ts
                changed = True
            continue
        ann = conv.get("annotations") or {}
        run_state = state.get("runState") or ""
        upd = parse_rfc3339(state.get("updateTime") or "")
        title = clean_text(ann.get("title") or state.get("summary") or "")

        entry = sessions.get(cid, {})
        if entry and upd <= entry.get("updatedAt", 0):
            continue  # A stale snapshot must not roll back a newer hook.
        if run_state == "RUN_STATE_RUNNING" and entry.get("status") in WAITING:
            continue  # LS has no waiting state; keep WAITING_FOR_INPUT until PostToolUse/Stop/IDLE.
        if run_state == "RUN_STATE_IDLE" and entry.get("status") in ("DONE", "CANCELED", "ERROR"):
            continue
        if not upd and run_state:
            continue
        upd = upd or ts
        entry.setdefault("id", cid)
        entry.setdefault("createdAt", upd)
        if title and not entry.get("task"):
            entry["task"] = title
        elif title:
            entry["title"] = title
        entry.setdefault("workspace", "-")

        if run_state == "RUN_STATE_RUNNING":
            if entry.get("status") != "RUNNING":
                entry["statusSince"] = upd
                entry["unread"] = False
            entry["status"] = "RUNNING"
        elif run_state == "RUN_STATE_CANCELLING":
            entry["status"] = "CANCELED"
            entry["statusSince"] = upd
        elif run_state == "RUN_STATE_IDLE":
            prior = entry.get("status")
            if prior in ("BG_WAIT", *WAITING) and "notFullyIdle" not in state:
                continue
            next_status = "BG_WAIT" if state.get("notFullyIdle") else "DONE"
            if prior != next_status:
                entry["status"] = next_status
                entry["statusSince"] = upd
                if prior in ACTIVE and next_status == "DONE" and ts - upd <= RECENT_FINISH:
                    entry["unread"] = True
        entry.setdefault("status", "IDLE")
        entry["updatedAt"] = max(entry.get("updatedAt", 0), upd)
        sessions[cid] = entry
    if changed:
        save_hidden(hidden, ts)


def write_state(sessions: dict, ts: float) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"updatedAt": ts, "sessions": sessions}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    replace_cache(tmp, STATE_FILE)


def internal_codex_entry(entry: dict) -> bool:
    return internal_codex_prompt(entry.get("task"), entry.get("workspacePath") or entry.get("workspace"))


def empty_codex_end(entry: dict) -> bool:
    """A lone, successful shutdown with no project or turn is not a task."""
    workspace = entry.get("workspacePath") or entry.get("workspace")
    if os.name == "nt" and workspace:
        path = Path(workspace)
        if path.root and not path.name:
            workspace = "/"
    return (entry.get("lastEvent") == "SessionEnd" and entry.get("status") == "DONE"
            and entry.get("createdAt") is not None and entry["createdAt"] == entry.get("updatedAt")
            and workspace in (None, "", "-", "/")
            and not any(entry.get(key) for key in ("turnStartTs", "task", "title", "unread", "error")))


def claude_event(payload, event, previous):
    """Translate Claude Code notifications without retaining tool input or replies."""
    if event == "Notification":
        kind = payload.get("notification_type")
        if kind == "idle_prompt":
            # Older Claude Code builds have no Interrupt event. Never turn a
            # completed or failed response into an apparent request for input.
            return "Interrupt" if previous in ("RUNNING", *WAITING) else ""
        if kind == "permission_prompt":
            return "WaitingForInput" if previous == "WAITING_FOR_INPUT" else "PermissionRequest"
        if kind in ("elicitation_dialog", "elicitation_url_dialog"):
            return "WaitingForInput"
        return ""
    if event in ("PermissionRequest", "PreToolUse") and payload.get("tool_name") == "AskUserQuestion":
        return "WaitingForInput"
    if event == "PostToolUseFailure":
        # Failed tools can be retried during the same turn. Only StopFailure
        # terminates the whole turn with an API error.
        return "PostToolUse"
    if event == "SessionEnd":
        # Exiting or switching sessions is not a second successful answer.
        return "Interrupt" if previous in ("RUNNING", *WAITING) else ""
    if event == "SessionStart" and payload.get("source") == "compact":
        return ""
    if event in ("SessionStart", "UserPromptSubmit", "PermissionRequest", "PostToolUse",
                 "Stop", "StopFailure", "Interrupt"):
        return event
    return ""


def remember_title_request(entry: dict, preview: str) -> None:
    """Keep the first goal plus the three most recent distinct user requests."""
    if not titles_enabled():
        entry.pop("titleHints", None)
        return
    hint = title_request(preview)
    if not hint:
        return
    hints = entry.get("titleHints")
    if not isinstance(hints, list) or not hints:
        entry["titleHints"] = [hint]
    elif hint != hints[0]:
        recent = [value for value in hints[1:] if value != hint]
        entry["titleHints"] = [hints[0], *recent[-2:], hint]


def ignore_callback(entry, event, payload, turn_id, raw_task, ts):
    """A session can remain open for hours after its last finished turn."""
    prev = entry.get("status")
    if event == "SessionStart":
        return bool(entry)
    if turn_id and entry.get("turnId") and turn_id != entry["turnId"]:
        return True
    if ts < entry.get("updatedAt", 0):
        return True
    if prev in ("DONE", "ERROR", "CANCELED"):
        return event in ("SessionEnd", "Stop", "Interrupt", "PostToolUse", "PreToolUse")
    if event == "PostToolUse":
        return prev == "BG_WAIT" or (prev == "RUNNING" and ts - entry.get("updatedAt", 0) < 5)
    if event == "SessionEnd" and prev in (None, "IDLE"):
        # Closing a workspace (including one cleared from the HUD) is not work.
        return (not raw_task and not payload.get("error") and payload.get("fullyIdle", True)
                and not payload.get("terminationReason"))
    return False


def update_state(payload: dict, source: str = "antigravity") -> None:
    if os.environ.get("CLAWD_TITLE_WORKER") == "1":
        return  # A background title generator must never create its own card.
    event = payload.get("hookEventName") or payload.get("hook_event_name") or ""
    cid = payload.get("conversationId") or payload.get("session_id") or payload.get("thread_id") or ""
    if not cid or not event:
        return
    if source == "claude" and payload.get("agent_id"):
        return  # Nested tools share a session ID with the main conversation.
    if source == "antigravity" and event == "PreToolUse":
        tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
        if (tool_call.get("name") or payload.get("tool_name")) != "ask_question":
            return
    if source in ("codex", "claude") and not str(cid).startswith(source + ":"):
        cid = f"{source}:{cid}"

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    ts = now_ts()

    with session_lock(LOCK_FILE):
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            data = {}

        sessions = data.get("sessions")
        if not isinstance(sessions, dict):
            sessions = {}

        entry = sessions.get(cid, {})
        prev_status = entry.get("status", "")

        if source == "antigravity" and event == "PostToolUse" and prev_status in WAITING:
            tool = payload.get("toolCall")
            name = (tool.get("name") if isinstance(tool, dict) else None) or payload.get("tool_name")
            if name and name != "ask_question":
                return

        ws = short_workspace(payload)
        ws_full = (payload.get("workspacePaths") or [payload.get("cwd") or ""])[0]
        user_turn = event in ("UserPromptSubmit", "PreInvocation")
        submitted = payload.get("lastUserInput") or payload.get("prompt") or payload.get("user_prompt") or ""
        if source == "claude":
            submitted = payload.get("prompt") if event == "UserPromptSubmit" else ""
        raw_task = ""
        if user_turn:
            raw_task = submitted or (payload.get("message") if source != "claude" else "")
        elif source != "claude" and event not in ("PreToolUse", "PostToolUse") and not entry.get("task"):
            # Some clients repeat the prompt or send tool output on later hooks.
            # A lone lifecycle hook may still provide a legacy task.
            raw_task = submitted if event in ("SessionStart", "SessionEnd") else payload.get("lastUserInput")
        preview = request_preview(raw_task)
        attachment = (source == "codex" and isinstance(raw_task, str)
                      and raw_task.lstrip().startswith("# Files mentioned by the user:"))
        image_only = (not preview and isinstance(raw_task, str)
                      and re.match(r"(?i)^\s*(?:<image\b|\[Image #\d+\])", raw_task))
        automated = bool(raw_task) and not preview and not attachment and not image_only
        hidden = hidden_ids()
        if source == "claude":
            event = claude_event(payload, event, prev_status)
            if not event:
                return
            if event == "SessionStart":
                title = request_preview(payload.get("session_title"))
                if not entry and not title:
                    return  # Blank new terminals do not displace actual tasks.
                if title:
                    entry["title"] = title
            entry["isCLI"] = True
            internal = False
        elif source == "codex":
            # An internal turn must not overwrite a genuine thread.
            internal = internal_codex_prompt(
                submitted or raw_task, ws_full or entry.get("workspacePath") or entry.get("workspace"))
            if cid in hidden and event == "UserPromptSubmit" and raw_task and not automated and not internal:
                del hidden[cid]
                save_hidden(hidden, ts)
            if event == "SessionStart" and not entry and not internal and (not raw_task or automated):
                return  # Wait for the prompt to classify this new session.
        else:
            internal = bool(payload.get("parentConversationId") or payload.get("parent_conversation_id")
                            or is_child_workspace(ws_full) or is_child_workspace(entry.get("workspace"))
                            or (cid not in hidden and cid in child_ids([cid])))
        if internal or cid in hidden:
            if cid not in hidden or ts - hidden[cid] > 86400:
                hidden[cid] = ts
                save_hidden(hidden, ts)
            if entry and (source != "codex" or not entry.get("task") or internal_codex_entry(entry)):
                del sessions[cid]
                write_state(sessions, ts)
            return
        if automated and user_turn:
            # Synthetic prompts such as a Claude task completion must not
            # replace a pending approval, its title or the user's last request.
            return
        if not attachment:
            raw_task = preview
        if source != "claude":
            turn_id = payload.get("turn_id") or payload.get("turnId")
            if user_turn:
                if turn_id:
                    entry["turnId"] = turn_id
                else:
                    entry.pop("turnId", None)
            elif ignore_callback(entry, event, payload, turn_id, raw_task, ts):
                return
            elif event == "SessionEnd" and prev_status in ("RUNNING", "BG_WAIT"):
                # The HUD may have been offline when the actual Stop was lost.
                recovered = confirmed_finishes({cid: entry}, ts)
                if recovered:
                    sessions.update(recovered)
                    write_state(sessions, ts)
                    return
        elif event == "PostToolUse" and prev_status == "RUNNING" and ts - entry.get("updatedAt", 0) < 5:
            return
        task = clean_text(str(raw_task or entry.get("task") or ""))
        model = payload.get("modelName") or payload.get("model") or entry.get("model") or ""
        transcript_path = payload.get("transcriptPath") or payload.get("transcript_path") or ""

        entry.setdefault("id", cid)
        entry.setdefault("createdAt", ts)
        entry["source"] = source
        if ws != "-":
            entry["workspace"] = ws
        if ws_full:
            entry["workspacePath"] = ws_full
        if task:
            entry["task"] = task
        if raw_task:
            # Keep the legacy task for reports and older clients.
            entry["requestPreview"] = preview
            if user_turn and submitted:
                remember_title_request(entry, preview)
        if model:
            entry["model"] = model
        entry["updatedAt"] = ts
        entry["lastEvent"] = event

        if event == "SessionStart":
            if prev_status != "RUNNING" or source == "claude":
                entry["status"] = "IDLE"
                entry["statusSince"] = ts
            if source == "claude":
                entry["unread"] = False
                entry["error"] = ""

        elif event in ("PreInvocation", "UserPromptSubmit"):
            inv = payload.get("invocationNum", 0)
            if prev_status in WAITING and event == "PreInvocation" and inv > 0:
                entry["status"] = "RUNNING"
                entry["statusSince"] = entry.get("turnStartTs", ts)
            elif prev_status != "RUNNING" or inv == 0 or event == "UserPromptSubmit":
                entry["status"] = "RUNNING"
                entry["statusSince"] = ts
                entry["turnStartTs"] = ts
                entry["unread"] = False
                entry["error"] = ""
                entry["terminationReason"] = ""
                if prev_status != "RUNNING":
                    append_event(ts, "RUNNING", entry.get("workspace", ws), cid, task)
            else:
                entry["status"] = "RUNNING"
            entry["invocationNum"] = inv
            if daily_db is not None and source != "claude":
                try:
                    daily_db.record_ai_session(
                        session_id=cid,
                        workspace=entry.get("workspace", ws),
                        transcript_path=transcript_path,
                        title=entry.get("title") or task,
                        add_turn=False,
                        add_seconds=0.0,
                        last_status="RUNNING",
                        source=source,
                    )
                except Exception:
                    pass

        elif (source == "claude" and event in ("PermissionRequest", "WaitingForInput")) or (
            source == "antigravity" and event == "PreToolUse"
        ):
            status = "WAITING_FOR_APPROVAL" if event == "PermissionRequest" else "WAITING_FOR_INPUT"
            if status != prev_status:
                entry["statusSince"] = ts
                if source == "antigravity":
                    append_event(ts, status, entry.get("workspace", ws), cid, task)
            entry["status"] = status

        elif event == "PostToolUse":
            entry["status"] = "RUNNING"
            if prev_status in WAITING:
                entry["statusSince"] = entry.get("turnStartTs", ts)
            entry.setdefault("statusSince", ts)

        elif event in ("Stop", "StopFailure", "Interrupt", "SessionEnd"):
            reason = payload.get("terminationReason") or ("USER_CANCELED" if event == "Interrupt" else "")
            fully_idle = payload.get("fullyIdle", True)
            err = clean_text(str(payload.get("error") or ""), 120)
            if event == "StopFailure":
                reason = "ERROR"

            if not fully_idle:
                new_status = "BG_WAIT"
            elif reason == "ERROR" or err:
                new_status = "ERROR"
            elif reason == "USER_CANCELED" or event == "Interrupt":
                new_status = "CANCELED"
            else:
                new_status = "DONE"

            turn_start = entry.get("turnStartTs") or entry.get("statusSince") or ts
            turn_elapsed = max(0.0, ts - float(turn_start))

            entry["status"] = new_status
            entry["statusSince"] = ts
            entry["terminationReason"] = reason
            entry["fullyIdle"] = fully_idle
            entry["error"] = err
            if source == "codex" and cid not in sessions and empty_codex_end(entry):
                return
            if new_status in ("DONE", "ERROR") and (prev_status in ("RUNNING", "BG_WAIT", *WAITING)
                                                   or source == "claude"):
                entry["unread"] = True

            if new_status != prev_status or new_status in ("DONE", "ERROR", "CANCELED"):
                append_event(ts, new_status, entry.get("workspace", ws), cid, task, reason or err)

            if daily_db is not None and source != "claude" and fully_idle and event == "Stop":
                try:
                    daily_db.record_ai_session(
                        session_id=cid,
                        workspace=entry.get("workspace", ws),
                        transcript_path=transcript_path,
                        title=entry.get("title") or task,
                        add_turn=True,
                        add_seconds=turn_elapsed,
                        last_status=new_status,
                        source=source,
                    )
                except Exception:
                    pass

            if fully_idle and event in ("Stop", "StopFailure") and (
                new_status == "ERROR"
                or (new_status == "DONE" and turn_elapsed >= LONG_TASK_NOTIFY_SECONDS
                    and not island_running())
            ):
                try:
                    ws_lbl = entry.get("workspace", ws)
                    src_lbl = {"codex": "Codex", "claude": "Claude Code"}.get(source, "Antigravity")
                    dur_m, dur_s = divmod(int(turn_elapsed), 60)
                    dur_str = f"{dur_m}m{dur_s:02d}s" if dur_m else f"{dur_s}s"
                    if new_status == "ERROR":
                        n_title = f"✖ {src_lbl} 出错 [{ws_lbl}]"
                        n_body = err or task or cid[:8]
                        urg = "critical"
                    else:
                        n_title = f"✔ {src_lbl} 已完成 [{ws_lbl}] ({dur_str})"
                        n_body = clean_text(task or entry.get("title") or cid[:8], 90)
                        urg = "normal"
                    if daily_db is not None:
                        daily_db.send_desktop_notify(n_title, n_body, urgency=urg)
                except Exception:
                    pass

        sessions[cid] = entry
        if source != "claude":
            sync_from_ls(sessions, ts, skip_cid=cid)

        # Prune very old non-running sessions
        cutoff = ts - PRUNE_AFTER_SECONDS
        sessions = {
            k: v
            for k, v in sessions.items()
            if v.get("status") in ACTIVE or v.get("updatedAt", 0) >= cutoff
        }

        write_state(sessions, ts)


def filter_existing(sessions: dict, ts: float) -> None:
    """Migrate old cache entries under the same lock as incoming hooks."""
    removed = excluded_agy({cid: row.get("workspacePath") or row.get("workspace")
                            for cid, row in sessions.items() if not cid.startswith(("codex:", "claude:"))})
    removed.update(cid for cid, row in sessions.items()
                   if cid.startswith("codex:") and internal_codex_entry(row))
    # Drop empty end events without suppressing later turns under the same ID.
    empty_ends = set()
    for cid, row in list(sessions.items()):
        if cid.startswith("codex:") and empty_codex_end(row):
            empty_ends.add((cid[:8], row.get("workspace"), row["updatedAt"]))
            del sessions[cid]
    if removed or empty_ends:
        # The terminal event feed stores only an eight-character ID prefix.
        # Never discard a Codex event by prefix or a colliding AGY prefix.
        child_keys = {(cid[:8], sessions[cid].get("workspace")) for cid in removed
                      if not cid.startswith("codex:")}
        kept_keys = {(cid[:8], row.get("workspace")) for cid, row in sessions.items() if cid not in removed}
        child_keys -= kept_keys
        if EVENTS_FILE.exists():
            lines = EVENTS_FILE.read_text(encoding="utf-8").splitlines(keepends=True)
            kept = []
            for line in lines:
                try:
                    event = json.loads(line)
                    prefix = event.get("cid", "")
                    if prefix.startswith("codex:") and internal_codex_entry(event):
                        continue
                    if (event.get("status") == "DONE" and not event.get("task")
                            and (prefix, event.get("workspace"), event.get("ts")) in empty_ends):
                        continue
                    if (prefix, event.get("workspace")) in child_keys:
                        continue
                except (ValueError, AttributeError, TypeError):
                    pass
                kept.append(line)
            if kept != lines:
                tmp = EVENTS_FILE.with_suffix(".tmp")
                tmp.write_text("".join(kept), encoding="utf-8")
                replace_cache(tmp, EVENTS_FILE)
    if removed:
        hidden = hidden_ids()
        for cid in removed:
            sessions.pop(cid)
            hidden[cid] = ts
        save_hidden(hidden, ts)


def sync_only() -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    ts = now_ts()
    with session_lock(LOCK_FILE):
        data = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
        sessions = data.get("sessions", {})
        if not isinstance(sessions, dict):
            raise ValueError("Unexpected session cache format")
        filter_existing(sessions, ts)
        sync_from_ls(sessions, ts)
        sessions.update(confirmed_finishes(sessions, ts, repair_shutdowns=True))
        write_state(sessions, ts)


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "--sync":
        sync_only()
        return

    source = "antigravity"
    if "--source" in sys.argv:
        idx = sys.argv.index("--source")
        if idx + 1 < len(sys.argv):
            source = sys.argv[idx + 1]

    event = ""
    question = False
    try:
        # Hook JSON arrives as UTF-8 bytes even when redirected stdin defaults
        # to a Windows code page. json.loads also accepts UTF-8 with a BOM.
        raw = getattr(sys.stdin, "buffer", sys.stdin).read()
        if raw.strip():
            payload = json.loads(raw)
            event = payload.get("hookEventName") or payload.get("hook_event_name") or ""
            if event == "PreToolUse":
                call = payload.get("toolCall")
                question = ((call.get("name") if isinstance(call, dict) else None)
                            or payload.get("tool_name")) == "ask_question"
            update_state(payload, source=source)
    except Exception:
        pass

    # Always emit valid JSON and never block the agent loop.
    if source == "antigravity" and (question or event == "Stop"):
        sys.stdout.write('{"decision": "allow"}\n')
    else:
        sys.stdout.write("{}\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
