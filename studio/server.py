"""Loopback workbench. Media responses support seeking using HTTP byte ranges."""

from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import tempfile
import threading
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit


def under(root, value):
    path = (root / value).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise FileNotFoundError(value)
    return path


def decorate(state):
    for revision in state.get("revisions", []):
        files = revision.get("files", {})
        revision["videos"] = {
            key: "/media/" + quote(files[key]) for key in ("A", "B") if files.get(key)
        }
        revision["export_url"] = f"/api/export/{revision['id']}"
    return state


def bundle(workspace, state, revision, dest):
    """Package a coherent human-confirmed snapshot, including source records."""
    root = workspace.root.resolve()
    files = revision["files"]
    folder = under(root, files["review"]).parent
    short = {
        value: Path(value).name for value in files.values() if isinstance(value, str)
    }
    evidence = sorted((folder / "evidence").glob("*.jpg"))
    for path in evidence:
        short[path.relative_to(root).as_posix()] = "evidence/" + path.name

    def local_paths(value):
        if isinstance(value, str):
            return short.get(value, value)
        if isinstance(value, list):
            return [local_paths(item) for item in value]
        if isinstance(value, dict):
            return {key: local_paths(item) for key, item in value.items()}
        return value

    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as archive:

        def write_json(name, value):
            archive.writestr(
                name, json.dumps(local_paths(value), ensure_ascii=False, indent=2)
            )

        for key, value in files.items():
            path = under(root, value)
            if path.suffix == ".json":
                write_json(path.name, json.loads(path.read_text(encoding="utf8")))
            else:
                archive.write(path, path.name)
        for path in evidence:
            archive.write(path, "evidence/" + path.name)
        write_json("approval.json", revision.get("approval", {}))
        write_json("events.json", state["events"])
        write_json(
            "history.json",
            [
                {
                    key: r.get(key)
                    for key in ("id", "parent", "label", "status", "changes")
                }
                for r in state["revisions"]
            ],
        )
    dest.seek(0)


class StudioServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, workspace):
        super().__init__(address, Handler)
        self.workspace = workspace
        self.write_lock = threading.RLock()


