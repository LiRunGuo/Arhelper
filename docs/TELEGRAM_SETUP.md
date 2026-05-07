# Telegram 多通道接入

ARH 支持通过 Telegram 接入对话。配置 3 步即可。

## 1. 创建 Bot 拿 Token

1. Telegram 内联搜索 `@BotFather`，发 `/newbot`
2. 按提示设置 Bot 名字和用户名
3. 拿到 Token，形如 `1234567890:AAH...`

## 2. 配置 ARH

编辑 `config.yaml`：

```yaml
gateway:
  enabled_channels:
    - "cli"
    - "telegram"          # 启用 Telegram

telegram:
  token: "1234567890:AAH..."     # 粘贴 Bot Token
  allowed_users:                  # （可选）只允许这些 user_id
    - 123456789
  group_require_mention: true     # 群里需要 @Bot 才响应
  api_base_url: "https://api.telegram.org"   # 国内可换镜像
```

或用环境变量：

```yaml
telegram:
  token: "${TELEGRAM_BOT_TOKEN}"
```

```bash
export TELEGRAM_BOT_TOKEN="1234567890:AAH..."
```

## 3. 安装依赖

```bash
pip install python-telegram-bot
```

## 4. 启动

```bash
python main.py
```

启动日志应看到：
```
[Gateway] 适配器就绪: telegram
Telegram Bot 初始化成功: @YourBot
Telegram Bot 开始监听（polling 模式）
```

私聊或群里 @Bot 即可对话。

## 5. 测试

```
你 → Bot：你好
Bot → 你：你好！我是 ARH AI 科研助手...
```

## 安全建议

- **强烈建议**填 `allowed_users`，只放行你自己的 user_id（避免被乱戳）
- 群组建议保留 `group_require_mention: true`，不然 Bot 会回复所有消息
- 生产环境建议用 webhook 模式（需公网 IP，目前 ARH 默认 polling）

## 同时启用 CLI 和 Telegram

```yaml
gateway:
  enabled_channels:
    - "cli"        # 本地 CLI
    - "telegram"   # 同时跑 Telegram
```

启动后 ARH 同时监听两个通道，对话历史按 user_id 隔离。

## 故障排查

| 现象 | 原因 | 解决 |
|---|---|---|
| `Telegram Bot 未配置` | token 为空 | 检查 config.yaml 或环境变量 |
| `请安装 python-telegram-bot` | 缺依赖 | `pip install python-telegram-bot` |
| 启动后无响应 | 国内网络问题 | 配置 `api_base_url` 为 telegram 镜像 |
| 群里不响应 | 设了 `group_require_mention=true` | 在群消息里 `@YourBot 你好` |
