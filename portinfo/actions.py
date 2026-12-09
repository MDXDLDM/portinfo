"""系统操作：结束进程、打开目录、管理员检测。"""

from __future__ import annotations

import ctypes
import os
import subprocess
import time
from pathlib import Path
from typing import Optional

import psutil

CREATE_NO_WINDOW = 0x08000000
SYSTEM_PIDS = {0, 4}

PROTECTED_NAMES = {
    "system",
    "registry",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "services.exe",
    "lsass.exe",
    "winlogon.exe",
    "fontdrvhost.exe",
    "dwm.exe",
    "sihost.exe",
    "svchost.exe",
    "spoolsv.exe",
    "audiodg.exe",
    "searchindexer.exe",
    "taskhostw.exe",
    "msmpeng.exe",
    "securityhealthservice.exe",
    "nissrv.exe",
    "lsaiso.exe",
}


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def protection_reason(pid: int, name: Optional[str]) -> Optional[str]:
    if pid in SYSTEM_PIDS:
        return "系统进程"
    if pid == os.getpid():
        return "本工具自身"
    if (name or "").lower() in PROTECTED_NAMES:
        return "系统关键进程"
    return None


def kill_process(pid: int, expected_create_time: Optional[float] = None, tree: bool = True) -> dict:
    try:
        proc = psutil.Process(pid)
        created = proc.create_time()
        name = proc.name()
    except psutil.NoSuchProcess:
        return {"ok": True, "message": "进程已不存在"}
    except psutil.AccessDenied:
        return {"ok": False, "message": "没有权限访问该进程（可能需要以管理员身份运行）"}
    except OSError as exc:
        return {"ok": False, "message": f"无法访问进程：{exc}"}

    if expected_create_time is not None and abs(created - expected_create_time) > 0.5:
        return {"ok": False, "message": "进程信息已变化（PID 可能被复用），已取消"}

    reason = protection_reason(pid, name)
    if reason:
        return {"ok": False, "message": f"已拒绝：目标为{reason}"}

    cmd = ["taskkill", "/PID", str(int(pid))]
    if tree:
        cmd.append("/T")
    cmd.append("/F")
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            errors="ignore",
            timeout=15,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "message": f"执行 taskkill 失败：{exc}"}

    deadline = time.time() + 3.0
    while time.time() < deadline:
        if not psutil.pid_exists(pid):
            return {"ok": True, "message": "已结束进程"}
        time.sleep(0.1)

    detail = (result.stderr or result.stdout or "").strip().replace("\r", " ").replace("\n", " ")
    message = detail or f"taskkill 返回码 {result.returncode}，进程仍在运行"
    return {"ok": False, "message": message}


def open_path(path: Optional[str]) -> dict:
    if not path:
        return {"ok": False, "message": "没有可打开的路径"}
    target = Path(path)
    if not target.is_absolute():
        return {"ok": False, "message": "只允许打开绝对路径"}
    if not target.exists():
        return {"ok": False, "message": "路径不存在"}
    try:
        if target.is_file():
            subprocess.Popen(["explorer", f"/select,{target}"], creationflags=CREATE_NO_WINDOW)
        else:
            os.startfile(str(target))  # type: ignore[attr-defined]
        return {"ok": True, "message": "已打开"}
    except OSError as exc:
        return {"ok": False, "message": f"打开失败：{exc}"}
