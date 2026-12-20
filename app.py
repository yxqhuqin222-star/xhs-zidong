from __future__ import annotations
import json, re, shutil, subprocess, threading
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote

import browser_sync

ROOT = Path(__file__).resolve().parent
MEDIA = ROOT / "inspic"
EXPORT_LOCK = threading.Lock()
START_LOCK = threading.Lock()
sync_worker = None
sync_error = None


def start_sync():
    global sync_worker, sync_error
    with START_LOCK:
        if (sync_worker and sync_worker.is_alive()) or browser_sync.job_status().get("running"):
            raise ValueError("同步已经在运行")
        sync_error = None

        def work():
            global sync_error
            try:
                browser_sync.run()
            except (RuntimeError, ValueError, OSError) as exc:
                sync_error = str(exc)

        sync_worker = threading.Thread(target=work, daemon=True)
        sync_worker.start()

PORT = 8769
NODE = shutil.which("node") or "/opt/homebrew/bin/node"
LOGS = ROOT / "logs"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

def safe_child(base: Path, name: str) -> Path:
    result = (base / name).resolve()
    if not result.is_relative_to(base.resolve()): raise ValueError("路径无效")
    return result

def run_collector(mode: str):
    return subprocess.run([NODE, str(ROOT / "collector.mjs"), mode], cwd=ROOT, capture_output=True, text=True, timeout=900)

def metadata_for(image: Path):
    meta = image.parent / (image.stem.rsplit("-", 1)[0] + ".json")
    if meta.exists():
        try: return json.loads(meta.read_text(encoding="utf-8"))
        except Exception: pass
    for candidate in image.parent.glob("*.json"):
        try:
            obj = json.loads(candidate.read_text(encoding="utf-8"))
            if image.name in obj.get("files", []): return obj
        except Exception: pass
    return {"username": image.parent.name, "caption": "", "url": ""}

def draft_caption(posts):
    captions = [re.sub(r"https?://\S+", "", p.get("caption", "")).strip() for p in posts if p.get("caption")]
    first = captions[0] if captions else ""
    first = re.split(r"\n\s*\n|\s+#", first)[0].strip()
    first = re.sub(r"\s+", " ", first)
    if first and len(first) > 80: first = first[:77].rstrip() + "…"
    title = "今日穿搭灵感｜简约日常穿搭" if not first else (first[:19] + "…" if len(first) > 20 else first)
    body = "从这组穿搭里找一点日常搭配灵感。" if not first else first
    return f"{title}\n\n{body}\n\n#穿搭分享 #时尚灵感 #日常穿搭"

