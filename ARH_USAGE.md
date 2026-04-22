# ARH 使用手册

> AI Research Helper — AI 科研助手 | 版本 0.1.0-alpha

---

## 目录

1. [快速开始](#1-快速开始)
2. [配置详解](#2-配置详解)
3. [消息通道接入](#3-消息通道接入)
4. [用户交互指南](#4-用户交互指南)
5. [API 接口手册](#5-api-接口手册)
6. [爬虫系统](#6-爬虫系统)
7. [插件开发](#7-插件开发)
8. [Docker 部署](#8-docker-部署)
9. [数据管理](#9-数据管理)
10. [常见问题](#10-常见问题)

---

## 1. 快速开始

### 1.1 环境要求

- Python 3.9+
- pip 或 uv 包管理器
- （可选）Redis 7+ 用于缓存
- （可选）Docker & Docker Compose

### 1.2 安装

```bash
# 克隆项目
git clone https://github.com/your-org/arh.git
cd arh

# 安装依赖
pip install -r requirements.txt

# 或使用 uv（更快）
uv pip install -r requirements.txt
```

### 1.3 最小配置

```bash
# 1. 复制配置模板
cp config.yaml.example config.yaml
cp .env.example .env

# 2. 编辑 .env，填入 LLM API Key
echo 'ARH_LLM_API_KEY=sk-your-key-here' > .env

# 3. 启动
python main.py
```

启动后进入 CLI 交互模式，输入消息即可对话：

```
ARH> /help
ARH> 你好
ARH> 搜索 transformer
ARH> /quit
```

### 1.4 验证安装

```bash
# 运行模块测试（161项）
python test_modules.py

# 或使用 pytest
pip install pytest pytest-asyncio httpx
pytest test_modules.py -v
```

---

## 2. 配置详解

### 2.1 配置文件层级

```
环境变量 (最高优先级)  →  config.yaml  →  Pydantic 默认值 (最低优先级)
```

环境变量优先级最高，适合存放密钥等敏感信息：

| 环境变量 | 对应配置 | 说明 |
|---------|---------|------|
| `ARH_LLM_API_KEY` | `llm.api_key` | LLM API 密钥 |
| `ARH_LLM_BASE_URL` | `llm.base_url` | 自定义 API 地址 |
| `ARH_LLM_MODEL` | `llm.model` | 模型名称 |
| `ARH_GATEWAY_PORT` | `gateway.port` | API 端口 |
| `ARH_GATEWAY_TOKEN` | `gateway.security.token` | 网关认证 Token |
| `ARH_DEBUG` | `debug` | 调试模式 |

### 2.2 config.yaml 完整配置项

```yaml
# 应用基础
app_name: "ARH"
debug: false              # 开启后日志级别为 DEBUG
command_prefix: "/"       # 指令前缀
language: "zh-CN"

# ---- LLM 配置 ----
llm:
  provider: "openai"      # openai / anthropic / qwen / deepseek / ollama
  api_key: ""             # 建议通过环境变量设置
  base_url: null          # 自定义 API 地址（兼容 OpenAI 接口的服务）
  model: "gpt-3.5-turbo"
  temperature: 0.7
  max_tokens: 2048
  fallback:
    enabled: false
    fallback_models: []   # 如 ["openai/gpt-4", "qwen/qwen-plus"]
    cooldown_seconds: 300
  security:
    max_context_tokens: 128000
    auto_compact_threshold: 100000
    max_output_tokens: 4096

# ---- 爬虫配置 ----
crawler:
  enabled_platforms:
    - "arxiv"
    - "huggingface"
    - "github"
    - "openreview"        # 可选，OpenReview 会议论文
  keywords:               # 关注关键词（用于过滤爬取结果）
    - "大语言模型"
    - "计算机视觉"
  incremental: true       # 增量爬取（仅爬取新内容）
  data_retention_days: 365

# ---- 网关配置 ----
gateway:
  enabled_channels:
    - "cli"               # 命令行交互
    # - "telegram"        # 取消注释启用 Telegram
  host: "127.0.0.1"
  port: 8900
  security:
    auth_mode: "none"     # none / token / password
    token: ""
    rate_limit: 30        # 每分钟最大请求数

# ---- 交互系统配置 ----
interaction:
  wake_prefix: ["/"]              # 唤醒前缀（群聊中需以此开头才响应）
  friend_auto_wake: true           # 私聊自动唤醒（无需前缀）
  ignore_at_all: false             # 忽略@全体
  reply_prefix: ""                 # 回复前缀（如 "[Bot]"）
  reply_with_mention: false        # 回复时@发送者
  reply_with_quote: false          # 回复时引用原消息
  segmented_reply_enabled: false   # 分段回复（科研场景建议关闭）
  segmented_reply_words_threshold: 150  # 分段字数阈值
  segmented_reply_interval: [1.5, 3.5]  # 分段间隔范围（秒）

# ---- 数据库配置 ----
database:
  engine: "sqlite"        # sqlite / mysql / postgresql
  sqlite_path: "data/arh.db"
  wal_mode: true          # SQLite WAL 模式提升并发性能

# ---- 缓存配置 ----
redis:
  enabled: false
  url: "redis://localhost:6379/0"

# ---- 记忆系统 ----
memory:
  dir: "data/memory"
  auto_extract: true                # 自动从对话中提取记忆
  extract_interval_turns: 10        # 每 N 轮对话提取一次

# ---- 插件 ----
plugin:
  enabled: ["help", "daily_push"]
  disabled: []
  extra_dirs: []           # 自定义插件目录
```

### 2.3 环境变量替换

在 config.yaml 中可使用 `${VAR_NAME}` 引用环境变量：

```yaml
llm:
  api_key: "${ARH_LLM_API_KEY}"   # 从环境变量读取
  base_url: "${ARH_LLM_BASE_URL}" # 适用于兼容 OpenAI 接口的服务
```

- `$${VAR}` → 转义为字面 `${VAR}`
- 缺失的环境变量保持原样（不报错）

### 2.4 使用兼容 OpenAI 接口的服务

ARH 支持所有兼容 OpenAI API 的服务，只需修改 `base_url`：

```yaml
# DeepSeek
llm:
  provider: "openai"
  api_key: "${DEEPSEEK_API_KEY}"
  base_url: "https://api.deepseek.com/v1"
  model: "deepseek-chat"

# 通义千问（DashScope）
llm:
  provider: "openai"
  api_key: "${DASHSCOPE_API_KEY}"
  base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1"
  model: "qwen-plus"

# 本地 Ollama
llm:
  provider: "openai"
  api_key: "ollama"          # 任意值
  base_url: "http://localhost:11434/v1"
  model: "llama3"
```

---

## 3. 消息通道接入

### 3.1 CLI 通道（默认）

CLI 通道开箱即用，适合本地调试和快速体验。

```yaml
gateway:
  enabled_channels:
    - "cli"
```

启动后进入交互式命令行：

```
ARH> 你好
ARH> /搜索 transformer
ARH> /quit                  # 退出
```

**特性：** 支持 Markdown 输出、流式输出

### 3.2 Telegram 通道

#### 步骤 1: 创建 Bot

1. 在 Telegram 中搜索 `@BotFather`
2. 发送 `/newbot`，按提示创建 Bot
3. 获取 Bot Token（格式如 `123456:ABC-DEF...`）

#### 步骤 2: 获取用户 ID

1. 在 Telegram 中搜索 `@userinfobot`
2. 发送任意消息，获取你的数字用户 ID

#### 步骤 3: 配置

```yaml
gateway:
  enabled_channels:
    - "telegram"

telegram:
  token: "123456:ABC-DEF..."           # Bot Token
  allowed_users: [123456789]            # 允许的用户 ID（空列表=允许所有人）
  group_require_mention: true           # 群组中需@Bot才响应
  api_base_url: "https://api.telegram.org"  # 可替换为反代地址
```

#### 步骤 4: 启动

```bash
python main.py
```

**Telegram Bot 命令：**

| 命令 | 说明 |
|------|------|
| `/start` | 开始使用（等同 /help） |
| `/help` | 显示帮助 |
| `/search <关键词>` | 搜索论文 |
| `/recommend <领域>` | 推荐资源 |
| `/analyze <链接>` | 解析论文 |
| `/topic <方向>` | 选题调研 |
| `/trend <领域>` | 趋势分析 |
| `/daily` | 查看每日推送 |

**注意事项：**
- 国内服务器可能需要代理或反代才能访问 Telegram API
- `allowed_users` 为空列表时允许所有人使用（生产环境建议配置白名单）
- 群组中默认需要 @Bot 才会响应，设置 `group_require_mention: false` 可关闭

### 3.3 飞书通道（开发中）

```yaml
gateway:
  enabled_channels:
    - "feishu"

feishu:
  app_id: ""
  app_secret: ""
  verification_token: ""
  group_require_mention: false
```

> 飞书适配器当前为骨架实现，SDK 集成尚未完成。

### 3.4 微信通道（开发中）

```yaml
gateway:
  enabled_channels:
    - "wechat"

wechat:
  app_id: ""
  app_secret: ""
  token: ""
  webhook_mode: false
```

> 微信适配器当前为骨架实现，API 集成尚未完成。

### 3.5 多通道同时启用

ARH 支持同时启用多个通道：

```yaml
gateway:
  enabled_channels:
    - "cli"
    - "telegram"
```

所有通道共享同一个 Pipeline 处理链，消息统一通过 10 阶段处理。

---

## 4. 用户交互指南

### 4.1 指令模式

以 `/` 开头的指令，支持中英文：

| 指令 | 自然语言 | 说明 |
|------|---------|------|
| `/help` | "帮助"、"怎么用" | 显示帮助信息 |
| `/搜索 NLP` | "搜索NLP论文"、"帮我找NLP论文" | 搜索论文 |
| `/推荐 transformer` | "推荐transformer相关论文" | 推荐论文 |
| `/解析 https://arxiv.org/abs/...` | "解析这篇论文 https://..." | 解读论文 |
| `/选题 大语言模型` | "大语言模型有什么研究方向" | 选题建议 |
| `/趋势 AI` | "AI领域最新趋势" | 趋势分析 |
| `/推送` | "今日推送"、"每日推送" | 查看每日热点 |

### 4.2 自然语言模式

不需要 `/` 前缀，直接用自然语言对话。NLU 会通过正则匹配识别意图：

```
用户: "帮我搜索一下关于大语言模型的论文"
  → 意图: SEARCH_PAPER, confidence=0.8

用户: "我想了解一下计算机视觉的研究方向"
  → 意图: TOPIC_RESEARCH, confidence=0.8

用户: "今天天气怎么样"
  → 意图: CHAT, confidence=0.5 (兜底，进入LLM对话)
```

### 4.3 唤醒机制

在群聊中，ARH 默认需要被"唤醒"才会响应。唤醒条件（按优先级）：

| 条件 | 示例 | 说明 |
|------|------|------|
| @机器人 | `@ARHBot 你好` | 群聊中@机器人 |
| 唤醒前缀 | `/搜索 NLP` | 消息以 `/` 开头 |
| 回复机器人 | 回复Bot的消息 | 引用回复Bot的消息 |
| 私聊自动唤醒 | 直接私聊发消息 | 默认开启，可配置 |

**配置：**

```yaml
interaction:
  wake_prefix: ["/"]           # 唤醒前缀，可设置多个如 ["/", "!"]
  friend_auto_wake: true       # 私聊自动唤醒
```

### 4.4 多对话管理

ARH 支持同一用户创建多个独立对话，每个对话有独立的历史记录和人格绑定。

**通过 API 管理：**

```bash
# 列出所有对话
curl http://localhost:8900/api/conversations?session_id=api:DM:user1

# 新建对话
curl -X POST http://localhost:8900/api/conversations \
  -H "Content-Type: application/json" \
  -d '{"session_id": "api:DM:user1", "title": "NLP研究"}'

# 切换对话
curl -X POST http://localhost:8900/api/conversations/switch \
  -H "Content-Type: application/json" \
  -d '{"session_id": "api:DM:user1", "conversation_id": "conv-uuid-here"}'

# 删除对话
curl -X DELETE "http://localhost:8900/api/conversations/conv-uuid-here?session_id=api:DM:user1"
```

### 4.5 人格系统

ARH 内置 2 个人格，影响 AI 的回复风格和侧重点：

| 人格 | 名称 | 特点 |
|------|------|------|
| `default` | 通用助手 | 友好、知识渊博，适合日常对话 |
| `research` | 科研助手 | 严谨、专业，聚焦论文检索、领域分析、研究建议 |

**通过 API 管理人格：**

```bash
# 列出所有人格
curl http://localhost:8900/api/personas

# 创建自定义人格
curl -X POST http://localhost:8900/api/personas \
  -H "Content-Type: application/json" \
  -d '{
    "id": "coder",
    "name": "编程助手",
    "system_prompt": "你是一个专业的编程助手，擅长Python、Go、Rust等语言。",
    "description": "专注编程问题的AI助手"
  }'

# 更新人格
curl -X PUT http://localhost:8900/api/personas/coder \
  -H "Content-Type: application/json" \
  -d '{"name": "高级编程助手"}'
```

> 预置人格 `default` 和 `research` 不可删除。

### 4.6 记忆系统

ARH 具备双层记忆，能在对话中记住你的偏好和信息：

**自动记忆提取：** 当你在对话中提到以下内容，ARH 会自动记住：

| 说话模式 | 提取类别 | 示例 |
|---------|---------|------|
| "我喜欢..."、"我偏好..." | preference | `偏好: 用Python做研究` |
| "我研究..."、"我的领域是..." | research | `研究方向: 自然语言处理` |
| "我在做..."、"我的项目..." | project | `当前项目: AI科研助手` |
| "我决定..."、"以后请..." | decision | `决策: 用中文回复` |

**记忆存储位置：**
```
data/memory/
├── MEMORY.md                    # 全局记忆索引
├── 用户偏好.md                   # 全局记忆条目
└── users/
    └── {user_id}/
        ├── MEMORY.md             # 用户记忆索引
        └── 研究方向.md           # 用户记忆条目
```

**配置：**

```yaml
memory:
  dir: "data/memory"                    # 存储目录
  auto_extract: true                     # 自动提取记忆
  extract_interval_turns: 10             # 每N轮检查一次
```

---

## 5. API 接口手册

ARH 提供 RESTful API 服务，默认监听 `http://127.0.0.1:8900`。

### 5.1 通用接口

#### 健康检查

```
GET /api/health
```

```json
{"status": "ok", "service": "ARH"}
```

### 5.2 科研服务接口

#### 搜索论文

```
POST /api/search
Content-Type: application/json

{
  "query": "transformer",
  "field": "",      // 可选，领域过滤
  "limit": 10       // 可选，结果数量
}
```

#### 推荐论文

```
POST /api/recommend?field=NLP&limit=5
```

#### 推荐模型

```
POST /api/recommend/models?task=NLP&limit=5
```

#### 解析论文

```
POST /api/analyze
Content-Type: application/json

{
  "url": "https://arxiv.org/abs/2301.00001",
  "title": "",       // 可选
  "abstract": ""     // 可选
}
```

#### 选题调研

```
POST /api/topic
Content-Type: application/json

{
  "topic": "大语言模型",
  "generate_report": false   // true 生成完整报告
}
```

#### 趋势分析

```
POST /api/trend?field=AI
```

#### LLM 对话

```
POST /api/chat
Content-Type: application/json

{
  "message": "你好",
  "user_id": "api_user",    // 可选
  "channel": "api"           // 可选
}
```

### 5.3 爬虫接口

#### 触发爬取

```
GET /api/crawl                    # 爬取所有已启用平台
GET /api/crawl?platform=arxiv     # 爬取指定平台
```

### 5.4 配置接口

#### 获取配置

```
GET /api/config
```

> API Key 等敏感字段会被隐藏为 `***`

#### 更新用户配置

```
PUT /api/config
Content-Type: application/json

{
  "keywords": ["NLP", "LLM"],
  "focus_areas": ["计算机视觉"]
}
```

### 5.5 对话管理接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/conversations?session_id=xxx` | 列出对话 |
| POST | `/api/conversations` | 新建对话 |
| POST | `/api/conversations/switch` | 切换对话 |
| DELETE | `/api/conversations/{id}?session_id=xxx` | 删除对话 |

**新建对话请求体：**

```json
{
  "session_id": "api:DM:user1",
  "title": "NLP研究",
  "platform_id": "api"
}
```

**切换对话请求体：**

```json
{
  "session_id": "api:DM:user1",
  "conversation_id": "conv-uuid"
}
```

### 5.6 人格管理接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/personas` | 列出所有人格 |
| POST | `/api/personas` | 创建人格 |
| PUT | `/api/personas/{id}` | 更新人格 |

**创建人格请求体：**

```json
{
  "id": "coder",
  "name": "编程助手",
  "system_prompt": "你是一个专业的编程助手...",
  "description": "专注编程问题"
}
```

**更新人格请求体（仅传需更新的字段）：**

```json
{
  "name": "高级编程助手",
  "system_prompt": "更新后的提示词..."
}
```

---

## 6. 爬虫系统

### 6.1 支持的平台

| 平台 | 数据类型 | 说明 |
|------|---------|------|
| arXiv | 论文 | 通过 arXiv API 爬取，支持关键词过滤和增量爬取 |
| HuggingFace | 论文 | 从 HuggingFace Daily Papers 获取热门论文 |
| GitHub | 开源项目 | 从 GitHub Trending 获取热门项目，支持AI关键词过滤 |
| OpenReview | 会议论文 | 从 OpenReview 爬取 ICLR/NeurIPS/ICML 论文，5层回退策略 |

### 6.2 配置爬虫

```yaml
crawler:
  enabled_platforms:
    - "arxiv"
    - "huggingface"
    - "github"
    - "openreview"
  keywords:                    # 关键词过滤（标题/摘要中包含才算）
    - "大语言模型"
    - "transformer"
    - "强化学习"
  incremental: true           # 仅爬取新内容
```

### 6.3 手动触发爬取

```bash
# 爬取所有平台
curl http://localhost:8900/api/crawl

# 爬取指定平台
curl "http://localhost:8900/api/crawl?platform=arxiv"
curl "http://localhost:8900/api/crawl?platform=huggingface"
curl "http://localhost:8900/api/crawl?platform=github"
curl "http://localhost:8900/api/crawl?platform=openreview"
```

### 6.4 自动分类

爬取的论文/项目会自动进行 AI 领域分类：

| 分类 | 关键词 |
|------|--------|
| NLP | BERT, GPT, transformer, 语言模型, 文本生成 |
| CV | YOLO, ResNet, 图像识别, 目标检测, 图像分割 |
| 大语言模型 | LLM, ChatGPT, LLaMA, 大模型, 指令微调 |
| 强化学习 | PPO, DQN, 强化学习, 策略梯度 |
| 语音识别 | Whisper, 语音识别, TTS, 语音合成 |
| 多模态 | CLIP, 多模态, 视觉语言, 图文理解 |
| 其他 | 不在以上类别 |

### 6.5 数据存储

爬取的数据保存在 SQLite 数据库（默认 `data/arh.db`），包含以下表：

| 表 | 内容 |
|----|------|
| `papers` | 论文（arXiv, HuggingFace, OpenReview） |
| `models` | 开源模型（HuggingFace） |
| `projects` | 开源项目（GitHub Trending） |

每条记录的 `uid` 为 URL 的 MD5 哈希，用于增量去重。

---

## 7. 插件开发

### 7.1 插件结构

插件可以是单文件或目录：

```
# 单文件插件
plugins/
  my_plugin/
    plugin.py

# 目录插件
plugins/
  my_plugin/
    __init__.py     # 或 plugin.py
```

### 7.2 插件模板

```python
# plugins/my_plugin/plugin.py

from typing import Any, Dict, Optional
from arh.core.plugin import BasePlugin


class MyPlugin(BasePlugin):
    name = "my_plugin"                    # 插件名称（唯一标识）
    description = "我的自定义插件"          # 插件描述
    author = "Your Name"
    version = "1.0.0"

    async def on_load(self) -> None:
        """插件加载时调用"""
        # 初始化逻辑：注册定时任务、订阅事件等
        pass

    async def on_unload(self) -> None:
        """插件卸载时调用"""
        # 清理逻辑：移除定时任务等
        pass

    async def on_message(self, message: Dict[str, Any]) -> Optional[str]:
        """处理消息

        Args:
            message: 消息字典，包含 channel, user_id, chat_id,
                     content, is_group, message_id

        Returns:
            回复文本，返回 None 表示不处理
        """
        content = message.get("content", "")

        # 匹配特定内容
        if "hello" in content.lower():
            return "Hello! I'm ARH assistant."

        return None  # 不处理，传递给下一个插件
```

### 7.3 订阅事件

插件可以订阅 EventBus 事件：

```python
class MyPlugin(BasePlugin):
    async def on_load(self) -> None:
        # 订阅爬虫新论文事件
        self.subscribe_event("crawler.new_paper", self._on_new_paper)

    async def _on_new_paper(self, data: dict) -> None:
        """当爬取到新论文时触发"""
        title = data.get("title", "")
        # 处理逻辑...
```

可用事件：

| 事件 | 数据 | 说明 |
|------|------|------|
| `crawler.new_paper` | CrawlResult 字典 | 爬取到新论文 |
| `crawler.new_project` | CrawlResult 字典 | 爬取到新项目 |

### 7.4 注册定时任务

```python
from arh.core.scheduler import scheduler

class MyPlugin(BasePlugin):
    async def on_load(self) -> None:
        # 每小时执行
        scheduler.add_interval_job(
            self._hourly_task,
            job_id="my_hourly",
            hours=1,
        )

        # 每天 9:00 执行
        scheduler.add_cron_job(
            self._daily_task,
            job_id="my_daily",
            hour=9,
            minute=0,
        )

    async def on_unload(self) -> None:
        scheduler.remove_job("my_hourly")
        scheduler.remove_job("my_daily")
```

### 7.5 加载自定义插件

```yaml
plugin:
  enabled: ["help", "daily_push", "my_plugin"]
  extra_dirs:
    - "/path/to/my/plugins"    # 自定义插件目录
```

---

## 8. Docker 部署

### 8.1 使用 Docker Compose（推荐）

```bash
# 1. 准备配置文件
cp config.yaml.example config.yaml
cp .env.example .env

# 2. 编辑 .env
echo 'ARH_LLM_API_KEY=sk-your-key-here' > .env

# 3. 编辑 config.yaml（启用 Redis、配置通道等）

# 4. 启动
docker-compose up -d

# 5. 查看日志
docker-compose logs -f arh

# 6. 健康检查
curl http://localhost:8900/api/health
```

### 8.2 单独构建 Docker 镜像

```bash
# 构建
docker build -t arh:latest .

# 运行（仅 CLI）
docker run -it --rm \
  -v ./data:/app/data \
  -v ./config.yaml:/app/config.yaml:ro \
  -e ARH_LLM_API_KEY=sk-your-key \
  arh:latest

# 运行（带 API 服务）
docker run -d \
  -p 8900:8900 \
  -v ./data:/app/data \
  -v ./config.yaml:/app/config.yaml:ro \
  -e ARH_LLM_API_KEY=sk-your-key \
  arh:latest
```

### 8.3 数据持久化

Docker 部署时需要挂载以下目录：

| 容器路径 | 说明 | 建议 |
|---------|------|------|
| `/app/data` | 数据库、记忆文件 | 必须挂载 |
| `/app/logs` | 日志文件 | 建议挂载 |
| `/app/config.yaml` | 配置文件 | 只读挂载 |

### 8.4 健康检查

Docker 镜像内置健康检查（每30秒检测一次）：

```bash
# 手动检查
curl http://localhost:8900/api/health
# 期望返回: {"status": "ok", "service": "ARH"}
```

---

## 9. 数据管理

### 9.1 数据库

**默认 SQLite：**

```
data/arh.db
```

**切换到 MySQL/PostgreSQL：**

```yaml
database:
  engine: "mysql"
  url: "mysql+pymysql://user:pass@localhost:3306/arh"
```

> 切换数据库后需要重新爬取数据（表结构自动创建）。

### 9.2 记忆文件

```
data/memory/
├── MEMORY.md                    # 全局记忆索引
├── *.md                         # 全局记忆条目
└── users/{user_id}/             # 用户级记忆
    ├── MEMORY.md
    └── *.md
```

每个记忆文件格式为 YAML frontmatter + Markdown：

```markdown
---
name: 用户偏好
type: user
description: 用户的研究偏好
---

偏好: 使用 Python 做研究
研究方向: 自然语言处理
```

### 9.3 缓存

**默认内存缓存**（无需 Redis）：

应用重启后缓存失效。

**启用 Redis：**

```yaml
redis:
  enabled: true
  url: "redis://localhost:6379/0"
```

Redis 不可用时自动降级为内存缓存，不影响功能。

### 9.4 日志

日志输出到控制台和文件：

```
logs/
└── arh.log
```

调试模式开启后日志级别为 DEBUG：

```yaml
debug: true
# 或
ARH_DEBUG=true
```

---

## 10. 常见问题

### Q: 启动时提示 "对话功能需要配置 LLM 后使用"

**A:** 需要配置 LLM API Key。编辑 `.env` 文件：

```bash
echo 'ARH_LLM_API_KEY=sk-your-key-here' >> .env
```

或在 `config.yaml` 中直接设置（不推荐，有泄露风险）：

```yaml
llm:
  api_key: "sk-your-key-here"
```

### Q: 如何使用 DeepSeek / 通义千问 / 本地模型？

**A:** ARH 使用 OpenAI 兼容接口，只需修改 `base_url` 和 `model`：

```yaml
llm:
  provider: "openai"
  api_key: "${DEEPSEEK_API_KEY}"
  base_url: "https://api.deepseek.com/v1"
  model: "deepseek-chat"
```

### Q: Telegram Bot 连接超时

**A:** 国内服务器需配置代理或 API 反代：

```yaml
telegram:
  api_base_url: "https://your-proxy.example.com"  # 反代地址
```

### Q: OpenReview 爬虫返回空结果

**A:** OpenReview API 有 IP 访问限制，部分服务器 IP 被拒绝（返回 403）。这是 OpenReview 的服务端限制，不是代码问题。可尝试：
- 更换服务器 IP
- 使用代理
- 等待 OpenReview 开放访问

### Q: 如何查看爬取到的数据？

**A:** 通过 API 或直接查询数据库：

```bash
# API 方式
curl http://localhost:8900/api/search -X POST \
  -H "Content-Type: application/json" \
  -d '{"query": "transformer", "limit": 10}'

# SQLite 方式
sqlite3 data/arh.db "SELECT title, source, sub_category FROM papers LIMIT 10;"
```

### Q: 如何添加自定义关键词过滤？

**A:** 修改 `config.yaml` 的 `crawler.keywords`：

```yaml
crawler:
  keywords:
    - "大语言模型"
    - "你的自定义关键词"
```

或通过 API 更新：

```bash
curl -X PUT http://localhost:8900/api/config \
  -H "Content-Type: application/json" \
  -d '{"keywords": ["大语言模型", "自定义关键词"]}'
```

### Q: 群聊中 Bot 不响应？

**A:** 检查以下配置：

1. 确认通道已启用并正确配置
2. 群聊中默认需要 `@Bot` 或使用 `/` 前缀唤醒
3. 如需群聊自由对话，配置：

```yaml
interaction:
  friend_auto_wake: true     # 对群聊不适用
  # 群聊中可通过 @提及 或 唤醒前缀 触发
```

### Q: 如何清空对话历史？

**A:** 通过 API 删除对话：

```bash
# 删除指定对话
curl -X DELETE "http://localhost:8900/api/conversations/{conv_id}?session_id=api:DM:user1"
```

删除后下次发消息会自动创建新对话。

### Q: 如何切换 AI 人格？

**A:** 当前人格切换仅通过 API：

```bash
# 查看可用人格
curl http://localhost:8900/api/personas

# 人格在创建对话时绑定，后续将支持对话中切换
```

### Q: 数据库文件过大怎么办？

**A:**

```bash
# SQLite 数据库优化
sqlite3 data/arh.db "VACUUM;"

# 清理旧数据（保留最近 90 天）
sqlite3 data/arh.db "DELETE FROM papers WHERE crawled_at < datetime('now', '-90 days');"
sqlite3 data/arh.db "VACUUM;"
```

### Q: 如何重置所有数据？

**A:**

```bash
# 停止 ARH
# 删除数据目录
rm -rf data/

# 重启 ARH，数据库和记忆会自动重建
python main.py
```
