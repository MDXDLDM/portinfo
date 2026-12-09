"""PortInfo 命令行入口：python -m portinfo <command>"""

from __future__ import annotations

import argparse
import json
import sys

from . import __version__, actions
from .collector import build_snapshot, invalidate
from .server import run_server


def _clip(text: str | None, width: int) -> str:
    value = text or ""
    return value if len(value) <= width else value[: max(0, width - 3)] + "..."


def _clip_left(text: str | None, width: int) -> str:
    value = text or ""
    return value if len(value) <= width else "..." + value[-(width - 3) :]


def cmd_list(args) -> int:
    snapshot = build_snapshot(force=True)
    if args.json:
        print(json.dumps(snapshot, ensure_ascii=False, indent=2))
        return 0

    rows = snapshot["listeners"]
    if args.dev:
        rows = [row for row in rows if row["category"] == "dev"]
    elif not args.all:
        rows = [row for row in rows if row["category"] != "system"]

    header = (
        f"{'PORT':<6} {'PID':<7} {'PROCESS':<18} {'PROJECT':<46} "
        f"{'KIND':<10} {'FRAMEWORK':<12} CONF"
    )
    print(header)
    print("-" * 116)
    for row in rows:
        project = _clip_left(row["project_root"] or "-", 46)
        kind = _clip(row["project_kind"] or "-", 10)
        framework = _clip(row["framework"] or row["port_hint"] or "-", 12)
        print(
            f"{row['port']:<6} {row['pid']:<7} {_clip(row['process_name'], 18):<18} "
            f"{project:<46} {kind:<10} {framework:<12} {row['confidence']}"
        )

    counts = snapshot["counts"]
    print()
    print(
        f"共 {counts['listeners']} 个监听 / {counts['processes']} 个进程，"
        f"开发 {counts['dev']}，数据库 {counts['database']}，系统 {counts['system']}。"
    )
    if not snapshot["is_admin"]:
        print("提示：非管理员运行，部分进程的命令行 / 工作目录不可见。")
    return 0


def cmd_explain(args) -> int:
    snapshot = build_snapshot(force=True)
    matches = [row for row in snapshot["listeners"] if row["port"] == args.port]
    if not matches:
        print(f"端口 {args.port} 没有 TCP 监听。")
        return 1

    for item in matches:
        print(f"端口 {item['port']}  PID {item['pid']}  进程 {item['process_name']}")
        print(f"  项目       {item['project_root'] or '未识别'}  [{item['confidence']}]")
        print(f"  仓库根     {item['repo_root'] or '-'}")
        print(f"  类型/框架  {item['project_kind'] or '-'} / {item['framework'] or item['port_hint'] or '-'}")
        print(f"  主入口     {item['main_hint'] or '-'}")
        print(f"  启动来源   {item['launcher'] or '-'}")
        chain = " <- ".join(f"{node['name']}({node['pid']})" for node in item["ancestry"]) or "-"
        print(f"  进程链     {chain}")
        print(f"  监听地址   {', '.join(item['addresses'])}")
        print("  证据链:")
        if item["evidence"]:
            for evidence in item["evidence"]:
                print(
                    f"    [{evidence['score']:>3}] {evidence['source']:<8} "
                    f"{evidence['detail']}"
                )
        else:
            print("    （无）")
        command = " ".join(item["cmdline"]) if item["cmdline"] else "（不可见，可能需要管理员权限）"
        print(f"  命令行     {command}")
        print(f"  工作目录   {item['cwd'] or '-'}")
        print(f"  可执行     {item['exe'] or '-'}")
        print(f"  签名       {item['signature']}")
        print()
    return 0


def cmd_kill(args) -> int:
    snapshot = build_snapshot(force=True)
    matches = [row for row in snapshot["listeners"] if row["port"] == args.port]
    if not matches:
        print(f"端口 {args.port} 没有 TCP 监听。")
        return 1

    pids = sorted({row["pid"] for row in matches})
    if len(pids) > 1 and not args.pid:
        print(f"端口 {args.port} 有多个监听进程，请用 --pid 指定：")
        for row in matches:
            print(f"  PID {row['pid']}  {row['process_name']}  项目 {row['project_root'] or '未识别'}")
        return 1

    target = None
    if args.pid:
        target = next((row for row in matches if row["pid"] == args.pid), None)
    else:
        target = matches[0]
    if target is None:
        print(f"端口 {args.port} 上没有 PID {args.pid}。")
        return 1
    if target["protected"]:
        print(f"已拒绝：目标为{target['protected_reason'] or '受保护进程'}")
        return 1

    print(f"将结束：端口 {target['port']} / {target['process_name']} / PID {target['pid']}")
    print(f"项目：{target['project_root'] or '未识别'}")
    if target["cmdline"]:
        print(f"命令：{_clip(' '.join(target['cmdline']), 160)}")

    if not args.yes:
        try:
            answer = input("确认结束？[y/N] ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            print("已取消。")
            return 0

    result = actions.kill_process(target["pid"], target["create_time"], tree=not args.no_tree)
    invalidate(target["pid"])
    print(("完成：" if result["ok"] else "失败：") + result["message"])
    return 0 if result["ok"] else 1


def cmd_open(args) -> int:
    snapshot = build_snapshot(force=True)
    matches = [row for row in snapshot["listeners"] if row["port"] == args.port]
    if not matches:
        print(f"端口 {args.port} 没有 TCP 监听。")
        return 1
    target = matches[0]
    path = target["project_root"] or target["cwd"]
    if not path:
        print("未能识别项目目录。可以先用 `python -m portinfo serve` 在界面里手动关联。")
        return 1
    result = actions.open_path(path)
    print(("完成：" if result["ok"] else "失败：") + result.get("message", ""))
    return 0 if result["ok"] else 1


def cmd_serve(args) -> int:
    run_server(port=args.port, open_browser=not args.no_open)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="portinfo",
        description="端口 / 进程 / 项目映射管理器",
    )
    parser.add_argument("--version", action="version", version=f"portinfo {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="列出监听端口")
    p_list.add_argument("--all", action="store_true", help="包含系统进程")
    p_list.add_argument("--dev", action="store_true", help="只看开发进程")
    p_list.add_argument("--json", action="store_true", help="输出 JSON")
    p_list.set_defaults(func=cmd_list)

    p_serve = sub.add_parser("serve", help="启动本地 Web UI")
    p_serve.add_argument("--port", type=int, default=7801, help="监听端口（默认 7801）")
    p_serve.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    p_serve.set_defaults(func=cmd_serve)

    p_kill = sub.add_parser("kill", help="按端口结束进程")
    p_kill.add_argument("port", type=int, help="监听端口")
    p_kill.add_argument("--pid", type=int, help="端口有多个监听进程时指定 PID")
    p_kill.add_argument("--no-tree", action="store_true", help="不结束子进程")
    p_kill.add_argument("--yes", "-y", action="store_true", help="跳过确认")
    p_kill.set_defaults(func=cmd_kill)

    p_open = sub.add_parser("open", help="打开端口对应的项目目录")
    p_open.add_argument("port", type=int, help="监听端口")
    p_open.set_defaults(func=cmd_open)

    p_explain = sub.add_parser("explain", help="打印端口的完整识别过程")
    p_explain.add_argument("port", type=int, help="监听端口")
    p_explain.set_defaults(func=cmd_explain)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
