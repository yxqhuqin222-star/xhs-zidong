# Instagram 穿搭图片库

一个运行在本机的工具，用于整理 Instagram 关注账号的新图片帖，并将选中的图片和文案保存为小红书草稿素材。

## 预览

运行后在浏览器打开 `http://127.0.0.1:8769/`。项目没有公开演示站点或截图，图片库只展示本机采集的内容。

## 功能

- 从当前 Google Chrome 登录会话读取 Instagram 关注列表。
- 首次同步建立收集起点，之后只采集起点之后发布的新图片帖。
- 每个账号每轮最多检查最新 25 条帖子，轮播图中的图片会全部保存，视频会跳过。
- 在本机页面挑选图片、编辑草稿，并保存到按日期分组的文件夹。
- 支持 macOS `launchd` 定时运行。需要时可自行配置每日早上 8 点的任务。

## 环境要求

- macOS 和已登录 Instagram 的 Google Chrome。
- Python 3、Node.js 与 npm。
- Instagram 可能限制请求频率或隐藏部分关注账号内容。该工具依赖 Instagram 当前页面与接口行为。

## 安装

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm install
```

启动本机网页服务：

```bash
.venv/bin/python app.py
```

再访问 `http://127.0.0.1:8769/`。使用“检查 Instagram 登录”确认 Chrome 会话可用，首次使用“同步关注账号”只会建立收集起点。后续同步可在页面操作，或在终端运行：

```bash
npm run sync
```

## 配置

所有运行数据保存在项目目录，且已由 `.gitignore` 排除。`accounts.json` 保存关注账号名单，`state.json` 保存同步起点和帖子状态，`inspic/` 保存图片及帖子元数据，`.instagram-profile/` 属于本机浏览器会话资料。请勿提交这些文件或浏览器 Cookie。

运行同步或更新关注名单前，需要在本机设置 `INSTAGRAM_USERNAME`。可选的 `INSTAGRAM_EXPECTED_USER_ID` 会额外校验 Chrome 会话的数字账号 ID。复制 `.env.example` 为 `.env` 并填写变量，然后在终端运行 `set -a; source .env; set +a`，再启动应用。`.env` 已加入忽略规则。不要把账号 ID、Cookie、密码或令牌提交到仓库。

## 项目结构

- `app.py` 提供仅绑定 `127.0.0.1:8769` 的本机网页服务。
- `index.html` 提供图片浏览和草稿编辑界面。
- `collector.py` 负责读取 Chrome 会话、更新关注名单和采集帖子。
- `collector.mjs` 将 npm 命令转发给项目虚拟环境中的 Python。
- `requirements.txt` 和 `package.json` 分别记录 Python 与 Node.js 依赖。

## 验证

```bash
python3 -m py_compile app.py collector.py
node --check collector.mjs
```

采集功能需要有效的 Chrome 登录状态并会向 Instagram 发出网络请求。未登录时，可先运行本机网页服务检查界面。

## 安全与隐私

服务仅监听本机回环地址，不应配置为对公网开放。采集器读取 Chrome 中的 Instagram Cookie 来访问账号，仅在本机处理。关注名单、图片、帖子内容、运行日志和同步状态可能包含个人数据，均已排除在 Git 提交之外。请只对自己有权访问的内容进行采集，并遵守 Instagram 条款及适用的版权规定。

## 停止与清理

按 `Ctrl+C` 停止前台网页服务。若自行配置了 `launchd` 定时任务，请先卸载对应任务，再按需手动清理 `inspic/`、`accounts.json` 和 `state.json`。这些文件包含本机唯一运行数据，本项目不会自动删除它们。

## 许可证

尚未选择开源许可证。当前仓库内容保留所有权利，公开仓库不代表允许他人复制、修改或分发。详见 [LICENSE](LICENSE)。
