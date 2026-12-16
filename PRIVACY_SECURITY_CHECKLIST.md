# 隐私与安全检查

## 不应提交

- `.instagram-profile/`、Chrome Cookie、`.env` 和任何账号凭据。
- `accounts.json`、`state.json`、`inspic/`、运行日志和同步备份。
- 包含 Instagram 用户名、账号 ID、关注名单或帖子详情的个人数据。
- `.venv/`、`node_modules/`、缓存、系统生成文件和机器专属 LaunchAgent 配置。

## 本地扫描

```bash
rg -n --hidden -g '!.git' -g '!node_modules' -g '!.venv' -g '!.instagram-profile' -g '!inspic' -g '!*.log' '(sessionid|csrftoken|password|token|secret|12653875550|ginyuxiaoqin)' .
find . -maxdepth 3 \( -name '.env' -o -name 'accounts.json' -o -name 'state.json' -o -name '*.log' -o -name '*.plist' \) -print
```

检查 Git 历史：

```bash
git log --all --stat
git rev-list --objects --all
```

若当前文件发现凭据，先移除并轮换凭据。若历史中存在凭据或个人数据，先评估历史清理和凭据撤销，再公开仓库。不要把账号 ID 或含个人内容的截图贴到 Issue。
