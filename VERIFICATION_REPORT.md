# 验证报告

## 已执行

- `python3 -m py_compile app.py collector.py` 通过。
- `node --check collector.mjs` 通过。
- `ai-tone-guard.py --profile tech` 检查发布说明文件，通过。
- 发布候选文件扫描未发现凭据、个人账号标识或本机绝对路径。

## 未执行

未登录 Instagram 实际采集帖子。该检查会访问用户账号并产生网络请求，需要用户在本机登录后自行操作。

## 发布限制

仓库尚未选择开源许可证。公开仓库内容默认保留所有权，使用者需要另行取得授权。