class Handler(BaseHTTPRequestHandler):
    def send_json(self, value, status=200):
        data = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        if self.headers.get("Host") not in {"127.0.0.1:8769", "localhost:8769"}:
            return self.send_json({"error": "仅支持本机访问"}, 400)
        if self.path == "/api/sync":
            job = browser_sync.job_status()
            job["running"] = bool(job.get("running") or (sync_worker and sync_worker.is_alive()))
            if sync_error and not job["running"]:
                job["message"] = sync_error
            return self.send_json(job)
        if self.path == "/api/images":
            items=[]
            if MEDIA.exists():
                for file in sorted(MEDIA.rglob("*")):
                    if file.is_file() and file.suffix.lower() in IMAGE_EXTS and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", file.relative_to(MEDIA).parts[0]):
                        rel=file.relative_to(MEDIA).as_posix(); meta=metadata_for(file)
                        if not meta.get("url") and re.fullmatch(r"[A-Za-z0-9_-]{5,32}-\d{2}", file.stem): continue
                        items.append({
                            "path": rel,
                            "url": "/media/" + quote(rel),
                            "username": meta.get("username", file.parent.name),
                            "caption": meta.get("caption", ""),
                            "post": meta.get("url", ""),
                            "postedAt": meta.get("postedAt", ""),
                            "shortcode": meta.get("shortcode", ""),
                        })
            self.send_json({"images":items,"date":date.today().isoformat()}); return
        if self.path == "/api/exports":
            bundles = []
            if MEDIA.exists():
                def modified_at(path):
                    try:
                        return path.stat().st_mtime
                    except OSError:
                        return 0

                notes = sorted(
                    MEDIA.rglob("小红书文案.txt"),
                    key=modified_at,
                    reverse=True,
                )[:100]
                for note in notes:
                    try:
                        caption = note.read_text(encoding="utf-8")
                        folder = note.parent.relative_to(MEDIA).as_posix()
                        photos = [
                            path for path in sorted(note.parent.iterdir())
                            if path.is_file() and path.suffix.lower() in IMAGE_EXTS
                        ]
                        bundles.append({
                            "folder": folder,
                            "title": next((line.strip() for line in caption.splitlines() if line.strip()), note.parent.name),
                            "caption": caption,
                            "savedAt": datetime.fromtimestamp(note.stat().st_mtime).isoformat(timespec="minutes"),
                            "images": [
                                {"url": "/media/" + quote(path.relative_to(MEDIA).as_posix()), "name": path.name}
                                for path in photos[:6]
                            ],
                            "imageCount": len(photos),
                        })
                    except (OSError, ValueError):
                        continue
            self.send_json({"exports": bundles}); return
        if self.path.startswith("/media/"):
            try:
                file=safe_child(MEDIA, unquote(self.path[len("/media/"):]))
                if not file.is_file() or file.suffix.lower() not in IMAGE_EXTS: raise ValueError("文件不存在")
                data=file.read_bytes(); self.send_response(200); self.send_header("Content-Type", {".jpg":"image/jpeg",".jpeg":"image/jpeg",".png":"image/png",".webp":"image/webp"}[file.suffix.lower()]); self.send_header("Content-Length",str(len(data))); self.end_headers(); self.wfile.write(data)
            except Exception: self.send_error(404)
            return
        if self.path == "/" or self.path.startswith("/?"):
            self.send_response(200); self.send_header("Content-Type","text/html; charset=utf-8"); self.end_headers(); self.wfile.write((ROOT/"index.html").read_bytes()); return
        self.send_error(404)
    def do_POST(self):
        try:
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                raise ValueError("请求格式无效")
            if self.headers.get("Host") not in {"127.0.0.1:8769", "localhost:8769"}:
                raise ValueError("仅支持本机访问")
            if self.headers.get("Origin") not in {None, "http://127.0.0.1:8769", "http://localhost:8769"}:
                raise ValueError("请求来源无效")
            if not 0 < int(self.headers.get("Content-Length", 0)) <= 262144:
                raise ValueError("请求大小无效")
            body=json.loads(self.rfile.read(int(self.headers.get("Content-Length",0))) or b"{}")
            if self.path == "/api/accounts/refresh":
                with browser_sync.exclusive():
                    result = run_collector("refresh")
                self.send_json({"message":result.stdout.strip(),"error":result.stderr.strip() if result.returncode else ""}, 200 if result.returncode==0 else 400); return
            if self.path == "/api/login":
                return self.send_json({"message": browser_sync.run("status")})
            if self.path == "/api/sync":
                job = browser_sync.job_status()
                start_sync()
                return self.send_json({"message": "正在重试未完成账号" if job.get("pending") else "同步已启动"}, 202)
            if self.path == "/api/import":
                link = body.get("url")
                if not isinstance(link, str) or len(link) > 2048:
                    raise ValueError("请输入 Instagram 帖子链接")
                return self.send_json({"message": browser_sync.run("import", link)})
            if self.path == "/api/draft":
                paths=body.get("paths",[])
                if not paths: raise ValueError("请先选择图片")
                posts=[]
                for value in paths:
                    file=safe_child(MEDIA,value)
                    if not file.is_file() or file.suffix.lower() not in IMAGE_EXTS: raise ValueError("所选图片不存在")
                    posts.append(metadata_for(file))
                self.send_json({"draft":draft_caption(posts)}); return
            if self.path == "/api/export":
                paths=body.get("paths",[]); caption=body.get("caption","")
                if not paths: raise ValueError("请先选择图片")
                if not caption.strip(): raise ValueError("请先填写文案")
                sources = [safe_child(MEDIA, value) for value in dict.fromkeys(paths)]
                if any(not src.is_file() or src.suffix.lower() not in IMAGE_EXTS for src in sources):
                    raise ValueError("所选图片不存在")
                with EXPORT_LOCK:
                    folder = safe_child(MEDIA, date.today().isoformat())
                    folder.mkdir(parents=True, exist_ok=True)
                    bundle = folder
                    version = 2
                    while (bundle / "小红书文案.txt").exists():
                        bundle = folder / f"第{version}组"
                        version += 1
                    bundle.mkdir(exist_ok=True)
                    for position, src in enumerate(sources, 1):
                        dst = bundle / f"{position:02d}-{src.parent.name}-{src.name}"
                        if not dst.exists():
                            shutil.copy2(src, dst)
                    (bundle / "小红书文案.txt").write_text(caption.strip() + "\n", encoding="utf-8")
                relative = bundle.relative_to(MEDIA.resolve()).as_posix()
                self.send_json({"message": f"已保存到 inspic/{relative}/", "folder": relative})
                return
            self.send_error(404)
        except Exception as error: self.send_json({"error":str(error)},400)
    def log_message(self, fmt, *args): pass

if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1",PORT),Handler).serve_forever()
