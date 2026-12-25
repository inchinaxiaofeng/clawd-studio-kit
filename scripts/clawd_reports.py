"""Read the existing daily archive. Never serve arbitrary paths from the user's directory."""
import json
import os
import re
import stat
from datetime import date
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ASSETS = Path(__file__).resolve().parent / "reports"
TYPES = {"index.html": "text/html", "app.js": "text/javascript", "style.css": "text/css"}
NAME = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})\.(html|md)")
SESSION = re.compile(r"(Codex|Antigravity) \| (.+) \| ([0-2]\d:\d\d)-([0-2]\d:\d\d) \((\d+) 条记录\)")


class Digest(HTMLParser):
    """Extract optional cards emitted by clawd-daily-recap, never executable markup."""
    groups = {"out-card": "outputs", "kpi-card": "highlights", "next-row": "notes"}
    fields = {"kpi-val", "kpi-lbl", "kpi-proj", "ws-chip", "src-chip", "time-chip",
              "out-title", "out-summary", "next-task", "next-act", "prio-tag", "metric-row", "date-pill"}
    void = set("area base br col embed hr img input link meta param source track wbr".split())

    def __init__(self):
        super().__init__()
        self.stack = []
        self.text = []
        self.data = dict(outputs=[], highlights=[], notes=[], sessions=[])

    def handle_starttag(self, tag, attrs):
        if tag in self.void:
            return
        classes = (dict(attrs).get("class") or "").split()
        group = next((self.groups[c] for c in classes if c in self.groups), None)
        card = self.stack[-1][1] if self.stack else self.data
        if group:
            card = {}
            self.data[group].append(card)
        field = next((c for c in classes if c in self.fields), None)
        if tag in ("h1", "title"):
            field = tag
        self.stack.append((tag, card, field, len(self.text)))

    def handle_data(self, data):
        if data.strip() and (not self.stack or self.stack[-1][0] not in ("script", "style")):
            self.text.append(data.strip())

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1][0] != tag:
            return
        _, card, field, start = self.stack.pop()
        if not field:
            return
        value = " ".join(self.text[start:])
        if field == "title":
            match = SESSION.fullmatch(value)
            if match:
                self.data["sessions"].append(match.groups())
        else:
            if card is not self.data or field in ("h1", "date-pill"):
                card.setdefault(field, value)


def archive(root):
    days = {}
    if root.is_dir():
        for path in root.iterdir():
            match = NAME.fullmatch(path.name)
            if not match:
                continue
            day, ext = match.groups()
            try:
                date.fromisoformat(day)
                info = path.lstat()
            except (ValueError, OSError):
                continue
            if stat.S_ISREG(info.st_mode) and info.st_size:
                days.setdefault(day, {})[ext] = (path, info.st_mtime_ns, info.st_ino)
    return days


def read(path):
    # Windows lacks O_NOFOLLOW. Verify the opened handle still identifies
    # the regular file we inspected before reading any of its contents.
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise FileNotFoundError
    flags = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with open(path, "rb", opener=lambda p, mode: os.open(p, mode | flags)) as f:
        if not os.path.samestat(before, os.fstat(f.fileno())):
            raise FileNotFoundError
        return f.read()


@lru_cache(maxsize=64)
def parse_file(path, stamp, inode):
    text = read(path).decode("utf-8", errors="replace")
    if path.suffix == ".md":
        return {"markdown": text}, text
    parser = Digest()
    try:
        parser.feed(text)
        parser.close()
    except (ValueError, AssertionError):
        pass  # Independently styled or incomplete reports still have an original view.
    return parser.data, " ".join(parser.text)


@lru_cache(maxsize=2048)
def headline(path, stamp, inode):
    return parse_file(path, stamp, inode)[0].get("h1") or "每日复盘"


def catalog(days, query):
    entries = []
    for day, files in sorted(days.items(), reverse=True):
        title = headline(*files["html"]) if "html" in files else "工作记录"
        snippet = ""
        if query:
            for body in [day, title] + [parse_file(*f)[1] for f in files.values()]:
                match = re.search(re.escape(query), body, re.I)
                if match:
                    snippet = body[max(0, match.start()-24):match.end()+48]
                    break
            if not snippet:
                continue
        entries.append(dict(day=day, title=title, formats=sorted(files), snippet=snippet))
    return {"today": date.today().isoformat(), "reports": entries}


def serve(handler, root):
    port = handler.server.server_port
    local_host = handler.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")
    cross_site = handler.headers.get("Sec-Fetch-Site") == "cross-site"
    if not local_host or (cross_site and handler.headers.get("Sec-Fetch-Mode") != "navigate"):
        handler.send_error(403)
        return

    def send(body, mime="application/json", *, original=False, download=None):
        if mime == "application/json":
            body = json.dumps(body, ensure_ascii=False).encode()
        handler.send_response(200)
        handler.send_header("Content-Type", mime + "; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Referrer-Policy", "no-referrer")
        handler.send_header("X-Content-Type-Options", "nosniff")
        policy = ("default-src 'none'; sandbox; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'self'"
                  if original else "default-src 'self'; style-src 'self' 'unsafe-inline'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'")
        handler.send_header("Content-Security-Policy", policy)
        if download:
            handler.send_header("Content-Disposition", f'attachment; filename="{download}"')
        handler.end_headers()
        handler.wfile.write(body)

    url = urlsplit(handler.path)
    if url.path in ("/reports", "/reports/"):
        return send((ASSETS / "index.html").read_bytes(), TYPES["index.html"])
    name = url.path.removeprefix("/reports/")
    if name in TYPES:
        return send((ASSETS / name).read_bytes(), TYPES[name])
    try:
        days = archive(root)
        if url.path == "/api/reports":
            query = parse_qs(url.query).get("q", [""])[0].strip()[:160]
            return send(catalog(days, query))
        if url.path.startswith("/api/reports/"):
            day = url.path[len("/api/reports/"):]
            if day in days:
                detail = {"day": day}
                for file in days[day].values():
                    detail.update(parse_file(*file)[0])
                return send(detail)
        match = NAME.fullmatch(name)
        if match and match[2] in days.get(match[1], {}):
            raw = read(days[match[1]][match[2]][0])
            if match[2] == "md":
                return send(raw, "text/plain", download=name)
            return send(raw, "text/html", original=True)
    except OSError:
        handler.send_error(503, "Archive unavailable")
        return
    handler.send_error(404)
