"""Windows launchers for the per-user HUD and optional 17:00 recap."""
import argparse
import ctypes
import hashlib
import os
from pathlib import Path
import runpy
import subprocess
import sys
import threading
import time

SCRIPTS = Path.home() / ".gemini/config/scripts"
HUD = SCRIPTS / "agy-hud-web"
URL = "http://127.0.0.1:23338/"
TASK_MARKER = Path.home() / ".config/clawd-studio/windows-task"
INBOX_MARKER = TASK_MARKER.with_name("windows-inbox-task")
# A kernel event is scoped to this Windows login and profile. It disappears
# when the process exits, even on a crash. Never stop a process by PID/name.
EVENT = "Local\\ClawdStudio-" + hashlib.sha256(os.fsencode(str(SCRIPTS))).hexdigest()[:24]


def kernel():
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateEventW.restype = api.OpenEventW.restype = ctypes.c_void_p
    return api


def monitor_hud(server):
    """Expose a stop signal only after the managed server successfully binds."""
    api = kernel()
    event = ctypes.c_void_p(api.CreateEventW(None, True, False, EVENT))
    if not event.value:
        raise ctypes.WinError(ctypes.get_last_error())

    def wait():
        try:
            if api.WaitForSingleObject(event, -1) == 0:
                server.shutdown()
        finally:
            api.CloseHandle(event)

    threading.Thread(target=wait, daemon=True).start()


def running(stop=False):
    api = kernel()
    access = 0x0002 if stop else 0x00100000  # EVENT_MODIFY_STATE or SYNCHRONIZE
    event = ctypes.c_void_p(api.OpenEventW(access, False, EVENT))
    if not event.value:
        if ctypes.get_last_error() == 2:  # ERROR_FILE_NOT_FOUND
            return False
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if stop and not api.SetEvent(event):
            raise ctypes.WinError(ctypes.get_last_error())
        return True
    finally:
        api.CloseHandle(event)


def start(no_open):
    if not running():
        log = Path.home() / ".cache/clawd-studio-hud.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("wb") as out:
            proc = subprocess.Popen(
                [sys.executable, "-I", "-X", "utf8", "-u", str(HUD), "--managed", "--no-open"],
                cwd=SCRIPTS, stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        for _ in range(100):
            if running():
                break
            if proc.poll() is not None:
                raise RuntimeError(f"面板启动失败，请检查端口 23338 和日志 {log}")
            time.sleep(0.1)
        else:
            raise RuntimeError(f"等待面板启动超时，请检查 {log}")
    print("Clawd Studio HUD", URL)
    if not no_open:
        runpy.run_path(str(HUD))["open_compact_window"](URL)


def stop():
    if running(stop=True):
        for _ in range(100):
            if not running():
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("等待面板关闭超时")
    print("Clawd Studio HUD 已停止")


def schedule(enable, *, inbox=False):
    """Register a limited, interactive task. Never replace another user's job."""
    script = r"""
$ErrorActionPreference = 'Stop'
$user = [Security.Principal.WindowsIdentity]::GetCurrent()
$inbox = $env:CLAWD_JOB -eq 'inbox'
$name = if ($inbox) { 'Clawd Studio Feishu Inbox ' } else { 'Clawd Studio Daily Recap ' }
$name += $user.User.Value
$jobs = @(Get-ScheduledTask -TaskPath '\' | Where-Object { $_.TaskName -eq $name })
$argsLine = '-I -X utf8 "' + $env:CLAWD_SCRIPT + '" '
$argsLine += if ($inbox) { 'run --scheduled' } else { '--skip-if-exists' }
if ($jobs.Count -gt 0 -and ($jobs[0].Actions.Count -ne 1 -or $jobs[0].Actions[0].Arguments -ne $argsLine)) {
    throw 'An unrelated scheduled task uses this name.'
}
if ($env:CLAWD_ENABLE -eq '1') {
    $action = New-ScheduledTaskAction -Execute $env:CLAWD_PYTHON -Argument $argsLine -WorkingDirectory $env:CLAWD_DIR
    if ($inbox) {
        $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
    } else {
        $trigger = New-ScheduledTaskTrigger -Daily -At '17:00'
    }
    $principal = New-ScheduledTaskPrincipal -UserId $user.Name -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 35)
    Register-ScheduledTask -TaskName $name -TaskPath '\' -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
} elseif ($jobs.Count -gt 0) {
    Unregister-ScheduledTask -TaskName $name -TaskPath '\' -Confirm:$false
}
"""
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    python = Path(sys.executable).with_name("pythonw.exe")
    target = SCRIPTS / ("inbox/assistant.py" if inbox else "clawd-daily-recap")
    env = dict(os.environ, CLAWD_SCRIPT=str(target), CLAWD_DIR=str(SCRIPTS),
               CLAWD_JOB="inbox" if inbox else "daily",
               CLAWD_PYTHON=str(python if python.exists() else sys.executable),
               CLAWD_ENABLE="1" if enable else "0")
    subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script],
                   env=env, check=True, timeout=45)
    marker = INBOX_MARKER if inbox else TASK_MARKER
    if enable:
        marker.touch()
    else:
        marker.unlink(missing_ok=True)
    print(("飞书直接提及检查" if inbox else "17:00 日报") + ("计划已启用" if enable else "计划已取消"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "stop"])
    parser.add_argument("--all", action="store_true", help="同时启用或取消 17:00 日报计划")
    parser.add_argument("--no-open", action="store_true", help="不弹出面板窗口")
    args = parser.parse_args()
    try:
        if args.action == "start":
            start(args.no_open)
        else:
            stop()
        if args.all:
            schedule(args.action == "start")
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
