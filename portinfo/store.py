"""手动关联映射的持久化。

默认位置：%APPDATA%\\portinfo\\mappings.json
可用环境变量 PORTINFO_DATA_DIR 覆盖（便于测试）。
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

_lock = threading.RLock()

# 内存缓存：避免每次查询都读取并解析 mappings.json。
# 以 (路径, mtime_ns, size) 作为失效依据，文件被外部修改后会自动重新加载。
_cache_key: Optional[tuple[str, int, int]] = None
_cache_data: Optional[dict[str, Any]] = None
_last_check = 0.0
# 限制磁盘校验频率：快照构建时每个监听项都会查询一次映射
_CHECK_INTERVAL = 1.0


def data_dir() -> Path:
    override = os.environ.get("PORTINFO_DATA_DIR")
    if override:
        return Path(override)
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / "portinfo"


def _file() -> Path:
    return data_dir() / "mappings.json"


def _empty() -> dict[str, Any]:
    return {"version": 1, "mappings": {}}


def _load_unlocked() -> dict[str, Any]:
    global _cache_key, _cache_data, _last_check
    path = _file()
    now = time.monotonic()
    if _cache_data is not None and now - _last_check < _CHECK_INTERVAL:
        return _cache_data
    try:
        stat = path.stat()
    except OSError:
        _cache_key = None
        _cache_data = _empty()
        _last_check = now
        return _cache_data
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if _cache_data is not None and _cache_key == key:
        _last_check = now
        return _cache_data
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("bad format")
        if not isinstance(data.get("mappings"), dict):
            data["mappings"] = {}
    except (OSError, ValueError):
        data = _empty()
    _cache_key = key
    _cache_data = data
    _last_check = now
    return data


def _save_unlocked(data: dict[str, Any]) -> None:
    global _cache_key, _cache_data, _last_check
    directory = data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    target = _file()
    tmp = target.with_name(target.name + ".tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    except OSError:
        # 写入失败时丢弃缓存，下一次读取以磁盘内容为准
        _cache_key = None
        _cache_data = None
        _last_check = 0.0
        raise
    try:
        stat = target.stat()
    except OSError:
        _cache_key = None
        _cache_data = None
        _last_check = 0.0
        return
    _cache_key = (str(target), stat.st_mtime_ns, stat.st_size)
    _cache_data = data
    _last_check = time.monotonic()


def get(signature: str) -> Optional[dict[str, Any]]:
    if not signature:
        return None
    with _lock:
        entry = _load_unlocked()["mappings"].get(signature)
        return dict(entry) if isinstance(entry, dict) else None


def put(signature: str, root: str) -> dict[str, Any]:
    with _lock:
        data = _load_unlocked()
        data["mappings"][signature] = {"root": root, "updated_at": time.time()}
        _save_unlocked(data)
        return dict(data["mappings"][signature])


def delete(signature: str) -> bool:
    with _lock:
        data = _load_unlocked()
        if signature not in data["mappings"]:
            return False
        data["mappings"].pop(signature, None)
        _save_unlocked(data)
        return True


def count() -> int:
    with _lock:
        return len(_load_unlocked()["mappings"])