class Handler(BaseHTTPRequestHandler):
    server_version = "CreativeCutStudio/1.0"

    def response(self, status, value):
        data = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_HEAD(self):
        self.dispatch()

    def do_GET(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()

    def dispatch(self):
        host = self.headers.get("Host", "").split(":")[0].lower()
        if host not in {"127.0.0.1", "localhost"}:
            return self.response(403, {"error": "仅接受本机访问"})
        try:
            path = unquote(urlsplit(self.path).path)
            if self.command == "POST":
                origin = self.headers.get("Origin")
                if origin and origin != "http://" + self.headers["Host"]:
                    return self.response(403, {"error": "请求来源不匹配"})
                return self.mutate(path)
            return self.read(path)
        except (ConnectionResetError, BrokenPipeError):
            pass
        except FileNotFoundError as exc:
            self.response(404, {"error": str(exc)})
        except (ValueError, TypeError, KeyError, RuntimeError, PermissionError) as exc:
            self.response(409, {"error": str(exc)})
        except Exception as exc:
            import traceback

            traceback.print_exc()
            self.response(500, {"error": str(exc)})

    def read(self, path):
        ws = self.server.workspace
        if path == "/api/state":
            with self.server.write_lock:
                return self.response(200, decorate(ws.state()))
        if path == "/api/demo-manifest":
            return self.file(under(ws.root, "examples/demo-pack.json"))
        if path.startswith("/api/export/"):
            with self.server.write_lock, tempfile.TemporaryFile() as data:
                state = ws.state()
                rid = path.rsplit("/", 1)[-1]
                if str(state["current"]) != rid or state["status"] != "approved":
                    return self.response(409, {"error": "请由负责人确认当前修订后导出"})
                ws.action("check_export", {"revision": state["current"]})
                rev = next(r for r in state["revisions"] if str(r["id"]) == rid)
                bundle(ws, state, rev, data)
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(os.fstat(data.fileno()).st_size))
                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="creative-cut-r{rid}.zip"',
                )
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    shutil.copyfileobj(data, self.wfile)
            return
        if path.startswith("/media/"):
            value = path[len("/media/") :]
            if Path(value).parts[:1] not in {
                ("runs",),
                ("assets",),
                ("uploads",),
                ("delivery",),
            }:
                raise FileNotFoundError(value)
            media = under(ws.root, value)
            if media.suffix.lower() not in {
                ".mp4",
                ".webm",
                ".mov",
                ".wav",
                ".mp3",
                ".m4a",
                ".jpg",
                ".jpeg",
                ".png",
                ".json",
                ".vtt",
                ".srt",
            }:
                raise FileNotFoundError(value)
            return self.file(media)
        static = Path(__file__).with_name("static").resolve()
        return self.file(
            under(static, path.removeprefix("/static/").lstrip("/") or "index.html")
        )

    def file(self, path):
        size = path.stat().st_size
        start, end = 0, size - 1
        requested = self.headers.get("Range")
        if requested:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", requested)
            if match and any(match.groups()):
                left, right = match.groups()
                if left:
                    start = int(left)
                    end = min(int(right), end) if right else end
                else:
                    start = max(0, size - int(right))
            else:
                start = size
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        self.send_response(206 if requested else 200)
        self.send_header(
            "Content-Type",
            mimetypes.guess_type(path.name)[0] or "application/octet-stream",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if requested:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command != "HEAD":
            with path.open("rb") as stream:
                stream.seek(start)
                remaining = end - start + 1
                while remaining > 0:
                    chunk = stream.read(min(256 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

    def mutate(self, path):
        ws = self.server.workspace
        size = int(self.headers.get("Content-Length", "0"))
        if path == "/api/upload":
            if self.headers.get_content_type() != "application/octet-stream":
                raise ValueError("上传媒体请使用 application/octet-stream")
            name = Path(unquote(self.headers.get("X-Filename", ""))).name
            if not (0 < size <= 512 * 1024**2) or Path(name).suffix.lower() not in {
                ".wav",
                ".m4a",
                ".mp3",
                ".mp4",
                ".mov",
                ".mkv",
                ".webm",
            }:
                raise ValueError("请选择 512 MB 以内的音视频文件")
            target = ws.root / "uploads" / uuid.uuid4().hex / name
            target.parent.mkdir(parents=True)
            with target.open("xb") as dest:
                remaining = size
                while remaining:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ValueError("上传中断")
                    dest.write(chunk)
                    remaining -= len(chunk)
            return self.response(201, {"path": target.relative_to(ws.root).as_posix()})
        if self.headers.get_content_type() != "application/json" or not (
            0 < size <= 8 * 1024**2
        ):
            raise ValueError("请输入有效的 JSON 请求（最多 8 MB）")
        body = json.loads(self.rfile.read(size))
        if not isinstance(body, dict):
            raise ValueError("请求体必须是对象")
        with self.server.write_lock:
            if path == "/api/action":
                ws.action(body.pop("type"), body)
            elif path == "/api/import":
                manifest = body["manifest"]
                for record in [*manifest["assets"], manifest["audio"]]:
                    source = under(ws.root, record["file"])
                    if source.relative_to(ws.root).parts[0] not in {
                        "assets",
                        "uploads",
                    }:
                        raise ValueError("请从 assets/ 或本地上传区导入素材")
                ws.import_pack(manifest, mode=body.get("mode", "rules"))
            else:
                raise FileNotFoundError(path)
            return self.response(200, decorate(ws.state()))


def serve(workspace, port):
    with StudioServer(("127.0.0.1", port), workspace) as server:
        print(f"工作台 http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
