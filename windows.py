"""Install or remove Clawd Studio for the current Windows user."""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

SOURCE = Path(__file__).resolve().parent / "scripts"
sys.path.insert(0, str(SOURCE))
import clawd_windows as service

HOME = Path.home()
CONFIG = HOME / ".config/clawd-studio"
MANIFEST = CONFIG / "windows-install.json"
SCRIPTS = service.SCRIPTS
BIN = HOME / ".local/share/clawd-studio/bin"
AGY = HOME / ".gemini/config/hooks.json"
CODEX = Path(os.environ.get("CODEX_HOME") or HOME / ".codex").expanduser().resolve() / "hooks.json"
EVENTS = ("SessionStart", "UserPromptSubmit", "PostToolUse", "Stop", "Interrupt", "SessionEnd")
COMMANDS = {
    "todo": ("todo", ""),
    "agy-board": ("agy-board", ""),
    "agy-hud": ("agy-hud-web", ""),
    "agy-start": ("clawd_windows.py", "start"),
    "agy-stop": ("clawd_windows.py", "stop"),
    "clawd-daily-recap": ("clawd-daily-recap", ""),
}
FILES = ("todo", "agy-board", "agy-hud-web", "clawd-daily-recap", "session-tracker.py",
         "clawd_daily_db.py", "clawd_sessions.py", "clawd_reports.py", "clawd_windows.py",
         "reports/app.js", "reports/style.css", "reports/index.html")


