"""Run with python -m studio. All persistent paths stay inside the project."""

import argparse
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(
        description="Creative Cut Studio · 电商短视频编导与审片工作台"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    serve = sub.add_parser("serve", help="启动本地工作台，首次运行载入随附项目")
    serve.add_argument("--port", type=int, default=8765)
    demo = sub.add_parser("demo", help="从原创测试卡重新生成演示项目")
    demo.add_argument("--mode", choices=["rules", "model"], default="rules")
    imp = sub.add_parser("import-pack", help="导入简报、商品卡与可信素材记录")
    imp.add_argument("manifest", type=Path)
    imp.add_argument("--mode", choices=["rules", "model"], default="rules")
    verify = sub.add_parser("verify", help="解码 A、B 和共用主体，重新验证交付物")
    verify.add_argument(
        "directory",
        type=Path,
        nargs="?",
        help="含 A.mp4、B.mp4、body.mp4 的目录，默认 delivery",
    )
    sub.add_parser("status", help="查看当前修订与审片状态")
    act = sub.add_parser("action", help="提交工作台操作，用 JSON 文件传递参数")
    act.add_argument("kind")
    act.add_argument("payload", type=Path)
    sub.add_parser("doctor", help="检查本地依赖")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.cmd == "doctor":
        return check_dependencies()
    if args.cmd == "verify":
        from .media import inspect_pair

        report = inspect_pair(root, args.directory or root / "delivery")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 1
    from .workflow import Workspace

    if args.cmd == "serve":
        restore_on_first_run(root)
    ws = Workspace(root)
    if args.cmd == "serve":
        from .server import serve

        if ws.state()["status"] == "empty":
            ws.demo()
        serve(ws, args.port)
        return 0
    if args.cmd == "demo":
        ws.demo(mode=args.mode)
    elif args.cmd == "import-pack":
        ws.import_pack(json.loads(args.manifest.read_text()), mode=args.mode)
    elif args.cmd == "action":
        ws.action(args.kind, json.loads(args.payload.read_text()))
    s = ws.state()
    print(
        json.dumps(
            {
                key: s.get(key)
                for key in (
                    "status",
                    "current",
                    "mode",
                    "architecture",
                    "shoot_list",
                    "usage",
                )
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


def restore_on_first_run(root):
    dest = root / "runs" / "workspace"
    snapshot = root / "delivery" / "workspace.zip"
    if (dest / "workspace.sqlite3").exists() or not snapshot.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        with zipfile.ZipFile(snapshot) as archive:
            for entry in archive.namelist():
                if (
                    not (Path(tmp) / entry)
                    .resolve()
                    .is_relative_to(Path(tmp).resolve())
                ):
                    raise ValueError("工作区快照含有越界路径")
            archive.extractall(tmp)
        staged = Path(tmp) / "workspace"
        # Publishing the fully extracted directory is atomic on a fresh checkout.
        if not dest.exists():
            staged.rename(dest)


def check_dependencies():
    import importlib
    import subprocess

    ok = True
    for name in ("ffmpeg", "ffprobe"):
        executable = shutil.which(os.environ.get(name.upper(), name))
        if not executable:
            print(f"缺少 {name}")
            ok = False
            continue
        print(
            subprocess.check_output([executable, "-version"], text=True).splitlines()[0]
        )
        if name == "ffmpeg" and "libx264" not in subprocess.check_output(
            [executable, "-hide_banner", "-encoders"], text=True
        ):
            print("FFmpeg 缺少 libx264")
            ok = False
    for name in ("PIL", "numpy"):
        try:
            print(name, importlib.import_module(name).__version__)
        except ImportError:
            print(f"缺少 {name}")
            ok = False
    try:
        from .media import _font_path

        print("中文字幕字体", _font_path())
    except (RuntimeError, ImportError) as exc:
        print(str(exc))
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
