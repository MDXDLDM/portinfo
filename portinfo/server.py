"""本地 Web API 与静态页面服务。"""

from __future__ import annotations

import json
import os
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import psutil

from . import __version__, actions, store
from .collector import build_snapshot, invalidate

WEB_DIR = Path(__file__).with_name("web")
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
}


class Handler(BaseHTTPRequestHandler):
    server_version = f"PortInfo/{__version__}"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 保持终端安静
        pass

    def handle(self) -> None:
        try:
            super().handle()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            pass  # 浏览器刷新 / 关闭页面时的正常断连

    # ---------- 基础响应 ----------

    def _json(self, data: dict, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _static(self, name: str) -> None:
        target = (WEB_DIR / name).resolve()
        try:
            target.relative_to(WEB_DIR.resolve())
        except ValueError:
            self._json({"ok": False, "error": "not found"}, 404)
            return
        if not target.is_file():
            self._json({"ok": False, "error": "not found"}, 404)
            return
        body = target.read_bytes()
        content_type = CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    # ---------- GET ----------

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/snapshot":
            force = "force" in parse_qs(parsed.query)
            self._json(build_snapshot(force=force))
            return
        if parsed.path in ("/", "/index.html"):
            self._static("index.html")
            return
        if parsed.path in ("/style.css", "/app.js"):
            self._static(parsed.path.lstrip("/"))
            return
        self._json({"ok": False, "error": "not found"}, 404)

    # ---------- POST ----------

    def _guard(self) -> bool:
        if self.headers.get("X-PortInfo") != "1":
            self.close_connection = True  # 未读取请求体，关闭连接避免污染后续请求
            self._json({"ok": False, "error": "缺少本地请求标识"}, 403)
            return False
        origin = self.headers.get("Origin")
        if origin:
            port = self.server.server_address[1]
            allowed = {
                f"http://127.0.0.1:{port}",
                f"http://localhost:{port}",
                f"http://[::1]:{port}",
            }
            if origin not in allowed:
                self.close_connection = True
                self._json({"ok": False, "error": "跨站请求被拒绝"}, 403)
                return False
        if "application/json" not in (self.headers.get("Content-Type") or "").lower():
            self.close_connection = True
            self._json({"ok": False, "error": "需要 JSON 请求体"}, 415)
            return False
        return True

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ValueError("无效的 Content-Length")
        if length <= 0:
            raise ValueError("空请求体")
        if length > 1_000_000:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("JSON 解析失败")
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def do_POST(self) -> None:
        if not self._guard():
            return
        try:
            payload = self._read_json()
        except ValueError as exc:
            self._json({"ok": False, "error": str(exc)}, 400)
            return

        path = urlparse(self.path).path
        try:
            if path == "/api/kill":
                self._handle_kill(payload)
            elif path == "/api/open":
                self._handle_open(payload)
            elif path == "/api/mapping":
                self._handle_mapping(payload)
            else:
                self._json({"ok": False, "error": "not found"}, 404)
        except Exception as exc:  # 兜底，避免服务线程崩溃
            self._json({"ok": False, "error": f"内部错误：{exc}"}, 500)

    def _handle_kill(self, payload: dict) -> None:
        try:
            pid = int(payload.get("pid") or 0)
        except (TypeError, ValueError):
            pid = 0
        if pid <= 0:
            self._json({"ok": False, "error": "无效的 PID"}, 400)
            return
        tree = bool(payload.get("tree", True))
        expected = payload.get("create_time")

        snapshot = build_snapshot(force=True)
        target = next((item for item in snapshot["listeners"] if item["pid"] == pid), None)
        if target is None:
            self._json({"ok": False, "error": "该 PID 当前不是监听进程，已取消"}, 400)
            return
        if expected is not None and target.get("create_time") is not None:
            try:
                if abs(float(expected) - float(target["create_time"])) > 0.5:
                    self._json({"ok": False, "error": "进程信息已变化（PID 可能被复用），已取消"}, 409)
                    return
            except (TypeError, ValueError):
                pass
        if target.get("protected"):
            self._json({"ok": False, "error": f"已拒绝：{target.get('protected_reason') or '受保护进程'}"}, 400)
            return

        result = actions.kill_process(pid, target.get("create_time"), tree=tree)
        invalidate(pid)
        if not result.get("ok"):
            self._json({"ok": False, "error": result.get("message", "结束失败")}, 400)
            return
        deadline = time.time() + 3.0
        while time.time() < deadline and psutil.pid_exists(pid):
            time.sleep(0.1)
        self._json(
            {
                "ok": True,
                "message": result.get("message", "已结束"),
                "port_freed": not psutil.pid_exists(pid),
            }
        )

    def _handle_open(self, payload: dict) -> None:
        result = actions.open_path(payload.get("path"))
        if result.get("ok"):
            self._json(result)
        else:
            self._json({"ok": False, "error": result.get("message", "打开失败")}, 400)

    def _handle_mapping(self, payload: dict) -> None:
        signature = str(payload.get("signature") or "").strip()
        if len(signature) < 8:
            self._json({"ok": False, "error": "无效的进程签名"}, 400)
            return
        root = payload.get("root")
        if root in (None, ""):
            deleted = store.delete(signature)
            self._json({"ok": True, "deleted": deleted})
            return
        root = str(root).strip()
        if not os.path.isabs(root):
            self._json({"ok": False, "error": "请填写绝对路径"}, 400)
            return
        if not os.path.isdir(root):
            self._json({"ok": False, "error": "目录不存在"}, 400)
            return
        try:
            store.put(signature, os.path.normpath(root))
        except OSError as exc:
            self._json({"ok": False, "error": f"保存失败：{exc}"}, 500)
            return
        self._json({"ok": True})


def run_server(port: int = 7801, open_browser: bool = True, host: str = "127.0.0.1") -> None:
    httpd = None
    chosen = port
    for candidate in range(port, port + 10):
        try:
            httpd = ThreadingHTTPServer((host, candidate), Handler)
            chosen = candidate
            break
        except OSError:
            continue
    if httpd is None:
        raise SystemExit(f"无法在 {port}-{port + 9} 之间绑定端口")

    httpd.daemon_threads = True
    url = f"http://{host}:{chosen}/"
    print(f"PortInfo {__version__} 已启动：{url}")
    print("按 Ctrl+C 退出。")
    if not actions.is_admin():
        print("提示：当前不是管理员，部分进程信息不可见，也可能无法结束高权限进程。")

    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出。")
    finally:
        httpd.server_close()