def read_json(path):
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise ValueError(f"JSON 格式有误，保留原文件 {path}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"应为 JSON 对象，保留原文件 {path}")
    return data


def write_file(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError(f"拒绝覆盖符号链接 {path}")
    if path.exists() and path.read_bytes() == content:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(content)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def write_json(path, obj):
    write_file(path, (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def agy_hooks(command):
    # cmd /c without an enclosing pair of quotes strips the first and
    # last quotes when the very first token is a quoted executable.
    if command.startswith('"'):
        command = "call " + command
    handler = {"type": "command", "command": command, "timeout": 5}
    return {
        "SessionStart": [handler], "PreInvocation": [handler],
        "PostToolUse": [{"matcher": "*", "hooks": [handler]}], "Stop": [handler],
    }


def codex_group(command, event, *, legacy=False):
    handler = {"type": "command", "command": command + " --source codex", "timeout": 5}
    if not legacy:
        handler["statusMessage"] = "Clawd Studio · session-tracker.py"
        if event in ("SessionEnd", "Interrupt"):
            handler["timeout"] = 3
    return {"hooks": [handler]}


def hook_updates(previous, command):
    """Replace only our own groups. Invalid files abort before installation."""
    changes = {}
    agy = read_json(AGY)
    key = "clawd-studio"
    if key in agy and (not previous or agy[key] != agy_hooks(previous)):
        raise ValueError(f"请先检查自定义的 {key} Hook，保留原文件 {AGY}")
    if command:
        agy[key] = agy_hooks(command)
        changes[AGY] = agy
    elif agy.pop(key, None) is not None:
        changes[AGY] = agy

    if CODEX.parent.is_dir():
        data = read_json(CODEX)
        hooks = data.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            raise ValueError(f"请检查 hooks 对象 {CODEX}")
        changed = False
        for event in EVENTS:
            groups = hooks.get(event, [])
            if not isinstance(groups, list):
                raise ValueError(f"请检查 {event} 列表 {CODEX}")
            updated = groups.copy()
            if previous:
                owned = (codex_group(previous, event), codex_group(previous, event, legacy=True))
                updated = [group for group in updated if group not in owned]
            if command and codex_group(command, event) not in updated:
                updated.append(codex_group(command, event))
            if updated != groups:
                if updated:
                    hooks[event] = updated
                else:
                    hooks.pop(event)
                changed = True
        if changed or command:
            changes[CODEX] = data
    return changes


def update_path(add):
    """Preserve the raw registry value, including unexpanded %variables%."""
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                        winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            value, kind = "", winreg.REG_EXPAND_SZ
        entries = value.split(";") if value else []
        if add:
            if any(Path(os.path.expandvars(part.strip('"'))) == BIN for part in entries):
                return False
            entries.append(str(BIN))
        elif str(BIN) in entries:
            entries.remove(str(BIN))
        else:
            return False
        winreg.SetValueEx(key, "Path", 0, kind, ";".join(entries))
    # WM_SETTINGCHANGE lets Explorer pass the updated Path to new terminals.
    ctypes.windll.user32.SendMessageTimeoutW(0xffff, 0x001a, 0, "Environment", 2, 2500, None)
    return True


def launcher(script, action):
    # Keep the profile name out of batch-file source, even with a non-ASCII user name.
    exe = str(sys.executable).replace("%", "%%")
    if Path(sys.executable).is_relative_to(HOME):
        exe = "%USERPROFILE%\\" + str(Path(sys.executable).relative_to(HOME)).replace("%", "%%")
    target = r"%USERPROFILE%\.gemini\config\scripts" + "\\" + script
    text = f'@echo off\r\nsetlocal DisableDelayedExpansion\r\n"{exe}" -I -X utf8 "{target}" {action} %*\r\n'
    return text.encode("oem")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def destinations():
    return {**{name: SCRIPTS / name for name in FILES},
            **{name + ".cmd": BIN / (name + ".cmd") for name in COMMANDS}}


def install(args):
    prior = read_json(MANIFEST)
    config = read_json(CONFIG / "config.json")
    default = os.environ.get("CLAWD_DAILY_DIR") or str(HOME / "clawd-daily")
    daily = Path(config.get("daily_dir") or default).expanduser().resolve()
    config["daily_dir"] = str(daily)
    # Both clients pass the JSON payload on stdin. Don't rely on PATH or .py associations.
    exe = sys.executable
    if not re.fullmatch(r"[\w:\\./-]+", exe):
        exe = f'"{exe}"'
    command = f'{exe} -I -X utf8 "{SCRIPTS / "session-tracker.py"}"'
    hooks = hook_updates(prior.get("command"), command)
    files = {name: (SOURCE / name).read_bytes() for name in FILES}
    files.update({name + ".cmd": launcher(*spec) for name, spec in COMMANDS.items()})
    paths = destinations()
    for key, path in paths.items():
        if path.is_symlink() or (path.exists() and path.read_bytes() != files[key]
                                 and digest(path.read_bytes()) != prior.get("files", {}).get(key)):
            raise ValueError(f"已有非本安装器管理或被修改的文件，保留原文件 {path}")

    daily.mkdir(parents=True, exist_ok=True)
    for key, path in paths.items():
        write_file(path, files[key])
    write_json(CONFIG / "config.json", config)
    for path, data in hooks.items():
        write_json(path, data)
    manifest = {"command": command, "files": {key: digest(data) for key, data in files.items()},
                "path_added": prior.get("path_added", False)}
    write_json(MANIFEST, manifest)
    if not args.no_path and update_path(True):
        manifest["path_added"] = True
        write_json(MANIFEST, manifest)
    print("命令目录", BIN)
    print("日报目录", daily)
    if CODEX in hooks:
        print("请在 Codex 设置的 Hooks 页或 CLI 的 /hooks 中审核 6 条用户级 Python 命令。")
        print('核对命令末尾为 session-tracker.py" --source codex，来源为', CODEX)
    if args.schedule:
        service.schedule(True)
    print(f'安装完成。新终端运行 agy-start，或在 PowerShell 运行 & "{BIN / "agy-start.cmd"}"')


def uninstall():
    prior = read_json(MANIFEST)
    if not prior:
        print("未找到 Windows 安装记录。")
        return
    hooks = hook_updates(prior["command"], None)
    service.stop()
    if service.TASK_MARKER.exists():
        service.schedule(False)
    for path, data in hooks.items():
        write_json(path, data)
    if prior.get("path_added"):
        update_path(False)
    for key, path in destinations().items():
        if not path.exists():
            continue
        if not path.is_symlink() and digest(path.read_bytes()) == prior["files"].get(key):
            path.unlink()
        else:
            print("保留已修改的文件", path)
    MANIFEST.unlink()
    print("已卸载。待办数据库、日报、用户设置和缓存均已保留。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    setup = actions.add_parser("install")
    setup.add_argument("--no-path", action="store_true", help="不修改用户 PATH")
    setup.add_argument("--schedule", action="store_true", help="每天 17:00 将当天会话片段和待办交给 Codex 生成日报")
    actions.add_parser("uninstall")
    args = parser.parse_args()
    if sys.platform != "win32" or sys.version_info < (3, 10):
        parser.error("请在 Windows 使用 Python 3.10 或更新版本。")
    try:
        if args.action == "install":
            install(args)
        else:
            uninstall()
    except (OSError, ValueError, subprocess.SubprocessError, RuntimeError) as exc:
        sys.exit(str(exc))
