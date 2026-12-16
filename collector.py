from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import browser_cookie3
import instaloader
import requests
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "inspic"
STATE_FILE = ROOT / "state.json"
ACCOUNTS_FILE = ROOT / "accounts.json"
INSTAGRAM_USERNAME = os.environ.get("INSTAGRAM_USERNAME")
EXPECTED_USER_ID = os.environ.get("INSTAGRAM_EXPECTED_USER_ID")
MAX_POSTS_PER_ACCOUNT = 25
FOLLOWING_REFRESH_DAYS = 30


def safe_name(value: str) -> str:
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", value)[:100]


def network_proxies() -> dict[str, str]:
    proxies = {key: value for key, value in {"http": os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy"), "https": os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")}.items() if value}
    try:
        output = subprocess.run(["/usr/sbin/scutil", "--proxy"], capture_output=True, text=True, timeout=3, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return proxies
    settings = dict(re.findall(r"^\s*(HTTPSEnable|HTTPSProxy|HTTPSPort|HTTPEnable|HTTPProxy|HTTPPort)\s*:\s*(.+?)\s*$", output, re.MULTILINE))
    for scheme, prefix in (("http", "HTTP"), ("https", "HTTPS")):
        if scheme in proxies or settings.get(f"{prefix}Enable") != "1":
            continue
        host, port = settings.get(f"{prefix}Proxy"), settings.get(f"{prefix}Port")
        if host and port and port.isdigit():
            proxies[scheme] = f"http://{host}:{port}"
    return proxies


def read_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"initialized": False, "accounts": [], "posts": {}, "baseline_at": None}


def write_state(state: dict) -> None:
    temporary = STATE_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(STATE_FILE)


def make_loader() -> instaloader.Instaloader:
    loader = instaloader.Instaloader(
        quiet=True,
        download_pictures=False,
        download_videos=False,
        download_video_thumbnails=False,
        download_geotags=False,
        download_comments=False,
        save_metadata=False,
        compress_json=False,
        request_timeout=30,
        max_connection_attempts=2,
    )
    cookies = browser_cookie3.chrome(domain_name="instagram.com")
    important = {cookie.name for cookie in cookies if cookie.name in {"sessionid", "ds_user_id", "csrftoken"}}
    if "sessionid" not in important or "ds_user_id" not in important:
        raise RuntimeError("Google Chrome 中没有找到有效的 Instagram 登录会话。请在 Chrome 登录 Instagram 后重试。")
    if not INSTAGRAM_USERNAME:
        raise RuntimeError("请设置 INSTAGRAM_USERNAME，再运行同步或更新关注列表。")
    account_cookie = next(cookie.value for cookie in cookies if cookie.name == "ds_user_id")
    loader.context._session.cookies.update(cookies)
    loader.context._session.trust_env = False
    loader.context._session.proxies.update(network_proxies())
    if EXPECTED_USER_ID and account_cookie != EXPECTED_USER_ID:
        raise RuntimeError("Google Chrome 当前 Instagram 登录账号与 INSTAGRAM_EXPECTED_USER_ID 不一致。")
    loader.context.username = INSTAGRAM_USERNAME
    return loader


