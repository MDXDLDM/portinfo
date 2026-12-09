"""端口 / 进程快照采集。"""

from __future__ import annotations

import os
import socket
import threading
import time
from dataclasses import dataclass
from typing import Any, Optional

import psutil

from . import __version__, actions
from .resolver import resolve_listener


@dataclass
class ProcInfo:
    pid: int
    name: str
    exe: Optional[str]
    cmdline: Optional[list[str]]
    cwd: Optional[str]
    ppid: Optional[int]
    create_time: Optional[float]


_proc_cache: dict[int, tuple[Optional[float], ProcInfo, float]] = {}
_name_cache: dict[int, Optional[str]] = {}
_ancestry_cache: dict[int, tuple[Optional[float], list[dict[str, Any]]]] = {}
_snapshot_cache: Optional[tuple[float, dict[str, Any]]] = None
_lock = threading.RLock()

_SNAPSHOT_TTL = 0.8
# 权限受限进程的 create_time 会回退到较慢的系统级查询，缓存一段时间再校验，
# 避免每 2 秒轮询都重复付出这个开销。PID 复用由 kill 前的 create_time 复核兜底。
_PROC_VALIDATE_TTL = 30.0


def _safe(getter, default=None):
    try:
        return getter()
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
        return default


def invalidate(pid: Optional[int] = None) -> None:
    global _snapshot_cache
    with _lock:
        _snapshot_cache = None
        if pid is None:
            _proc_cache.clear()
            _name_cache.clear()
            _ancestry_cache.clear()
        else:
            _proc_cache.pop(pid, None)
            _name_cache.pop(pid, None)
            _ancestry_cache.pop(pid, None)


def _name_of(pid: int) -> Optional[str]:
    if pid == 0:
        return "Idle"
    if pid == 4:
        return "System"
    with _lock:
        if pid in _name_cache:
            return _name_cache[pid]
    name: Optional[str]
    try:
        name = psutil.Process(pid).name()
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
        name = None
    with _lock:
        _name_cache[pid] = name
    return name


def get_proc(pid: int) -> ProcInfo:
    now = time.time()
    with _lock:
        cached = _proc_cache.get(pid)
        if cached is not None and now - cached[2] < _PROC_VALIDATE_TTL:
            return cached[1]

    try:
        process = psutil.Process(pid)
        created = _safe(process.create_time)
    except psutil.NoSuchProcess:
        return ProcInfo(pid, f"PID {pid}", None, None, None, None, None)
    except psutil.AccessDenied:
        return ProcInfo(pid, _name_of(pid) or f"PID {pid}", None, None, None, None, None)

    with _lock:
        cached = _proc_cache.get(pid)
        if cached and cached[0] == created:
            _proc_cache[pid] = (cached[0], cached[1], now)
            return cached[1]

    info = ProcInfo(
        pid=pid,
        name=_safe(process.name, "") or "",
        exe=_safe(process.exe),
        cmdline=_safe(process.cmdline) or None,
        cwd=_safe(process.cwd),
        ppid=_safe(process.ppid),
        create_time=created,
    )
    with _lock:
        _proc_cache[pid] = (created, info, now)
        if info.name:
            _name_cache[pid] = info.name
        if len(_proc_cache) > 800:
            try:
                alive = set(psutil.pids())
                for key in list(_proc_cache):
                    if key not in alive:
                        _proc_cache.pop(key, None)
            except OSError:
                pass
    return info


def get_ancestry(info: ProcInfo) -> list[dict[str, Any]]:
    with _lock:
        cached = _ancestry_cache.get(info.pid)
        if cached and cached[0] == info.create_time:
            return cached[1]

    chain: list[dict[str, Any]] = []
    seen = {info.pid}
    current = info.ppid
    while current and current not in seen and len(chain) < 8:
        seen.add(current)
        chain.append({"pid": current, "name": _name_of(current) or f"PID {current}"})
        if current in (0, 4):
            break
        try:
            current = psutil.Process(current).ppid()
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
            break

    with _lock:
        _ancestry_cache[info.pid] = (info.create_time, chain)
    return chain


def _addresses(values: set[str]) -> list[str]:
    return sorted(values, key=lambda ip: (1 if ":" in ip else 0, ip))


def _collect_listeners() -> tuple[dict[tuple[int, int], set[str]], Optional[str]]:
    try:
        connections = psutil.net_connections(kind="inet")
    except (psutil.AccessDenied, OSError) as exc:
        return {}, str(exc)

    grouped: dict[tuple[int, int], set[str]] = {}
    for connection in connections:
        try:
            if connection.pid is None or connection.type != socket.SOCK_STREAM:
                continue
            if connection.status != psutil.CONN_LISTEN or not connection.laddr:
                continue
            port = int(connection.laddr.port)
            if port <= 0:
                continue
            grouped.setdefault((port, int(connection.pid)), set()).add(str(connection.laddr.ip))
        except (AttributeError, TypeError, ValueError):
            continue
    return grouped, None


def build_snapshot(force: bool = False) -> dict[str, Any]:
    global _snapshot_cache
    now = time.time()
    with _lock:
        if not force and _snapshot_cache and now - _snapshot_cache[0] < _SNAPSHOT_TTL:
            return _snapshot_cache[1]

    grouped, error = _collect_listeners()
    infos = {pid: get_proc(pid) for _, pid in grouped}

    listeners: list[dict[str, Any]] = []
    for (port, pid), addresses in sorted(grouped.items(), key=lambda item: (item[0][0], item[0][1])):
        info = infos[pid]
        ancestry = get_ancestry(info)
        resolved = resolve_listener(info, port, "TCP", ancestry)
        protection = actions.protection_reason(pid, info.name)
        listeners.append(
            {
                "key": f"TCP:{port}:{pid}",
                "port": port,
                "proto": "TCP",
                "addresses": _addresses(addresses),
                "pid": pid,
                "process_name": info.name or f"PID {pid}",
                "exe": info.exe,
                "cmdline": info.cmdline,
                "cwd": info.cwd,
                "ppid": info.ppid,
                "parent_name": ancestry[0]["name"] if ancestry else None,
                "create_time": info.create_time,
                "ancestry": ancestry,
                "protected": protection is not None,
                "protected_reason": protection,
                **resolved,
            }
        )

    category_rank = {"dev": 0, "database": 1, "other": 2, "system": 3}
    listeners.sort(key=lambda item: (category_rank.get(item["category"], 9), item["port"], item["pid"]))

    admin = actions.is_admin()
    warnings: list[str] = []
    if error:
        warnings.append(f"读取端口表失败：{error}")
    if not admin:
        warnings.append("非管理员运行：部分进程的命令行 / 工作目录不可见，也可能无法结束高权限进程。")
    if not listeners:
        warnings.append("未发现 TCP 监听端口。")

    snapshot = {
        "ok": True,
        "version": __version__,
        "generated_at": time.time(),
        "is_admin": admin,
        "server_pid": os.getpid(),
        "counts": {
            "listeners": len(listeners),
            "processes": len({item["pid"] for item in listeners}),
            "dev": sum(1 for item in listeners if item["category"] == "dev"),
            "database": sum(1 for item in listeners if item["category"] == "database"),
            "system": sum(1 for item in listeners if item["category"] == "system"),
            "unknown": sum(1 for item in listeners if not item["project_root"]),
        },
        "warnings": warnings,
        "listeners": listeners,
    }
    with _lock:
        _snapshot_cache = (now, snapshot)
    return snapshot
