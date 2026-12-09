"""从进程信息反推项目目录：多路证据 + 打分。"""

from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path
from typing import Any, Optional

from . import store

MANIFEST_FILES = (
    "package.json",
    "pnpm-workspace.yaml",
    "deno.json",
    "bun.lockb",
    "pyproject.toml",
    "requirements.txt",
    "Pipfile",
    "poetry.lock",
    "uv.lock",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
    "Cargo.toml",
    "go.mod",
    "composer.json",
    "Gemfile",
    "mix.exs",
)
MANIFEST_SUFFIXES = (".sln", ".csproj", ".fsproj", ".vbproj")

MARKER_KIND = {
    "package.json": "Node.js",
    "pnpm-workspace.yaml": "Node.js",
    "deno.json": "Deno",
    "bun.lockb": "Bun",
    "pyproject.toml": "Python",
    "requirements.txt": "Python",
    "Pipfile": "Python",
    "poetry.lock": "Python",
    "uv.lock": "Python",
    "pom.xml": "Java",
    "build.gradle": "Java",
    "build.gradle.kts": "Java",
    "settings.gradle": "Java",
    "settings.gradle.kts": "Java",
    "Cargo.toml": "Rust",
    "go.mod": "Go",
    "composer.json": "PHP",
    "Gemfile": "Ruby",
    "mix.exs": "Elixir",
}

LAUNCHERS = {
    "code.exe": "VS Code",
    "code - insiders.exe": "VS Code Insiders",
    "idea64.exe": "IntelliJ IDEA",
    "idea.exe": "IntelliJ IDEA",
    "pycharm64.exe": "PyCharm",
    "pycharm.exe": "PyCharm",
    "webstorm64.exe": "WebStorm",
    "goland64.exe": "GoLand",
    "rider64.exe": "Rider",
    "studio64.exe": "Android Studio",
    "devenv.exe": "Visual Studio",
    "windowsterminal.exe": "Windows Terminal",
    "wt.exe": "Windows Terminal",
    "powershell.exe": "PowerShell",
    "pwsh.exe": "PowerShell",
    "cmd.exe": "cmd",
    "bash.exe": "Bash",
    "wsl.exe": "WSL",
}

DEV_NAMES = {
    "node.exe",
    "nodejs.exe",
    "java.exe",
    "javaw.exe",
    "python.exe",
    "pythonw.exe",
    "python3.exe",
    "dotnet.exe",
    "go.exe",
    "deno.exe",
    "bun.exe",
    "ruby.exe",
    "php.exe",
    "php-cgi.exe",
    "cargo.exe",
    "air.exe",
    "uvicorn.exe",
    "gunicorn.exe",
    "npm.exe",
    "pnpm.exe",
    "yarn.exe",
    "ng.exe",
    "next.exe",
    "vite.exe",
    "webpack.exe",
    "tsx.exe",
    "nodemon.exe",
    "ts-node.exe",
}

DB_NAMES = {
    "mysqld.exe",
    "postgres.exe",
    "redis-server.exe",
    "mongod.exe",
    "mariadbd.exe",
    "sqlservr.exe",
    "clickhouse-server.exe",
}

