#!/usr/bin/env python3
"""Cross-platform (macOS / Windows / Linux) shared core for Clawd Studio HUDs.

Pure Python standard library — zero GTK, AppKit, or Win32 dependencies.
Decouples themes, two-line session title enrichment, deterministic project colors,
transition flash tracking, multi-monitor UI preferences, and optional Desk inbox
bridging from any specific UI frontend (GTK / Web / future native shells).
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import date
from pathlib import Path

CONFIG_DIR = Path.home() / ".config" / "clawd-studio"
UI_PREFS_FILE = CONFIG_DIR / "hud-ui.json"
CACHE_DIR = Path.home() / ".cache"
KIT_SCRIPTS_DIR = Path.home() / ".gemini" / "config" / "scripts"

THEME_ORDER = ["warm", "dark", "glass"]
THEME_LABELS = {
    "warm": "暖白 Clawd Studio",
    "dark": "深色 Studio Dark",
    "glass": "液态玻璃 Liquid Glass",
}

SIZE_MODES = {
    "compact": {"panel_w": 368, "max_list_h": 380, "label": "紧凑"},
    "wide": {"panel_w": 460, "max_list_h": 500, "label": "宽大"},
}

# Decoupled color palettes for GTK/Cairo frontends (RGB / RGBA floats 0..1)
# Default is "warm" (Clawd Studio Warm Alabaster).
GTK_THEMES = {
    "warm": {
        "dark": False,
        "bg": (0.980, 0.969, 0.949, 0.97),
        "bg_bot": (0.969, 0.957, 0.937, 0.98),
        "surface": (1.000, 0.992, 0.984, 0.98),
        "surface_hover": (0.996, 0.984, 0.968, 1.00),
        "surface_done": (0.984, 0.976, 0.962, 0.88),
        "border": (0.902, 0.875, 0.835, 1.00),
        "rim": (1.000, 1.000, 1.000, 0.72),
        "text_primary": (0.137, 0.122, 0.106, 1.00),
        "text_secondary": (0.400, 0.369, 0.333, 1.00),
        "text_muted": (0.549, 0.514, 0.471, 1.00),
        "client_text": (0.341, 0.318, 0.290, 1.00),
        "scrollbar_track": (0.725, 0.686, 0.635, 0.22),
        "scrollbar_thumb": (0.627, 0.580, 0.525, 0.48),
        "accent": (0.851, 0.420, 0.263, 1.00),
        "accent_soft": (0.992, 0.941, 0.918, 1.00),
        "green": (0.020, 0.588, 0.412, 1.00),
        "green_soft": (0.925, 0.992, 0.961, 1.00),
        "red": (0.863, 0.149, 0.149, 1.00),
        "red_soft": (0.996, 0.949, 0.949, 1.00),
        "amber": (0.851, 0.569, 0.149, 1.00),
        "amber_soft": (0.988, 0.957, 0.875, 1.00),
        "blue": (0.080, 0.460, 0.880, 1.00),
        "blue_soft": (0.910, 0.955, 0.996, 0.96),
        "seg_bg": (0.933, 0.914, 0.878, 0.96),
        "seg_active": (1.000, 1.000, 1.000, 1.00),
        "pill_bg": (0.980, 0.969, 0.949, 0.97),
        "shadow": (0.137, 0.122, 0.106, 0.032),
    },
    "dark": {
        "dark": True,
        "bg": (0.125, 0.135, 0.165, 0.95),
        "bg_bot": (0.095, 0.105, 0.132, 0.96),
        "surface": (0.175, 0.190, 0.228, 0.92),
        "surface_hover": (0.215, 0.232, 0.278, 0.96),
        "surface_done": (0.150, 0.162, 0.195, 0.80),
        "border": (1.000, 1.000, 1.000, 0.14),
        "rim": (1.000, 1.000, 1.000, 0.18),
        "text_primary": (0.945, 0.955, 0.975, 0.98),
        "text_secondary": (0.710, 0.745, 0.810, 0.92),
        "text_muted": (0.545, 0.585, 0.655, 0.88),
        "accent": (0.985, 0.495, 0.275, 1.00),
        "accent_soft": (0.945, 0.420, 0.220, 0.18),
        "green": (0.260, 0.830, 0.590, 1.00),
        "green_soft": (0.125, 0.655, 0.445, 0.18),
        "red": (0.980, 0.400, 0.430, 1.00),
        "red_soft": (0.860, 0.215, 0.235, 0.20),
        "amber": (0.960, 0.680, 0.240, 1.00),
        "amber_soft": (0.920, 0.600, 0.120, 0.20),
        "blue": (0.370, 0.745, 0.990, 1.00),
        "blue_soft": (0.120, 0.280, 0.480, 0.30),
        "seg_bg": (1.000, 1.000, 1.000, 0.08),
        "seg_active": (1.000, 1.000, 1.000, 0.18),
        "pill_bg": (0.135, 0.148, 0.180, 0.94),
        "shadow": (0.000, 0.000, 0.000, 0.075),
    },
    "glass": {
        "dark": False,
        "bg": (0.930, 0.952, 0.985, 0.84),
        "bg_bot": (0.895, 0.925, 0.972, 0.88),
        "surface": (0.975, 0.985, 1.000, 0.62),
        "surface_hover": (1.000, 1.000, 1.000, 0.82),
        "surface_done": (0.945, 0.958, 0.980, 0.48),
        "border": (0.740, 0.795, 0.865, 0.58),
        "rim": (1.000, 1.000, 1.000, 0.84),
        "text_primary": (0.135, 0.155, 0.190, 0.96),
        "text_secondary": (0.415, 0.455, 0.520, 0.92),
        "text_muted": (0.550, 0.585, 0.645, 0.86),
        "accent": (0.945, 0.410, 0.200, 1.00),
        "accent_soft": (0.980, 0.925, 0.885, 0.76),
        "green": (0.115, 0.645, 0.440, 1.00),
        "green_soft": (0.885, 0.975, 0.935, 0.72),
        "red": (0.860, 0.210, 0.230, 1.00),
        "red_soft": (0.990, 0.920, 0.925, 0.75),
        "amber": (0.855, 0.495, 0.060, 1.00),
        "amber_soft": (0.995, 0.965, 0.885, 0.78),
        "blue": (0.080, 0.460, 0.880, 1.00),
        "blue_soft": (0.885, 0.945, 0.995, 0.76),
        "seg_bg": (0.835, 0.868, 0.912, 0.64),
        "seg_active": (0.985, 0.992, 1.000, 0.92),
        "pill_bg": (0.895, 0.912, 0.938, 0.86),
        "shadow": (0.120, 0.180, 0.280, 0.045),
    },
}

# Crisp Morandi palette tailored specifically for Warm Alabaster (no muddy olive)
PROJECT_PALETTE_WARM = [
    (0.114, 0.431, 0.376),  # morandi teal-jade
    (0.455, 0.290, 0.545),  # muted plum
    (0.165, 0.475, 0.355),  # pine sage
    (0.675, 0.345, 0.215),  # warm terracotta
    (0.149, 0.373, 0.569),  # lake slate blue
    (0.580, 0.265, 0.405),  # dusty rosewood
    (0.114, 0.431, 0.376),  # morandi teal-jade (replaces muddy olive)
]

PROJECT_PALETTE_LIGHT = [
    (0.145, 0.455, 0.545),  # slate teal
    (0.510, 0.310, 0.620),  # muted plum
    (0.165, 0.490, 0.360),  # forest sage
    (0.690, 0.345, 0.165),  # burnt terracotta
    (0.200, 0.390, 0.690),  # cobalt blue
    (0.610, 0.255, 0.415),  # rosewood
    (0.455, 0.435, 0.140),  # olive bronze
]

PROJECT_PALETTE_DARK = [
    (0.450, 0.815, 0.900),
    (0.790, 0.630, 0.960),
    (0.450, 0.855, 0.675),
    (0.965, 0.640, 0.455),
    (0.550, 0.745, 0.985),
    (0.955, 0.585, 0.735),
    (0.880, 0.820, 0.460),
]

DESK_FILTERS = [
    ("all", "未完成"),
    ("today", "今天"),
    ("follow", "跟进中"),
    ("done", "已完成"),
]


def get_gtk_theme(name: str) -> dict:
    return GTK_THEMES.get(name, GTK_THEMES["warm"])


def next_theme(current: str) -> str:
    try:
        idx = THEME_ORDER.index(current)
    except ValueError:
        return THEME_ORDER[0]
    return THEME_ORDER[(idx + 1) % len(THEME_ORDER)]


def load_ui_prefs(path: Path = None) -> dict:
    p = path or UI_PREFS_FILE
    defaults = {"theme": "warm", "size_mode": "compact", "positions": {}}
    if not p.exists():
        return defaults
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return defaults
        theme = raw.get("theme", "warm")
        if theme not in GTK_THEMES:
            theme = "warm"
        size_mode = raw.get("size_mode", "compact")
        if size_mode not in SIZE_MODES:
            size_mode = "compact"
        positions = raw.get("positions") if isinstance(raw.get("positions"), dict) else {}
        return {"theme": theme, "size_mode": size_mode, "positions": positions}
    except Exception:
        return defaults


def save_ui_prefs(prefs: dict, path: Path = None) -> None:
    p = path or UI_PREFS_FILE
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(prefs, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)
    except Exception:
        pass


def get_monitor_position(prefs: dict, monitor_key: str) -> tuple:
    positions = prefs.get("positions") or {}
    entry = positions.get(monitor_key) or positions.get("default")
    if isinstance(entry, dict) and "x" in entry and "y" in entry:
        try:
            return (int(entry["x"]), int(entry["y"]))
        except (TypeError, ValueError):
            pass
    return (None, None)


def set_monitor_position(prefs: dict, monitor_key: str, x: int, y: int) -> dict:
    positions = dict(prefs.get("positions") or {})
    positions[monitor_key] = {"x": int(x), "y": int(y)}
    positions["default"] = {"x": int(x), "y": int(y)}
    out = dict(prefs)
    out["positions"] = positions
    return out


def snap_window_position(x: int, y: int, w: int, h: int, mon_x: int, mon_y: int, mon_w: int, mon_h: int, threshold: int = 22) -> tuple:
    """Snap window coordinates to top-center, top/bottom, or left/right monitor edges."""
    center_x = mon_x + (mon_w - w) // 2
    nx, ny = x, y
    if abs(nx - center_x) <= threshold:
        nx = center_x
    elif abs(nx - mon_x) <= threshold:
        nx = mon_x + 6
    elif abs((nx + w) - (mon_x + mon_w)) <= threshold:
        nx = mon_x + mon_w - w - 6

    if abs(ny - mon_y) <= threshold:
        ny = mon_y + 6
    elif abs((ny + h) - (mon_y + mon_h)) <= threshold:
        ny = mon_y + mon_h - h - 6
    return (nx, ny)


def client_info(session: dict) -> dict:
    src = str(session.get("source") or session.get("agent_id") or "").lower()
    cid = str(session.get("id") or "").lower()
    if "codex" in src or cid.startswith("codex:"):
        return {
            "key": "codex",
            "label": "Codex",
            "short": "CDX",
            "rgb_light": (0.14, 0.44, 0.56),
            "rgb_dark": (0.44, 0.82, 0.92),
            "hex_light": "#24708f",
            "hex_dark": "#70d1eb",
        }
    if "claude" in src or cid.startswith("claude:"):
        return {
            "key": "claude",
            "label": "Claude Code",
            "short": "CLD",
            "rgb_light": (0.72, 0.36, 0.18),
            "rgb_dark": (0.96, 0.64, 0.44),
            "hex_light": "#b85c2e",
            "hex_dark": "#f5a370",
        }
    return {
        "key": "antigravity",
        "label": "Antigravity",
        "short": "AGY",
        "rgb_light": (0.42, 0.28, 0.68),
        "rgb_dark": (0.76, 0.62, 0.98),
        "hex_light": "#6b47ad",
        "hex_dark": "#c29efa",
    }


def project_short_name(session: dict) -> str:
    ws = str(session.get("workspace") or "").strip()
    if not ws or ws == "-":
        wsp = str(session.get("workspacePath") or "").strip()
        if wsp:
            return Path(wsp.replace("\\", "/")).name
        return ""
    return ws.replace("\\", "/").rstrip("/").split("/")[-1]


def project_color_rgb(project_name: str, dark: bool = False, warm: bool = False) -> tuple:
    key = (project_name or "").strip().lower()
    if not key or key in ("-", "session"):
        return (0.62, 0.66, 0.72) if dark else (0.46, 0.49, 0.54)
    digest = int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:8], 16)
    palette = PROJECT_PALETTE_DARK if dark else (PROJECT_PALETTE_WARM if warm else PROJECT_PALETTE_LIGHT)
    return palette[digest % len(palette)]


def project_color_hex(project_name: str, dark: bool = False) -> str:
    r, g, b = project_color_rgb(project_name, dark=dark)
    return "#{:02x}{:02x}{:02x}".format(int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))


def clean_card_text(raw: str) -> str:
    """Strip attachment preambles, XML request tags, image markers, and quote prefixes."""
    text = (raw or "").strip()
    if not text:
        return ""
    m_req = re.search(r"<USER_REQUEST>(.*?)</USER_REQUEST>", text, flags=re.S)
    if m_req:
        text = m_req.group(1).strip()
    else:
        text = re.sub(r"</?USER_REQUEST>", "", text)
        text = re.split(r"<ADDITIONAL_METADATA>|<EPHEMERAL_MESSAGE>", text, maxsplit=1)[0].strip()
    if text.startswith("# Files mentioned by the user:"):
        m = re.search(r"## My request(?: for Codex)?:", text)
        if not m:
            return ""
        text = text[m.end():].strip()
    idx = text.find("<image name=")
    if idx != -1:
        text = text[:idx].strip()
    text = re.sub(r"^@\[Quote\]\s*", "", text)
    text = " ".join(text.split())
    return "" if text == "等待新任务" else text


def session_title_and_preview(session: dict) -> tuple:
    """Return (bold_title, optional_secondary_preview), avoiding duplicate/blank lines."""
    title = clean_card_text(
        session.get("conversationTitle")
        or session.get("title")
        or session.get("firstTask")
        or ""
    )
    if "requestPreview" in session and session.get("requestPreview") is not None:
        task = clean_card_text(session.get("requestPreview") or "")
    else:
        task = clean_card_text(session.get("task") or "")
    if title and task and title != task:
        return title, task
    primary = title or task or f"会话 {str(session.get('id') or '')[-8:]}"
    return primary, ""


def session_sort_key(item: dict) -> tuple:
    """Action-first session ordering: waiting -> unread done -> error -> done -> running -> bg -> idle."""
    st = str(item.get("status") or "IDLE").upper()
    unread = bool(item.get("unread"))
    if st in ("WAITING_FOR_INPUT", "WAITING_FOR_APPROVAL"):
        rank = 0
    elif st == "DONE" and unread:
        rank = 1
    elif st == "ERROR":
        rank = 2
    elif st == "DONE":
        rank = 3
    elif st == "RUNNING":
        rank = 4
    elif st == "BG_WAIT":
        rank = 5
    elif st == "CANCELED":
        rank = 6
    else:
        rank = 7
    return (rank, -float(item.get("updatedAt") or 0))


def resume_command_for_session(session: dict) -> str:
    cid = str(session.get("id") or "")
    if not re.fullmatch(r"(?:(?:codex|claude):)?[A-Za-z0-9_][A-Za-z0-9_.-]*", cid):
        return ""
    info = client_info(session)
    if info["key"] == "codex":
        raw_id = cid.split(":", 1)[1] if cid.startswith("codex:") else cid
        return f"codex resume {raw_id}"
    if info["key"] == "claude":
        raw_id = cid.split(":", 1)[1] if cid.startswith("claude:") else cid
        return f"claude --resume {raw_id}"
    return f"agy --conversation {cid}"


def copy_to_clipboard(text: str) -> bool:
    """Cross-platform clipboard helper for macOS, Windows, and Linux."""
    if not text:
        return False
    if sys.platform == "darwin":
        cmds = [["pbcopy"]]
    elif os.name == "nt":
        cmds = [["clip"]]
    else:
        cmds = [
            ["xclip", "-selection", "clipboard"],
            ["xsel", "--clipboard", "--input"],
            ["wl-copy"],
        ]
    for cmd in cmds:
        if shutil.which(cmd[0]):
            try:
                proc = subprocess.run(
                    cmd,
                    input=text,
                    text=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2,
                )
                if proc.returncode == 0:
                    return True
            except Exception:
                pass
    return False


def open_path_or_url(target: str) -> bool:
    """Cross-platform file/URL opener for macOS, Windows, and Linux."""
    t = (target or "").strip()
    if not t:
        return False
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", t], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        if os.name == "nt":
            os.startfile(t)  # type: ignore[attr-defined]
            return True
        opener = shutil.which("xdg-open") or shutil.which("code")
        if opener:
            subprocess.Popen([opener, t], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
    except Exception:
        pass
    return False


class SessionTitleEnricher:
    """Read-only, in-memory cached enricher for Antigravity & Codex session titles."""

    def __init__(self, ls_ttl: float = 15.0, codex_index_path: Path = None):
        self.ls_ttl = ls_ttl
        self.codex_index_path = codex_index_path
        self._ls_titles = {}
        self._ls_ts = 0.0
        self._codex_titles = {}
        self._codex_mtime = -1.0
        self._transcript_titles = {}

    def _refresh_ls_titles(self) -> None:
        now = time.time()
        if now - self._ls_ts < self.ls_ttl:
            return
        self._ls_ts = now
        addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
        token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
        if not addr or not token:
            ep = CACHE_DIR / "agy-ls-endpoint.json"
            if ep.exists():
                try:
                    d = json.loads(ep.read_text(encoding="utf-8"))
                    addr = addr or str(d.get("address") or "").strip()
                    token = token or str(d.get("token") or "").strip()
                except Exception:
                    return
        if not addr or not token:
            return
        try:
            req = urllib.request.Request(
                f"http://{addr}/product.v1.ConversationService/ListConversations",
                data=json.dumps({"pageSize": 40, "includeArchived": False}).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Connect-Protocol-Version": "1",
                    "x-antigravity-csrf-token": token,
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=0.8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for conv in data.get("conversations") or []:
                cid = str(conv.get("id") or "")
                ann = conv.get("annotations") or {}
                st = conv.get("state") or {}
                ttl = clean_card_text(ann.get("title") or st.get("summary") or "")
                if cid and ttl:
                    self._ls_titles[cid] = ttl
        except Exception:
            pass

    def refresh_codex_titles(self, index_path: Path = None) -> None:
        codex_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
        idx = index_path or self.codex_index_path or (codex_home / "session_index.jsonl")
        if not idx.exists():
            return
        try:
            mtime = idx.stat().st_mtime
            if mtime == self._codex_mtime:
                return
            self._codex_mtime = mtime
            titles = {}
            for line in idx.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    sid = str(obj.get("id") or "")
                    name = clean_card_text(obj.get("thread_name") or obj.get("title") or "")
                    if sid and name:
                        titles[sid] = name
                except Exception:
                    continue
            self._codex_titles = titles
        except Exception:
            pass

    def _first_transcript_prompt(self, cid: str, brain_root: Path = None) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", cid):
            return ""
        if cid in self._transcript_titles:
            return self._transcript_titles[cid]
        root = brain_root or (Path.home() / ".gemini" / "antigravity" / "brain")
        tr = root / cid / ".system_generated" / "logs" / "transcript.jsonl"
        found = ""
        if tr.exists():
            try:
                with tr.open("r", encoding="utf-8", errors="ignore") as fp:
                    for _ in range(40):
                        line = fp.readline(65536)
                        if not line:
                            break
                        obj = json.loads(line)
                        if obj.get("type") in ("USER_INPUT", "user_input", "user"):
                            txt = clean_card_text(obj.get("content") or obj.get("text") or "")
                            if txt:
                                found = txt[:90]
                                break
            except Exception:
                pass
        self._transcript_titles[cid] = found
        return found

    def enrich(self, sessions: list) -> list:
        """Attach conversationTitle, requestPreview, client info, projectColor, resumeCommand."""
        need_agy = False
        need_codex = False
        for s in sessions:
            if not (s.get("conversationTitle") or s.get("title")):
                info = client_info(s)
                if info["key"] == "codex":
                    need_codex = True
                elif info["key"] == "antigravity" and s.get("id"):
                    need_agy = True

        if need_agy:
            self._refresh_ls_titles()
        if need_codex:
            self.refresh_codex_titles()

        for s in sessions:
            cid = str(s.get("id") or "")
            info = client_info(s)
            if not (s.get("conversationTitle") or s.get("title")):
                if info["key"] == "codex":
                    raw_id = cid.split(":", 1)[1] if cid.startswith("codex:") else cid
                    ttl = self._codex_titles.get(raw_id, "")
                    if ttl:
                        s["conversationTitle"] = ttl
                elif info["key"] == "antigravity" and cid:
                    ttl = self._ls_titles.get(cid) or self._first_transcript_prompt(cid)
                    if ttl:
                        s["conversationTitle"] = ttl
            ttl, prev = session_title_and_preview(s)
            proj = project_short_name(s)
            s["displayTitle"] = ttl
            s["displayPreview"] = prev
            s["clientLabel"] = info["label"]
            s["clientKey"] = info["key"]
            s["projectName"] = proj
            s["projectColor"] = project_color_hex(proj, dark=False)
            s["projectColorDark"] = project_color_hex(proj, dark=True)
            s["resumeCommand"] = resume_command_for_session(s)
        return sessions


class TransitionTracker:
    """Detects genuine state transitions to trigger subtle capsule flashes without false alarms."""

    def __init__(self, flash_seconds: float = 1.8):
        self.flash_seconds = flash_seconds
        self.initialized = False
        self.prev = {}
        self.flash_until = {"running": 0.0, "waiting": 0.0, "unread": 0.0}

    def update(self, sessions: list, now: float = None) -> dict:
        now = time.time() if now is None else now
        cur = {
            str(s.get("id") or ""): (
                str(s.get("status") or ""),
                bool(s.get("unread")),
            )
            for s in sessions
            if s.get("id")
        }
        if not self.initialized:
            self.initialized = True
            self.prev = cur
            return self.active_flashes(now)

        for sid, (st, unread) in cur.items():
            prev_st, prev_unread = self.prev.get(sid, ("", False))
            if unread and not prev_unread:
                self.flash_until["unread"] = now + self.flash_seconds
            if st in ("WAITING_FOR_INPUT", "ATTENTION") and prev_st not in ("WAITING_FOR_INPUT", "ATTENTION"):
                self.flash_until["waiting"] = now + self.flash_seconds
            if st in ("DONE", "ERROR") and prev_st in ("RUNNING", "BG_WAIT", "WAITING_FOR_INPUT"):
                self.flash_until["unread"] = now + self.flash_seconds
            if st in ("RUNNING", "BG_WAIT") and prev_st not in ("RUNNING", "BG_WAIT"):
                self.flash_until["running"] = now + self.flash_seconds

        self.prev = cur
        return self.active_flashes(now)

    def active_flashes(self, now: float = None) -> dict:
        now = time.time() if now is None else now
        return {k: (now < v) for k, v in self.flash_until.items()}


def filter_todos_by_desk(todos: list, meta_by_id: dict, filter_key: str, desk_date: str = "") -> list:
    """Filter todos using Desk metadata (all / today / follow / done)."""
    today_str = desk_date or date.today().strftime("%Y-%m-%d")
    out = []
    for t in todos:
        is_done = t.get("status") == "done"
        if filter_key == "done":
            if is_done:
                out.append(t)
            continue
        if is_done:
            continue
        if filter_key == "all":
            out.append(t)
        elif filter_key == "follow":
            m = meta_by_id.get(t.get("id"))
            if m and m.get("following"):
                out.append(t)
        elif filter_key == "today":
            m = meta_by_id.get(t.get("id"))
            if not m:
                out.append(t)
            else:
                due = str(m.get("due") or "")
                created = str(m.get("created") or "")
                if not due:
                    if created.startswith(today_str) or int(t.get("is_daily") or 0) != 0:
                        out.append(t)
                elif due[:10] <= today_str:
                    out.append(t)
    return out


class DeskBridge:
    """Optional cross-platform bridge to ~/.gemini/config/scripts/clawd_desk.py."""

    def __init__(self, script_path: Path = None):
        self.script_path = Path(script_path) if script_path else (KIT_SCRIPTS_DIR / "clawd_desk.py")
        self.data = {"items": [], "tasks": [], "done": [], "sync": "", "date": "", "path": ""}
        self.meta_by_id = {}
        self.last_refresh = 0.0

    @property
    def available(self) -> bool:
        return self.script_path.exists()

    def _call(self, request: dict, timeout: float = 6.0) -> dict:
        if not self.available:
            return {}
        payload = json.dumps(request, ensure_ascii=False) + "\n"
        cmd = [sys.executable, "-IB"]
        if os.name == "nt":
            cmd.extend(["-X", "utf8"])
        cmd.append(str(self.script_path))
        try:
            proc = subprocess.run(
                cmd,
                input=payload,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=timeout,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                return {}
            parsed = json.loads(proc.stdout)
            if isinstance(parsed, dict):
                self._ingest(parsed)
                return parsed
        except Exception:
            pass
        return {}

    def _ingest(self, parsed: dict) -> None:
        if "tasks" in parsed or "items" in parsed:
            self.data = {
                "items": parsed.get("items") or [],
                "tasks": parsed.get("tasks") or [],
                "done": parsed.get("done") or [],
                "sync": str(parsed.get("sync") or ""),
                "date": str(parsed.get("date") or ""),
                "path": str(parsed.get("path") or ""),
            }
            self.meta_by_id = {
                int(t["id"]): t for t in self.data["tasks"] if isinstance(t, dict) and "id" in t
            }
            self.last_refresh = time.time()

    def refresh(self, force: bool = False, min_interval: float = 12.0) -> dict:
        if not self.available:
            return self.data
        if not force and (time.time() - self.last_refresh) < min_interval:
            return self.data
        self._call({})
        return self.data

    def accept(self, source: str, version: str, title: str = "", level: str = "", due: str = "") -> dict:
        req = {"action": "accept", "source": source, "version": version}
        if title:
            req["title"] = title
        if level:
            req["level"] = level
        if due:
            req["due"] = due
        return self._call(req)

    def ignore(self, source: str, version: str) -> dict:
        return self._call({"action": "ignore", "source": source, "version": version})

    def toggle_follow(self, tid: int) -> dict:
        return self._call({"action": "follow", "id": str(tid)})

    def open_local_page(self) -> str:
        if not self.available:
            return "未安装本地收件箱扩展"
        if not self.data.get("path"):
            self.refresh(force=True)
        p = self.data.get("path") or ""
        if p and Path(p).exists() and open_path_or_url(p):
            return f"已打开 {Path(p).name}"
        return "未找到本地检索页"

    def open_source_url(self, url: str) -> str:
        u = (url or "").strip()
        if not u:
            return "无原文链接"
        if u.startswith(("https://", "http://", "feishu://")) or (
            u.startswith("file://") and u.lower().endswith((".html", ".htm"))
        ):
            if open_path_or_url(u):
                return "已打开原文链接"
        return "无法打开原文链接"
