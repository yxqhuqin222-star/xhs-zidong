"""Run the local Instagram browser collector and persist resumable sync progress."""
from __future__ import annotations

import fcntl
import json
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / ".instagram-browser.json"
JOB = ROOT / "logs" / "browser-sync.json"
STATE = ROOT / "state.json"
OUTPUT = ROOT / "inspic"
ACCOUNT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.]{0,29}")
POST = re.compile(r"/(?:([A-Za-z0-9_.]+)/)?(p|reel)/([A-Za-z0-9_-]{5,32})/?")
MONTHS = "January February March April May June July August September October November December".split()


class BrowserBlocked(RuntimeError):
    pass


def read_json(path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


@contextmanager
def exclusive():
    JOB.parent.mkdir(parents=True, exist_ok=True)
    with (JOB.parent / "browser-sync.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("已经有一个 Instagram 任务在运行") from None
        yield


def post_path(value):
    parts = urlsplit(value.strip())
    if parts.scheme != "https" or parts.netloc.lower() not in {"instagram.com", "www.instagram.com"}:
        raise ValueError("请输入 Instagram 帖子链接")
    match = POST.fullmatch(parts.path)
    if not match:
        raise ValueError("请输入 Instagram 图片帖或 Reel 链接")
    return match.group(0).rstrip("/") + "/"


def local_config():
    config = read_json(CONFIG)
    if not config or not ACCOUNT.fullmatch(config.get("account", "")) or type(config.get("space")) is not int:
        raise RuntimeError("请先配置已登录的 Instagram 浏览器任务窗口")
    return config


def browser(stage, **request):
    config = local_config()
    executable = shutil.which("ego-browser") or str(Path.home() / ".local/bin/ego-browser")
    payload = {**config, **request, "stage": str(stage)}
    script = "await (async () => {\nconst input = " + json.dumps(payload) + ";\n" + (ROOT / "browser_collect.mjs").read_text(encoding="utf-8") + "\n})();"
    try:
        completed = subprocess.run(
            [executable, "nodejs", "--session", "inspic-browser", "--timeout-ms", "100000"],
            input=script, text=True, capture_output=True, timeout=110,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise BrowserBlocked("浏览器服务无法连接或已超时") from None
    result = read_json(stage / "result.json")
    if completed.returncode or result is None:
        raise BrowserBlocked("浏览器任务窗口无法使用。请检查窗口是否仍在并且空闲")
    if isinstance(result, dict) and result.get("blocked"):
        raise BrowserBlocked(result["error"])
    if isinstance(result, dict) and result.get("error"):
        raise RuntimeError(result["error"])
    return result


def already_saved(code):
    # Recognize existing images even if interruption happened before the state write.
    for meta in OUTPUT.glob(f"*/{code}.json"):
        files = read_json(meta, {}).get("files", [])
        if files and all((meta.parent / name).is_file() for name in files):
            return True
    return False

def save_post(state, stage, post, path, username):
    code = POST.fullmatch(path).group(3)
    author = post.get("author") or username
    if not author or not ACCOUNT.fullmatch(author):
        raise ValueError("无法确认原帖作者")
    directory = OUTPUT / author
    directory.mkdir(parents=True, exist_ok=True)
    files = []
    for index, item in enumerate(post["files"], 1):
        extension = item["type"]
        source = stage / f"image-{index - 1}"
        with source.open("rb") as stream:
            header = stream.read(12)
        valid = {"jpg": header.startswith(b"\xff\xd8\xff"),
                 "png": header.startswith(b"\x89PNG\r\n\x1a\n"),
                 "webp": header.startswith(b"RIFF") and header[8:12] == b"WEBP"}
        if not valid.get(extension):
            raise ValueError("下载文件不是可识别的图片")
        files.append(f"{code}-{index:02d}.{extension}")
    if not files:
        raise ValueError("帖子没有图片")
    # Only expose completed posts to the web list.
    for index, filename in enumerate(files):
        (stage / f"image-{index}").replace(directory / filename)
    write_json(directory / f"{code}.json", {
        "username": author, "shortcode": code, "url": f"https://www.instagram.com{path}",
        "caption": post["caption"], "postedAt": post["date"], "files": files,
    })
    state.setdefault("posts", {})[code] = True
    write_json(STATE, state)
    return len(files)


def collect_post(state, path, cutoff=None, username=None):
    code = POST.fullmatch(path).group(3)
    if already_saved(code):
        return "exists", 0
    with tempfile.TemporaryDirectory(prefix=".instagram-stage-", dir=ROOT) as folder:
        stage = Path(folder)
        post = browser(stage, path=path, cutoff=cutoff)
        if post.get("old"):
            return "old", 0
        if post.get("video"):
            return "video", 0
        return "saved", save_post(state, stage, post, path, username)


def candidate_date(alt):
    match = re.search(r"\bon ([A-Za-z]+) (\d{1,2}), (\d{4})\b", alt)
    if not match or match[1] not in MONTHS:
        return None
    return datetime(int(match[3]), MONTHS.index(match[1]) + 1, int(match[2]), tzinfo=timezone.utc)


def collect_account(state, username, cutoff, report_saved):
    with tempfile.TemporaryDirectory(prefix=".instagram-stage-", dir=ROOT) as folder:
        links = browser(Path(folder), profile=username)
    paths = {}
    for item in links:
        match = POST.fullmatch(item["path"])
        if match and (not match[1] or match[1].lower() == username.lower()):
            paths.setdefault(match[3], item)
    if links and not paths:
        raise RuntimeError("主页未显示该账号的帖子")
    dated = datetime.fromisoformat(cutoff)
    recent = 0
    for code, item in list(paths.items())[:25]:
        approximate = candidate_date(item["alt"])
        if approximate and approximate < dated - timedelta(days=2):
            continue
        match = POST.fullmatch(item["path"])
        if match.group(2) == "reel":
            continue
        result, count = collect_post(state, match.group(0), cutoff, username)
        recent += result in {"saved", "exists"}
        if result == "saved":
            report_saved(count)
    if len(paths) >= 12 and recent >= min(25, len(paths)):
        raise RuntimeError("主页网格未覆盖采集起点，请按帖子链接补采")


def run(mode="sync", link=None):
    with exclusive():
        if mode not in {"status", "import", "sync", "scheduled"}:
            raise ValueError("未知采集命令")
        if mode == "status":
            with tempfile.TemporaryDirectory(prefix=".instagram-stage-", dir=ROOT) as folder:
                browser(Path(folder))
            return "Instagram 浏览器已登录"
        state = read_json(STATE)
        if mode == "import":
            path = post_path(link or "")
            if not state:
                now = datetime.now(timezone.utc).isoformat()
                state = {"posts": {}, "baseline_at": now, "accounts": [], "initialized": False}
            status, count = collect_post(state, path)
            if status == "video":
                raise ValueError("这条帖子只有视频")
            return f"已导入 {count} 张图片" if count else "这条帖子已在图片库中"

        accounts = read_json(ROOT / "accounts.json", []) or (state or {}).get("accounts", [])
        if not accounts or any(not isinstance(value, str) or not ACCOUNT.fullmatch(value) for value in accounts):
            raise ValueError("需要有效的关注账号名单")
        now = datetime.now(timezone.utc).isoformat()
        if not state or not state.get("initialized"):
            state = {**(state or {}), "initialized": True, "baseline_at": now, "accounts": accounts}
            write_json(STATE, state)
        if state.get("accounts") != accounts:
            old = set(state.get("accounts", []))
            baselines = state.setdefault("account_baselines", {})
            for account in set(accounts) - old:
                baselines.setdefault(account, now)
            state["accounts"] = accounts
            write_json(STATE, state)
        job = read_json(JOB, {})
        if (not job.get("pending") or job.get("finished")
                or datetime.fromisoformat(now) - datetime.fromisoformat(job["target"]) >= timedelta(hours=24)):
            job = {"target": now, "pending": list(dict.fromkeys(accounts)), "failed": {},
                   "posts": 0, "images": 0, "total": len(set(accounts))}
        job.update(running=True, message="正在读取 Instagram")
        stopped = None

        def report_saved(count):
            job["posts"] += 1
            job["images"] += count
            write_json(JOB, job)

        write_json(JOB, job)
        try:
            for username in list(job["pending"]):
                job["current"] = username
                write_json(JOB, job)
                try:
                    baselines = state.setdefault("account_baselines", {})
                    cutoff = baselines.get(username, state["baseline_at"])
                    collect_account(state, username, cutoff, report_saved)
                    baselines[username] = max(cutoff, job["target"], key=datetime.fromisoformat)
                    write_json(STATE, state)
                    job["pending"].remove(username)
                    job["failed"].pop(username, None)
                except BrowserBlocked as exc:
                    stopped = str(exc)
                    job["failed"][username] = stopped
                    break
                except (RuntimeError, ValueError) as exc:
                    job["failed"][username] = str(exc)
                write_json(JOB, job)
        finally:
            pending = len(job["pending"])
            job.update(running=False, finished=not pending, current=None,
                       message=f"已处理 {job['total'] - pending}/{job['total']} 个账号，保存 {job['images']} 张图片"
                       + (f"，{pending} 个账号待重试" if pending else "")
                       + (f"。{stopped}" if stopped else ""))
            write_json(JOB, job)
        if stopped and mode == "scheduled":
            raise RuntimeError(job["message"])
        return job["message"]


def job_status():
    job = read_json(JOB, {})
    # A service restart or process crash can leave the last checkpoint marked running.
    if job.get("running"):
        try:
            with exclusive():
                job = read_json(JOB, {})
                if job.get("running"):
                    job.update(running=False, current=None, message="上次同步已中断，可以继续剩余账号")
                    write_json(JOB, job)
        except RuntimeError:
            pass
    return job


if __name__ == "__main__":
    import sys

    try:
        mode = sys.argv[1] if len(sys.argv) > 1 else "sync"
        print(run(mode, sys.argv[2] if len(sys.argv) > 2 else None))
    except (RuntimeError, ValueError) as exc:
        sys.exit(str(exc))
