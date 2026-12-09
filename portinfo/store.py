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


def data_dir() -> Path:
    override = os.environ.get("PORTINFO_DATA_DIR")
    if override:
        return Path(override)
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / "portinfo"


def _file() -> Path:
    return data_dir() / "mappings.json"


def _load_unlocked() -> dict[str, Any]:
    path = _file()
    if not path.exists():
        return {"version": 1, "mappings": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("bad format")
        if not isinstance(data.get("mappings"), dict):
            data["mappings"] = {}
        return data
    except (OSError, ValueError):
        return {"version": 1, "mappings": {}}


def _save_unlocked(data: dict[str, Any]) -> None:
    directory = data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    target = _file()
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)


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