def refresh_following() -> list[str]:
    session = requests.Session()
    session.trust_env = False
    session.proxies.update(network_proxies())
    cookies = browser_cookie3.chrome(domain_name="instagram.com")
    session.cookies.update(cookies)
    session.headers.update({
        "X-IG-App-ID": "936619743392459",
        "Accept": "application/json",
        "Referer": "https://www.instagram.com/",
    })
    own_id = next(cookie.value for cookie in session.cookies if cookie.name == "ds_user_id")
    endpoint = f"https://www.instagram.com/api/v1/friendships/{own_id}/following/"
    accounts: list[str] = []
    seen_user_ids: set[str] = set()
    seen_cursors: set[str] = set()
    cursor: str | None = None

    while True:
        params = {"count": "50"}
        if cursor:
            params["max_id"] = cursor
        response = session.get(endpoint, params=params, timeout=30)
        if not response.ok:
            raise RuntimeError(f"Instagram 关注列表读取失败（HTTP {response.status_code}）。")
        payload = response.json()
        if payload.get("status") != "ok":
            raise RuntimeError("Instagram 未确认关注列表读取成功，已停止更新账号名单。")
        if payload.get("should_limit_list_of_followings") or int(payload.get("hidden_following_account_count") or 0):
            raise RuntimeError("Instagram 对关注列表应用了隐藏限制，无法确认名单完整，因此没有更新本地名单。")
        users = payload.get("users")
        if not isinstance(users, list):
            raise RuntimeError("Instagram 返回的关注列表格式异常。")
        for user in users:
            if not isinstance(user, dict):
                raise RuntimeError("Instagram 关注列表包含无效记录。")
            user_id = str(user.get("pk") or user.get("pk_id") or user.get("id") or "")
            username = user.get("username")
            if not user_id or not isinstance(username, str) or not re.fullmatch(r"[a-zA-Z0-9._]+", username):
                raise RuntimeError("Instagram 关注列表包含无效账号信息。")
            if user_id not in seen_user_ids:
                seen_user_ids.add(user_id)
                accounts.append(username)

        if not payload.get("has_more"):
            break
        next_cursor = payload.get("next_max_id")
        if next_cursor is None or str(next_cursor) in seen_cursors:
            raise RuntimeError("Instagram 关注列表分页未完整结束，已停止更新账号名单。")
        cursor = str(next_cursor)
        seen_cursors.add(cursor)
        time.sleep(0.5)

    if not accounts:
        raise RuntimeError("Instagram 返回的关注列表为空，已停止更新账号名单。")
    temporary = ACCOUNTS_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(accounts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(ACCOUNTS_FILE)
    return accounts


def initialize(state: dict, accounts: list[str]) -> None:
    baseline_at = datetime.now(timezone.utc).isoformat()
    state.update(
        initialized=True,
        accounts=accounts,
        baseline_at=baseline_at,
        accounts_refreshed_at=baseline_at,
        account_baselines={name: baseline_at for name in accounts},
        posts={},
    )
    write_state(state)
    print(f"已载入 {len(accounts)} 个关注账号并建立收集起点。下次同步开始收集之后发布的新帖。")


def refresh_accounts() -> list[str]:
    make_loader()
    accounts = refresh_following()
    now = datetime.now(timezone.utc).isoformat()
    state = read_state()
    if state.get("initialized"):
        account_baselines = state.setdefault("account_baselines", {})
        old_accounts = set(state.get("accounts", []))
        for username in accounts:
            if username not in old_accounts:
                account_baselines[username] = now
        state["accounts"] = accounts
        state["accounts_refreshed_at"] = now
        write_state(state)
    print(f"关注列表已从 Instagram 重新读取并更新，共 {len(accounts)} 个账号。")
    return accounts


def sync() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    state = read_state()
    if not state.get("initialized"):
        loader = make_loader()
        accounts = refresh_following()
        initialize(state, accounts)
        return

    loader = make_loader()
    run_started_at = datetime.now(timezone.utc)
    run_started = run_started_at.isoformat()
    last_refresh = datetime.fromisoformat(state.get("accounts_refreshed_at", state["baseline_at"]))
    if (run_started_at - last_refresh).days >= FOLLOWING_REFRESH_DAYS:
        current_accounts = refresh_following()
        state["accounts_refreshed_at"] = run_started
    else:
        current_accounts = state["accounts"]
    account_baselines = state.setdefault("account_baselines", {})
    prior_accounts = set(state.get("accounts", []))
    for username in current_accounts:
        if username not in prior_accounts:
            account_baselines[username] = run_started
    state["accounts"] = current_accounts
    write_state(state)
    saved_posts: dict[str, bool] = state.setdefault("posts", {})
    added = 0
    failed: list[str] = []

    for index, username in enumerate(state["accounts"], start=1):
        try:
            profile = instaloader.Profile.from_username(loader.context, username)
            for post_index, post in enumerate(profile.get_posts()):
                if post.shortcode in saved_posts:
                    break
                if post_index >= MAX_POSTS_PER_ACCOUNT:
                    break
                baseline = datetime.fromisoformat(account_baselines.get(username, state["baseline_at"]))
                if post.date_utc.replace(tzinfo=timezone.utc) <= baseline:
                    break
                if post.is_video:
                    saved_posts[post.shortcode] = True
                    write_state(state)
                    continue

                images = [post.url]
                if post.typename == "GraphSidecar":
                    images = [node.display_url for node in post.get_sidecar_nodes() if not node.is_video]
                if not images:
                    saved_posts[post.shortcode] = True
                    write_state(state)
                    continue

                directory = OUTPUT / safe_name(username)
                directory.mkdir(parents=True, exist_ok=True)
                saved_files = []
                for image_index, url in enumerate(images, start=1):
                    response = loader.context.get_raw(url)
                    content_type = response.headers.get("Content-Type", "").split(";")[0].lower()
                    extension = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}.get(content_type)
                    if not response.ok or not extension:
                        raise RuntimeError(f"帖子 {post.shortcode} 图片下载失败或格式无效（HTTP {response.status_code}）。")
                    filename = f"{post.shortcode}-{image_index:02d}{extension}"
                    destination = directory / filename
                    destination.write_bytes(response.content)
                    saved_files.append(filename)
                metadata = {
                    "username": username,
                    "shortcode": post.shortcode,
                    "url": f"https://www.instagram.com/p/{post.shortcode}/",
                    "caption": post.caption or "",
                    "postedAt": post.date_utc.replace(tzinfo=timezone.utc).isoformat(),
                    "files": saved_files,
                }
                (directory / f"{post.shortcode}.json").write_text(
                    json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                saved_posts[post.shortcode] = True
                write_state(state)
                added += 1
                time.sleep(1)
            account_baselines[username] = run_started
            write_state(state)
        except Exception as error:
            failed.append(f"@{username}: {error}")
        print(f"[{index}/{len(state['accounts'])}] @{username}")

    if failed:
        sample = "\n".join(failed[:8])
        raise RuntimeError(f"新增 {added} 条图片帖，{len(failed)} 个账号读取失败。\n{sample}")
    print(f"同步完成，新增 {added} 条图片帖子。")


def status() -> None:
    cookies = browser_cookie3.chrome(domain_name="instagram.com")
    names = {cookie.name for cookie in cookies}
    if "sessionid" in names and "ds_user_id" in names:
        user = next(cookie.value for cookie in cookies if cookie.name == "ds_user_id")
        if not EXPECTED_USER_ID or user == EXPECTED_USER_ID:
            print("已找到 Google Chrome 中有效的 Instagram 会话标记。")
            return
    print("Google Chrome 中没有找到有效的 Instagram 登录会话。请在 Chrome 登录后重试。")
    raise SystemExit(1)


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "sync"
    if mode == "scheduled" and (datetime.now().hour != 8 or datetime.now().minute != 0):
        return
    try:
        if mode == "status":
            status()
        elif mode == "refresh":
            refresh_accounts()
        else:
            sync()
    except Exception as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