SYSTEM_NAMES = {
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

PORT_HINTS = {
    3000: "Next.js / Node",
    3001: "Node",
    4200: "Angular",
    4321: "Astro",
    5000: "Flask / .NET",
    5173: "Vite",
    5174: "Vite",
    5500: "Live Server",
    7860: "Gradio",
    8000: "Django / FastAPI",
    8080: "Web / Tomcat",
    8081: "Web",
    8501: "Streamlit",
    9090: "Web",
    9229: "Node Inspector",
    6379: "Redis",
    3306: "MySQL",
    5432: "PostgreSQL",
    27017: "MongoDB",
}

_NAME_KIND = {
    "node.exe": "Node.js",
    "java.exe": "Java",
    "javaw.exe": "Java",
    "python.exe": "Python",
    "pythonw.exe": "Python",
    "python3.exe": "Python",
    "dotnet.exe": ".NET",
    "go.exe": "Go",
    "deno.exe": "Deno",
    "bun.exe": "Bun",
    "ruby.exe": "Ruby",
    "php.exe": "PHP",
    "cargo.exe": "Rust",
}

_MARKER_CACHE: dict[str, tuple[float, Optional[str]]] = {}
_PROJECT_CACHE: dict[str, tuple[float, tuple[Optional[str], Optional[str], Optional[str]]]] = {}
_CACHE_TTL = 60.0
_CACHE_LIMIT = 512


def _cache_put(cache: dict[str, Any], key: str, value: Any) -> None:
    """写入缓存；超过上限时淘汰最旧的一批条目，避免长期运行后无限增长。"""
    if len(cache) >= _CACHE_LIMIT:
        for stale in list(cache)[: _CACHE_LIMIT // 4]:
            cache.pop(stale, None)
    cache[key] = value


def _manifest_at(directory: Path) -> Optional[str]:
    key = str(directory).lower()
    now = time.time()
    cached = _MARKER_CACHE.get(key)
    if cached and now - cached[0] < _CACHE_TTL:
        return cached[1]
    marker: Optional[str] = None
    try:
        for name in MANIFEST_FILES:
            if (directory / name).exists():
                marker = name
                break
        if marker is None:
            with os.scandir(str(directory)) as entries:
                for entry in entries:
                    if entry.is_file() and entry.name.lower().endswith(MANIFEST_SUFFIXES):
                        marker = entry.name
                        break
    except OSError:
        pass
    _cache_put(_MARKER_CACHE, key, (now, marker))
    return marker


def _is_forbidden(path: Path) -> bool:
    text = str(path).lower().rstrip("\\/")
    if re.fullmatch(r"[a-z]:", text):
        return True
    if text in {"c:\\windows", "c:\\program files", "c:\\program files (x86)", "c:\\programdata"}:
        return True
    if re.search(r"\\windows(\\|$)", text):
        return True
    if re.search(r"\\program files( \(x86\))?(\\|$)", text):
        return True
    if text.startswith("c:\\programdata\\"):
        return True
    if "\\site-packages" in text or "/site-packages" in text:
        return True
    return False


def find_project(start: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """向上查找项目根，返回 (项目根, 仓库根, 标记文件名)。结果按起始路径缓存。"""
    key = start.lower()
    now = time.time()
    cached = _PROJECT_CACHE.get(key)
    if cached and now - cached[0] < _CACHE_TTL:
        return cached[1]
    result = _find_project(start)
    _cache_put(_PROJECT_CACHE, key, (now, result))
    return result


def _find_project(start: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    try:
        path = Path(start)
        if path.is_file():
            path = path.parent
        if not path.exists():
            return None, None, None
    except (OSError, ValueError):
        return None, None, None

    root: Optional[Path] = None
    repo: Optional[Path] = None
    marker: Optional[str] = None
    current = path
    for _ in range(40):
        if _is_forbidden(current):
            break
        if root is None:
            found = _manifest_at(current)
            if found:
                root = current
                marker = found
        if repo is None and (current / ".git").exists():
            repo = current
        if root is not None and repo is not None:
            break
        parent = current.parent
        if parent == current:
            break
        current = parent

    if root is None and repo is not None:
        root = repo
        marker = ".git"
    return (
        str(root) if root else None,
        str(repo) if repo else None,
        marker,
    )


def _abs_path(token: str) -> Optional[str]:
    if not token:
        return None
    text = token.strip().strip('"').strip("'")
    text = os.path.expandvars(text)
    if not text:
        return None
    if re.match(r"^[A-Za-z]:[\\/]", text) or text.startswith("\\\\"):
        try:
            return os.path.normpath(text)
        except ValueError:
            return None
    return None


def _resolve_entry(entry: str, cwd: Optional[str]) -> Optional[str]:
    raw = entry.strip().strip('"').strip("'")
    if not raw or "*" in raw:
        return None
    absolute = _abs_path(raw)
    if absolute:
        return absolute
    if cwd:
        try:
            joined = os.path.normpath(os.path.join(cwd, raw))
        except (OSError, ValueError):
            return None
        if os.path.isabs(joined):
            return joined
    return None


def _cmdline_candidates(info: Any) -> list[dict[str, Any]]:
    command = list(info.cmdline or [])
    if not command:
        return []
    tokens = [t.strip().strip('"').strip("'") for t in command if t and t.strip()]
    cwd = info.cwd
    out: list[dict[str, Any]] = []

    def add(base: Optional[str], score: int, detail: str) -> None:
        if not base:
            return
        root, repo, marker = find_project(base)
        if not root:
            try:
                path = Path(base)
            except (OSError, ValueError):
                return
            if not path.is_dir() or _is_forbidden(path) or path.parent == path:
                return
            root, repo, marker = str(path), None, None
            score -= 20
            detail += "（未找到项目标记）"
        out.append(
            {
                "root": root,
                "repo": repo,
                "marker": marker,
                "score": score,
                "detail": detail,
                "source": "cmdline",
            }
        )

    for index, token in enumerate(tokens):
        low = token.lower()

        if low.startswith("-dmaven.multimoduleprojectdirectory="):
            value = token.split("=", 1)[1]
            add(_resolve_entry(value, cwd), 100, "Maven 多模块根目录参数")
        if low.startswith("-dcatalina.base=") or low.startswith("-dcatalina.home="):
            value = token.split("=", 1)[1]
            add(_resolve_entry(value, cwd), 85, "Tomcat 目录参数")

        for separator in ("\\node_modules\\", "/node_modules/"):
            position = low.find(separator)
            if position > 0:
                add(token[:position], 95, "命令行中的 node_modules 路径")
                break

        if low in ("-cp", "-classpath", "--class-path") and index + 1 < len(tokens):
            for entry in tokens[index + 1].split(";"):
                path = _resolve_entry(entry, cwd)
                if not path:
                    continue
                lower_path = path.lower()
                for suffix in (
                    "\\target\\classes",
                    "\\target\\test-classes",
                    "\\build\\classes",
                    "\\out\\production",
                    "\\out\\test",
                ):
                    position = lower_path.find(suffix)
                    if position > 2:
                        add(path[:position], 92, "Java classpath 指向构建目录")
                        break

        if low == "--project" and index + 1 < len(tokens):
            add(_resolve_entry(tokens[index + 1], cwd), 90, "dotnet --project 参数")

        if low == "-jar" and index + 1 < len(tokens):
            jar = _resolve_entry(tokens[index + 1], cwd)
            if jar:
                add(os.path.dirname(jar), 70, "Java -jar 所在目录")

    for token in tokens:
        path = _resolve_entry(token, cwd)
        if not path:
            continue
        lower_path = path.lower()

        is_dotnet_bin = lower_path.endswith(".dll") and "\\bin\\" in lower_path
        if lower_path.endswith(".exe") and ("\\bin\\debug\\" in lower_path or "\\bin\\release\\" in lower_path):
            is_dotnet_bin = True
        if is_dotnet_bin:
            position = lower_path.find("\\bin\\")
            if position > 2:
                add(path[:position], 85, ".NET 输出文件位于 bin 目录")

        for separator in ("\\target\\debug\\", "\\target\\release\\"):
            position = lower_path.find(separator)
            if position > 2:
                add(path[:position], 85, "Rust target 产物路径")
                break

        if lower_path.endswith(".py"):
            try:
                if os.path.isfile(path):
                    add(os.path.dirname(path), 68, "Python 脚本路径")
            except OSError:
                pass

    return out


def _cwd_candidate(info: Any) -> Optional[dict[str, Any]]:
    cwd = info.cwd
    if not cwd:
        return None
    try:
        path = Path(cwd)
        if not path.is_dir() or _is_forbidden(path) or path.parent == path:
            return None
    except (OSError, ValueError):
        return None
    root, repo, marker = find_project(cwd)
    if not root:
        # 没有项目标记时宁可返回未知，也不要把应用安装目录当成项目
        return None
    return {
        "root": root,
        "repo": repo,
        "marker": marker,
        "score": 88,
        "detail": "进程工作目录",
        "source": "cwd",
    }


def _kind_from_marker(marker: Optional[str]) -> Optional[str]:
    if not marker:
        return None
    if marker.lower().endswith(MANIFEST_SUFFIXES):
        return ".NET"
    return MARKER_KIND.get(marker)


def _kind_from_process(info: Any) -> Optional[str]:
    name = (info.name or "").lower()
    if name in _NAME_KIND:
        return _NAME_KIND[name]
    text = " ".join(info.cmdline or []).lower()
    if "cargo" in text or "\\target\\debug\\" in text or "\\target\\release\\" in text:
        return "Rust"
    if "go-build" in text or "\\go.exe" in text:
        return "Go"
    if "\\node_modules\\" in text:
        return "Node.js"
    return None


def _is_system(info: Any) -> bool:
    if info.pid in (0, 4):
        return True
    if (info.name or "").lower() in SYSTEM_NAMES:
        return True
    if (info.exe or "").lower().startswith("c:\\windows\\"):
        return True
    return False


def _is_database(info: Any) -> bool:
    return (info.name or "").lower() in DB_NAMES


def _is_dev(info: Any, root: Optional[str], framework: Optional[str]) -> bool:
    if (info.name or "").lower() in DEV_NAMES:
        return True
    return framework is not None


def detect_framework(info: Any) -> Optional[str]:
    text = " ".join(info.cmdline or []) + " " + (info.cwd or "") + " " + (info.name or "")
    low = text.lower()

    checks = (
        (r"node_modules[\\/]next[\\/]|next[\\/]dist[\\/]bin|(?:^|\s)next\s+dev\b", "Next.js"),
        (r"node_modules[\\/]vite[\\/]|(?:^|\s)vite(?:\.js)?(?:\s|$)", "Vite"),
        (r"node_modules[\\/]nuxt[\\/]|(?:^|\s)nuxi\b", "Nuxt"),
        (r"node_modules[\\/]astro[\\/]|(?:^|\s)astro\s+dev", "Astro"),
        (r"node_modules[\\/]@remix-run[\\/]|remix\s+(?:dev|run)", "Remix"),
        (r"node_modules[\\/]@sveltejs[\\/]kit[\\/]|svelte-kit", "SvelteKit"),
        (r"node_modules[\\/]@angular[\\/]cli[\\/]|(?:^|\s)ng\s+serve", "Angular"),
        (r"node_modules[\\/]react-scripts[\\/]|react-scripts\s+start", "Create React App"),
        (r"webpack-dev-server|(?:^|\s)webpack\s+serve", "Webpack"),
        (r"node_modules[\\/]parcel[\\/]|(?:^|\s)parcel\s+", "Parcel"),
        (r"spring-boot|org\.springframework\.boot", "Spring Boot"),
        (r"org\.apache\.catalina|(?:^|\s)catalina\b", "Tomcat"),
        (r"io\.quarkus|quarkus", "Quarkus"),
        (r"io\.micronaut|micronaut", "Micronaut"),
        (r"manage\.py\s+runserver|django", "Django"),
        (r"uvicorn", "Uvicorn"),
        (r"gunicorn", "Gunicorn"),
        (r"fastapi", "FastAPI"),
        (r"flask\s+run|flask\.", "Flask"),
        (r"streamlit", "Streamlit"),
        (r"gradio", "Gradio"),
        (r"jupyter", "Jupyter"),
        (r"artisan\s+serve|laravel", "Laravel"),
        (r"rails\s+server|\bpuma\b", "Rails"),
        (r"cargo\s+run|target[\\/]debug[\\/]|target[\\/]release[\\/]", "Rust (Cargo)"),
        (r"go-build|go\s+run|\\air\.exe|(?:^|\s)air\b", "Go (Air)"),
    )
    for pattern, label in checks:
        if re.search(pattern, low):
            return label
    return None


def detect_main_hint(info: Any) -> Optional[str]:
    command = list(info.cmdline or [])
    if not command:
        return None
    text = " ".join(command)
    match = re.search(r"-Dspring\.application\.name=([^\s\"']+)", text, re.I)
    if match:
        return "spring: " + match.group(1)
    for index, token in enumerate(command):
        if token.lower() == "-jar" and index + 1 < len(command):
            return "jar: " + os.path.basename(command[index + 1].strip('"'))
    for index, token in enumerate(command):
        if token.lower() in ("-cp", "-classpath", "--class-path") and index + 1 < len(command):
            for later in command[index + 2 :]:
                if later.startswith("-") or later.startswith("@"):
                    continue
                if re.fullmatch(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+", later):
                    return later
    return None


def detect_launcher(ancestry: list[dict[str, Any]]) -> Optional[str]:
    for item in ancestry or []:
        name = (item.get("name") or "").lower()
        if name in LAUNCHERS:
            return LAUNCHERS[name]
    return None


def make_signature(info: Any) -> str:
    raw = "\x1f".join(
        (
            (info.name or "").lower(),
            " ".join(info.cmdline or []).lower(),
            (info.cwd or "").lower(),
        )
    )
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()


def resolve_listener(info: Any, port: int, proto: str, ancestry: list[dict[str, Any]]) -> dict[str, Any]:
    signature = make_signature(info)
    candidates: list[dict[str, Any]] = []

    manual = store.get(signature)
    if manual:
        manual_root = manual.get("root")
        if manual_root and os.path.isdir(manual_root):
            root, repo, marker = find_project(manual_root)
            candidates.append(
                {
                    "root": root or manual_root,
                    "repo": repo,
                    "marker": marker,
                    "score": 100,
                    "detail": "手动关联的目录",
                    "source": "manual",
                }
            )

    candidates.extend(_cmdline_candidates(info))
    cwd_candidate = _cwd_candidate(info)
    if cwd_candidate:
        candidates.append(cwd_candidate)

    best_by_root: dict[str, dict[str, Any]] = {}
    for candidate in candidates:
        key = candidate["root"].lower()
        existing = best_by_root.get(key)
        if existing is None or candidate["score"] > existing["score"]:
            best_by_root[key] = candidate
    unique = sorted(best_by_root.values(), key=lambda item: item["score"], reverse=True)
    best = unique[0] if unique else None

    root = best["root"] if best else None
    repo = best.get("repo") if best else None
    marker = best.get("marker") if best else None
    if root and not repo:
        _, repo_from_root, _ = find_project(root)
        repo = repo_from_root
    if root and not marker:
        marker = _manifest_at(Path(root))

    confidence = "unknown"
    if best:
        if best["score"] >= 88:
            confidence = "high"
        elif best["score"] >= 60:
            confidence = "medium"
        else:
            confidence = "low"

    framework = detect_framework(info)
    port_hint = PORT_HINTS.get(port)
    main_hint = detect_main_hint(info)
    launcher = detect_launcher(ancestry)
    system = _is_system(info)
    dev = _is_dev(info, root, framework)
    if system:
        category = "system"
    elif _is_database(info):
        category = "database"
    elif dev:
        category = "dev"
    else:
        category = "other"

    evidence = [
        {"source": item["source"], "detail": item["detail"], "score": item["score"]}
        for item in unique[:4]
    ]
    if not framework and port_hint:
        evidence.append(
            {"source": "port", "detail": f"端口 {port} 的常见用途：{port_hint}", "score": 0}
        )

    kind = _kind_from_marker(marker) or _kind_from_process(info)
    project_name = None
    if root:
        project_name = os.path.basename(root.rstrip("\\/")) or root

    return {
        "project_root": root,
        "repo_root": repo,
        "project_name": project_name,
        "project_kind": kind,
        "framework": framework,
        "port_hint": port_hint,
        "main_hint": main_hint,
        "launcher": launcher,
        "confidence": confidence,
        "evidence": evidence,
        "signature": signature,
        "manual": bool(best and best["source"] == "manual"),
        "is_dev": dev,
        "is_system": system,
        "category": category,
    }
