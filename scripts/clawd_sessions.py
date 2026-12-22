"""Identify internal work by its source metadata or a known application prompt."""
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3


SUGGESTION = "This is an app-generated request for a suggested next user message."
_CONSOLIDATION = "## Memory Writing Agent: Phase 2 (Consolidation) You are a Memory Writing Agent."
# AGY also sends a shortened <parent UUID>/<worktree> as the workspace.
_CHILD_DIR = re.compile(
    r"^(?:.*/\.gemini/antigravity/worktrees/)?"
    r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}/subagent-[^/]+-self-[0-9a-f]{8}/?$",
    re.I,
)


def is_suggestion(text):
    return isinstance(text, str) and text.lstrip().startswith(SUGGESTION)


def internal_codex_prompt(text, workspace):
    """Match the generated prompt and memory directory together, including short HUD paths."""
    if is_suggestion(text):
        return True
    if not isinstance(text, str) or not workspace:
        return False
    if Path(workspace).parts[-2:] != (".codex", "memories"):
        return False
    prefix = " ".join(text[:256].split())
    # The 80-character event feed replaces the last period with an ellipsis.
    return prefix.startswith(_CONSOLIDATION) or prefix == _CONSOLIDATION[:-1] + "…"


def is_child_workspace(path):
    return bool(_CHILD_DIR.fullmatch(str(path)))


def child_ids(ids):
    """Read only the AGY parent relation. Missing metadata is not proof of a child."""
    ids = list(ids)
    found = set()
    if not ids:
        return found
    db = Path.home() / ".gemini/antigravity/conversation_summaries.db"
    try:
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.05)) as conn:
            for start in range(0, len(ids), 500):
                batch = ids[start:start + 500]
                marks = ",".join("?" for _ in batch)
                rows = conn.execute(
                    f"SELECT conversation_id FROM conversation_summaries WHERE conversation_id IN ({marks}) "
                    "AND parent_conversation_id != '' AND parent_conversation_id != conversation_id", batch)
                found.update(row[0] for row in rows)
    except sqlite3.Error:
        pass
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
