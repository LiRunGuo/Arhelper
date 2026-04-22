# ARH — AI Research Helper 架构文档

> 版本: 0.1.0-alpha | 更新日期: 2026-04-09

---

## 1. 项目概述

ARH（AI Research Helper）是一个开源 AI 科研助手框架，旨在为科研工作者提供论文检索、研究推荐、趋势分析、论文解读等一站式 AI 辅助服务。

### 1.1 设计理念

| 理念 | 来源 | 体现 |
|------|------|------|
| 洋葱模型 Pipeline | AstrBot | 10阶段递归AsyncGenerator，Stage支持前置/后置处理 |
| 组合式适配器 | OpenClaw | BaseAdapter + 6个Mixin按需组合，声明式能力描述 |
| 双层记忆系统 | Claude Code | PersistentMemory（文件持久化）+ SessionMemory（会话短期） |
| 多对话管理 | AstrBot ConversationManager | Session→多Conversation，DB持久化，CRUD切换 |
| 人格系统 | AstrBot PersonaManager | 多人格系统提示词，对话级绑定 |

### 1.2 技术栈

| 层面 | 技术 |
|------|------|
| 语言 | Python 3.10+ |
| Web框架 | FastAPI + Uvicorn |
| ORM | SQLAlchemy |
| 数据库 | SQLite（默认，支持MySQL/PostgreSQL） |
| 缓存 | Redis（可选，自动降级为内存缓存） |
| 配置 | Pydantic + YAML + 环境变量 |
| 调度 | APScheduler |
| LLM | OpenAI SDK（默认，预留Anthropic/Ollama） |
| HTTP | httpx（爬虫） |

---

## 2. 系统架构总览

```
┌─────────────────────────────────────────────────────────────────┐
│                        用户接入层                                │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐       │
│  │   CLI    │  │ Telegram │  │  飞书    │  │  微信    │  API   │
│  │ Adapter  │  │ Adapter  │  │ Adapter  │  │ Adapter  │        │
│  └────┬─────┘  └────┬─────┘  └────┬─────┘  └────┬─────┘       │
│       │              │              │              │             │
│       └──────────────┴──────────────┴──────────────┘             │
│                              │                                    │
│                     UnifiedMessage                                │
│                              │                                    │
├──────────────────────────────┼────────────────────────────────────┤
│                        交互处理层                                 │
│                              ▼                                    │
│  ┌─────────────────────────────────────────────────────────────┐ │
│  │              Pipeline（10阶段洋葱模型）                      │ │
│  │                                                              │ │
│  │  ① WakingCheck ──② WhitelistCheck ──③ RateLimit ──          │ │
│  │  ④ NLU ──⑤ PluginDispatch ──⑥ IntentHandle ──              │ │
│  │  ⑦ MemoryInject ──⑧ LLMChat ──⑨ ResultDecorate ──          │ │
│  │  ⑩ Respond                                                   │ │
│  └─────────────────────────────────────────────────────────────┘ │
│       │              │              │              │             │
│       ▼              ▼              ▼              ▼             │
│  ┌─────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐        │
│  │   NLU   │  │  Persona  │  │  Memory  │  │ Context  │        │
│  │  Engine │  │  Manager  │  │  Manager │  │  Manager │        │
│  └─────────┘  └──────────┘  └──────────┘  └──────────┘        │
│                                                                  │
├──────────────────────────────────────────────────────────────────┤
│                        业务服务层                                 │
│                                                                  │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐          │
│  │  Recommender │  │   Advisor    │  │   Analyzer   │          │
│  │  论文推荐    │  │   选题建议   │  │   论文解读   │          │
│  └──────────────┘  └──────────────┘  └──────────────┘          │
│  ┌──────────────┐  ┌──────────────────────────────────┐        │
│  │   Tracker    │  │         Processor                 │        │
│  │   趋势分析  │  │  Classifier / Summarizer /         │        │
│  └──────────────┘  │  Deduplicator / Extractor         │        │
│                     └──────────────────────────────────┘        │
│                                                                  │
├──────────────────────────────────────────────────────────────────┤
│                        数据采集层                                 │
│                                                                  │
│  ┌──────────┐ ┌────────────┐ ┌──────────┐ ┌────────────┐       │
│  │  Arxiv   │ │ HuggingFace│ │  GitHub  │ │ OpenReview │       │
│  │ Crawler  │ │  Crawler   │ │ Crawler  │ │  Crawler   │       │
│  └────┬─────┘ └─────┬──────┘ └────┬─────┘ └─────┬──────┘       │
│       └──────────────┴─────────────┴──────────────┘             │
│                         CrawlScheduler                           │
│                                                                  │
├──────────────────────────────────────────────────────────────────┤
│                        数据存储层                                 │
│                                                                  │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐       │
│  │ Database │  │  Cache   │  │  Memory  │  │ EventBus │       │
│  │ (SQLAlchemy)│ │(Redis/Mem)│ │ (文件系统)│ │ (Pub/Sub)│       │
│  └──────────┘  └──────────┘  └──────────┘  └──────────┘       │
│                                                                  │
├──────────────────────────────────────────────────────────────────┤
│                        LLM 服务层                                 │
│                                                                  │
│  ┌──────────────────────────────────────────────────────────┐   │
│  │                    LLMRegistry                            │   │
│  │  ┌──────────┐  ┌──────────┐  ┌──────────┐               │   │
│  │  │  OpenAI  │  │Anthropic │  │  Ollama  │               │   │
│  │  │ Provider │  │ Provider │  │ Provider │               │   │
│  │  └──────────┘  └──────────┘  └──────────┘               │   │
│  └──────────────────────────────────────────────────────────┘   │
└──────────────────────────────────────────────────────────────────┘
```

---

## 3. 目录结构

```
arh/
├── main.py                          # 入口
├── test_modules.py                  # 模块测试（161项）
├── arh/
│   ├── __init__.py                  # 版本号
│   ├── core/                        # 核心框架
│   │   ├── app.py                   # ARHApp 主应用
│   │   ├── config.py                # 配置系统（Pydantic + YAML + 环境变量）
│   │   ├── events.py                # EventBus 异步事件总线
│   │   ├── logger.py                # 日志
│   │   ├── scheduler.py             # APScheduler 调度器
│   │   ├── plugin.py                # 插件框架
│   │   └── pipeline/                # 消息处理管线
│   │       ├── __init__.py          # 重导出
│   │       ├── core.py              # Pipeline + PipelineEvent + 8个内置Stage
│   │       ├── waking_check.py      # WakingCheckStage
│   │       ├── memory_inject.py     # MemoryInjectStage
│   │       └── result_decorate.py   # ResultDecorateStage（洋葱模型）
│   ├── gateway/                     # 网关/接入层
│   │   ├── base.py                  # BaseAdapter + UnifiedMessage + 6个Mixin
│   │   ├── api.py                   # FastAPI REST API（17个端点）
│   │   ├── message_components.py    # MessageChain 消息链
│   │   ├── registry.py              # AdapterRegistry
│   │   ├── cli/                     # CLI 适配器（完整）
│   │   ├── telegram/                # Telegram 适配器（完整）
│   │   ├── feishu/                  # 飞书适配器（骨架）
│   │   └── wechat/                  # 微信适配器（骨架）
│   ├── interaction/                 # 交互系统
│   │   ├── nlu.py                   # 自然语言理解（指令+自然语言）
│   │   ├── context.py               # ConversationContext + ContextManager
│   │   ├── memory.py                # 双层记忆（PersistentMemory + SessionMemory）
│   │   ├── persona.py               # PersonaManager 人格管理
│   │   └── auto_memory.py           # AutoMemoryExtractor 自动记忆提取
│   ├── llm/                         # LLM 接入层
│   │   ├── base.py                  # BaseLLMProvider + LLMResponse
│   │   ├── prompt.py                # PromptTemplates（7个模板）
│   │   ├── registry.py              # LLMRegistry
│   │   └── providers/
│   │       ├── openai_provider.py   # OpenAI（完整）
│   │       ├── anthropic_provider.py# Anthropic（骨架）
│   │       └── ollama_provider.py   # Ollama（骨架）
│   ├── data/                        # 数据层
│   │   ├── database.py              # DatabaseManager（SQLAlchemy）
│   │   ├── models.py                # 7个ORM模型
│   │   ├── repository.py            # 3个Repository
│   │   ├── cache.py                 # CacheManager（Redis + MemoryCache）
│   │   └── conversation.py          # ConversationManager 多对话管理
│   ├── crawler/                     # 爬虫层
│   │   ├── base.py                  # BaseCrawler + CrawlResult
│   │   ├── scheduler.py             # CrawlScheduler
│   │   ├── arxiv/                   # ArxivCrawler（完整）
│   │   ├── huggingface/             # HuggingFaceCrawler（完整）
│   │   ├── github/                  # GithubTrendingCrawler（完整）
│   │   └── openreview/              # OpenReviewCrawler（完整，多层回退）
│   ├── research/                    # 科研服务层
│   │   ├── recommender.py           # Recommender（骨架，返回空列表）
│   │   ├── advisor.py               # TopicAdvisor（LLM驱动）
│   │   ├── analyzer.py              # PaperAnalyzer（LLM驱动）
│   │   └── tracker.py               # TrendTracker（部分，LLM驱动）
│   ├── processor/                   # 数据处理层
│   │   ├── classifier.py            # Classifier 关键词领域分类
│   │   ├── deduplicator.py          # Deduplicator URL哈希去重
│   │   ├── summarizer.py            # Summarizer LLM摘要
│   │   └── extractor.py             # KeywordExtractor 关键词提取
│   ├── plugins/                     # 内置插件
│   │   ├── help/                    # HelpPlugin
│   │   └── daily_push/              # DailyPushPlugin
│   └── utils/
│       └── __init__.py
```

---

## 4. 核心模块详解

### 4.1 应用主类 — ARHApp

`arh/core/app.py`

ARHApp 是整个系统的编排器，管理所有模块的生命周期。

**初始化流程（10步）：**

```
① 加载配置 ──→ ② 初始化数据库 ──→ ③ 初始化缓存 ──→ ④ 初始化记忆
                                                      │
⑤ 注册LLM提供商 ←─ ⑥ 注册适配器 ←──────────────────────┘
      │
⑦ 初始化适配器 + 注册回调
      │
⑧ 加载插件 + ⑧.5注册爬虫 + ⑧.6初始化ConversationManager + ⑧.7初始化PersonaManager
      │
⑨ 构建10阶段Pipeline ──→ ⑩ 启动调度器
```

**消息处理流程：**
```
适配器收到消息 → commit_event(UnifiedMessage) → _on_message() → PipelineEvent → Pipeline.execute() → 返回reply
```

**启动流程：**
```
ARHApp.start() → FastAPI(uvicorn) + 所有适配器.start_listening() → asyncio.gather 并发运行
```

---

### 4.2 消息处理 Pipeline — 洋葱模型

`arh/core/pipeline/`

#### 4.2.1 洋葱模型核心

参考 AstrBot 的 `PipelineScheduler._process_stages()`，使用递归 + AsyncGenerator 实现：

```python
async def _process_stages(event, from_stage=0):
    for i in range(from_stage, len(stages)):
        coroutine = stage.process(event)
        if isinstance(coroutine, AsyncGenerator):
            async for _ in coroutine:       # yield = 暂停点
                await _process_stages(event, i + 1)  # 递归执行后续Stage
                # yield 后 = 后置处理
        else:
            await coroutine                  # 普通Stage直接执行
```

**执行顺序示意：**
```
Stage A (AsyncGen)   Stage B (bool)   Stage C (AsyncGen)
    │                    │                  │
    ├── pre ──┐          │            ├── pre ──┐
    │         │          │            │         │
    │     yield ──────► B.process() ──► yield ──┘
    │         │                        │
    │     ◄── post ◄─────────────── post ──┘
    │
    └── done
```

#### 4.2.2 PipelineEvent

贯穿所有 Stage 的事件对象：

| 字段 | 类型 | 说明 |
|------|------|------|
| `message` | UnifiedMessage | 原始消息 |
| `intent` | ParsedIntent | NLU解析结果 |
| `reply` | str | 纯文本回复 |
| `reply_chain` | MessageChain | 富文本回复 |
| `stop_propagation` | bool | 是否中断传播 |
| `is_wake` | bool | 是否被唤醒 |
| `result_content_type` | str | "text" / "streaming" / "streaming_finish" |
| `metadata` | dict | Stage间传递数据 |

**辅助方法：**
- `reply_text` — 属性，优先从reply_chain提取，回退到reply
- `set_reply(text)` — 设置纯文本回复
- `set_reply_chain(chain)` — 设置消息链回复

#### 4.2.3 10阶段详细说明

| # | Stage | 文件 | 返回类型 | 说明 |
|---|-------|------|----------|------|
| 1 | WakingCheckStage | `waking_check.py` | bool | 唤醒检查：@提及 / 唤醒前缀 / 回复机器人 / 私聊自动唤醒 |
| 2 | WhitelistCheckStage | `core.py` | bool | 白名单检查（当前为空实现） |
| 3 | RateLimitStage | `core.py` | bool | 频率限制，默认30次/分钟/用户 |
| 4 | NLUStage | `core.py` | bool | 自然语言理解，解析意图 |
| 5 | PluginDispatchStage | `core.py` | bool | 插件消息分发，插件回复则中断 |
| 6 | IntentHandleStage | `core.py` | bool | 意图路由到科研模块 |
| 7 | MemoryInjectStage | `memory_inject.py` | bool | 注入记忆上下文到metadata |
| 8 | LLMChatStage | `core.py` | bool/AsyncGen | LLM对话（兜底），支持流式 |
| 9 | ResultDecorateStage | `result_decorate.py` | AsyncGen | 洋葱模型：回复前缀/@提及/分段 |
| 10 | RespondStage | `core.py` | bool | 通过适配器发送回复 |

---

### 4.3 网关接入层 — Gateway

`arh/gateway/`

#### 4.3.1 适配器组合式设计

```
BaseAdapter (ABC)              ← 必须实现：init / start_listening / stop_listening / capabilities
  ├── OutboundMixin            ← 可选：send_message / send_media / send_formatted
  ├── StreamingMixin           ← 可选：send_streaming_start / chunk / end
  ├── GroupMixin               ← 可选：require_mention / get_group_intro_hint
  ├── SecurityMixin            ← 可选：check_dm_allowed / check_group_allowed
  ├── WebhookMixin             ← 可选：handle_webhook
  └── MessageNormalizeMixin    ← 可选：normalize_message
```

**能力声明：** `ChannelCapabilities` 声明式描述通道能力（streaming/media/markdown/webhook等）

#### 4.3.2 适配器实现状态

| 适配器 | 实现的Mixin | 状态 |
|--------|------------|------|
| CLIAdapter | OutboundMixin, StreamingMixin | 完整 |
| TelegramAdapter | OutboundMixin, GroupMixin, SecurityMixin | 完整 |
| FeishuAdapter | OutboundMixin, GroupMixin, SecurityMixin | 骨架 |
| WechatAdapter | OutboundMixin, WebhookMixin | 骨架 |

#### 4.3.3 UnifiedMessage 统一消息

| 字段 | 说明 |
|------|------|
| `channel` | 来源通道（cli/telegram/feishu/wechat） |
| `user_id` | 用户ID |
| `chat_id` | 会话ID |
| `content` | 文本内容 |
| `is_group` | 是否群聊 |
| `message_chain` | 解析后的消息链 |
| `at_user_ids` | @了谁 |
| `is_reply_to_bot` | 是否回复机器人 |
| `wake_prefix` | 匹配到的唤醒前缀 |
| `unified_msg_origin` | `"channel:GROUP/DM:chat_id"` |

#### 4.3.4 MessageChain 消息链

6种组件：`Plain` / `Image` / `At` / `Reply` / `Record` / `File`

```python
chain = MessageChain()
chain.add_plain("你好").add_at("user123").add_plain("，请查看")
chain.to_plain_text()  # → "你好@user123，请查看"
```

支持序列化/反序列化：`to_dict_list()` / `from_dict_list()`

#### 4.3.5 REST API 端点

| 类别 | 端点 | 说明 |
|------|------|------|
| 通用 | `GET /api/health` | 健康检查 |
| 科研 | `POST /api/search` | 搜索论文 |
| 科研 | `POST /api/recommend` | 推荐论文 |
| 科研 | `POST /api/recommend/models` | 推荐模型 |
| 科研 | `POST /api/analyze` | 论文解读 |
| 科研 | `POST /api/topic` | 选题调研 |
| 科研 | `POST /api/trend` | 趋势分析 |
| 对话 | `POST /api/chat` | LLM对话 |
| 爬虫 | `GET /api/crawl` | 触发爬取 |
| 配置 | `GET /api/config` | 获取配置 |
| 配置 | `PUT /api/config` | 更新配置 |
| 对话管理 | `GET /api/conversations` | 列出对话 |
| 对话管理 | `POST /api/conversations` | 新建对话 |
| 对话管理 | `POST /api/conversations/switch` | 切换对话 |
| 对话管理 | `DELETE /api/conversations/{id}` | 删除对话 |
| 人格 | `GET /api/personas` | 列出人格 |
| 人格 | `POST /api/personas` | 创建人格 |
| 人格 | `PUT /api/personas/{id}` | 更新人格 |

---

### 4.4 交互系统

`arh/interaction/`

#### 4.4.1 NLU 自然语言理解

双模式解析：

**指令模式**（以 `/` 开头）：
```
/help          → Intent.HELP
/search NLP    → Intent.SEARCH_PAPER, params={query: "NLP"}
/推荐 transformer → Intent.RECOMMEND_PAPER
```

**自然语言模式**（正则匹配）：
```
"帮我搜索NLP论文"    → Intent.SEARCH_PAPER (confidence=0.8)
"今天天气怎么样"      → Intent.CHAT (confidence=0.5, 兜底)
```

支持11种意图：UNKNOWN / HELP / SEARCH_PAPER / RECOMMEND_PAPER / ANALYZE_PAPER / TOPIC_RESEARCH / TREND_ANALYSIS / DAILY_PUSH / FAVORITE / SET_CONFIG / CHAT

#### 4.4.2 双层记忆系统

```
MemoryManager
├── PersistentMemory（持久层）
│   ├── 全局记忆：data/memory/MEMORY.md + *.md
│   └── 用户记忆：data/memory/users/{user_id}/MEMORY.md + *.md
│       存储格式：YAML frontmatter + Markdown body
│       检索方式：关键词搜索 + 格式化上下文注入
│
└── SessionMemory（会话层）
    ├── current_task         当前任务
    ├── task_specification   任务规格
    ├── files_and_functions  相关文件
    ├── key_results          关键结果
    ├── errors_and_corrections 错误与修正
    ├── learnings            学到的知识
    └── worklog              操作日志
```

**记忆注入流程：**
```
MemoryInjectStage.process()
  → PersistentMemory.get_relevant_context(query, user_id)
  → SessionMemory.to_context_string()
  → 合并 → event.metadata["memory_context"]
  → LLMChatStage 追加到 system_prompt
```

#### 4.4.3 AutoMemoryExtractor 自动记忆提取

8个正则模式，5个类别：

| 类别 | 模式示例 | 提取结果 |
|------|---------|---------|
| preference | "我喜欢Python" | `偏好: Python` |
| research | "我研究方向是NLP" | `研究方向: NLP` |
| project | "我在做AI助手" | `当前项目: AI助手` |
| decision | "以后请用中文回复" | `决策: 用中文回复` |
| identity | "我是博士生" | `身份: 博士生` |

#### 4.4.4 PersonaManager 人格管理

2个预置人格：

| ID | 名称 | 场景 |
|----|------|------|
| `default` | 通用助手 | 日常对话，通用问题解答 |
| `research` | 科研助手 | 论文检索，领域分析，研究建议，学术表达 |

解析优先级：显式指定 persona_id > Conversation.persona_id > default

#### 4.4.5 ConversationManager 多对话管理

```
Session (unified_msg_origin)
  ├── Conversation 1 (active)  ← 当前活跃
  ├── Conversation 2
  └── Conversation 3
```

- 每个Session可有多个Conversation
- 同一时刻只有一个active
- 新建对话时旧的自动deactivate
- 历史消息存储为JSON数组 `[{role, content}, ...]`

---

### 4.5 LLM 接入层

`arh/llm/`

#### 4.5.1 架构

```
LLMRegistry (auto_discover)
  ├── OpenAIProvider     — 完整，支持 chat() + chat_stream()
  ├── AnthropicProvider  — 骨架 (NotImplementedError)
  └── OllamaProvider     — 骨架 (NotImplementedError)
```

#### 4.5.2 BaseLLMProvider 接口

```python
class BaseLLMProvider(ABC):
    async chat(messages, model, temperature, max_tokens) → LLMResponse
    async chat_stream(messages, ...) → AsyncGenerator[str, None]
    async summarize(text, max_length) → str
    async extract_keywords(text, top_k) → List[str]
```

#### 4.5.3 PromptTemplates

7个预置模板：

| 模板 | 用途 |
|------|------|
| SYSTEM_PROMPT | 默认ARH人格 |
| PAPER_SUMMARY | 论文摘要 |
| TOPIC_RESEARCH | 选题建议 |
| RESEARCH_REPORT | 研究报告 |
| PAPER_ANALYSIS | 论文解读 |
| TREND_ANALYSIS | 趋势分析 |
| CLASSIFICATION | 领域分类 |

#### 4.5.4 LLM 在 Pipeline 中的使用

```
LLMChatStage._process_normal():
  1. 获取 ConversationManager 或 ContextManager 的历史
  2. 构建 system_prompt（人格 + 记忆上下文）
  3. provider.chat(messages) → LLMResponse
  4. 保存上下文（ConversationManager 或 ContextManager）
  5. 设置 event.reply

TopicAdvisor / PaperAnalyzer / TrendTracker:
  直接调用 llm_registry.get(provider).chat() + 对应 PromptTemplate
```

---

### 4.6 爬虫层

`arh/crawler/`

#### 4.6.1 统一架构

```
BaseCrawler (ABC)
  ├── source_name: str      平台标识
  ├── category: str         结果类型（paper/model/project）
  ├── crawl() → List[CrawlResult]  爬取（抽象方法）
  ├── filter_by_keywords()  关键词过滤
  └── crawl_and_save(db)    爬取+分类+去重+持久化

CrawlResult
  ├── source, category, title, url
  ├── abstract, authors, keywords, metadata
  └── uid (URL的MD5哈希，用于去重)

CrawlScheduler
  ├── register/unregister    注册爬虫
  ├── crawl_all()           并行执行所有已注册爬虫
  ├── crawl_one(source)     执行单个爬虫
  └── 发布 EventBus 事件    crawler.new_paper / crawler.new_project
```

#### 4.6.2 四个爬虫详情

| 爬虫 | 数据源 | 策略 | 特殊处理 |
|------|--------|------|---------|
| ArxivCrawler | arXiv API | `arxiv` SDK，支持增量 | retry+backoff，max_results控制 |
| HuggingFaceCrawler | `/api/daily_papers` | httpx，多天分页 | upvotes提取，60s超时 |
| GithubTrendingCrawler | GitHub Trending HTML | 自定义HTMLParser | AI语言/关键词过滤 |
| OpenReviewCrawler | OpenReview API v2/v1 + HTML | 5层回退策略 | venue映射，API受限时降级 |

**OpenReview 5层回退：**
```
API v2 (content.venueid) → API v2 (content.venue) → API v2 (invitation)
  → API v1 → HTML解析 + API丰富化
```

---

### 4.7 数据层

`arh/data/`

#### 4.7.1 ORM 模型

| 模型 | 表名 | 核心字段 |
|------|------|---------|
| Paper | papers | uid, title, url, abstract, authors(JSON), keywords(JSON), source, sub_category, is_favorited |
| Model | models | uid, name, url, downloads, likes, tags(JSON), source, sub_category |
| Project | projects | uid, name, url, stars, forks, language, tags(JSON), source |
| UserConfig | user_configs | user_id(PK), keywords(JSON), focus_areas(JSON), push_frequency |
| InteractionRecord | interaction_records | id(auto), user_id, channel, query, response, intent |
| Conversation | conversations | id(UUID), user_id, title, persona_id, history(JSON), is_active |
| Persona | personas | id(PK), name, system_prompt, description, is_default |

#### 4.7.2 Repository 模式

```
PaperRepository       → save(upsert), get_by_uid, search, get_recent, toggle_favorite, count
InteractionRepository → record, get_recent
UserConfigRepository  → get_or_create, update_keywords, update_focus_areas
```

#### 4.7.3 缓存架构

```
CacheManager
  ├── Redis 启用时 → redis.asyncio
  └── Redis 失败/未启用 → MemoryCache（字典 + TTL）
```

---

### 4.8 插件系统

`arh/core/plugin.py` + `arh/plugins/`

#### 插件生命周期

```
BasePlugin
  ├── on_load()           初始化
  ├── on_message(msg) → Optional[str]  处理消息
  ├── subscribe_event()   订阅EventBus事件
  └── on_unload()         清理（自动取消事件订阅）
```

#### 插件发现

PluginLoader 扫描目录，使用 `importlib.util` 动态加载：
- 单文件插件：`plugin.py`
- 目录插件：`plugin.py` 或 `__init__.py`

#### 内置插件

| 插件 | 说明 |
|------|------|
| HelpPlugin | 响应 /help，展示命令列表和已加载插件 |
| DailyPushPlugin | 注册每日8:00定时任务，响应 /daily_push |

---

### 4.9 配置系统

`arh/core/config.py`

#### 配置层次

```
环境变量 (最高优先级)
  ARH_LLM_API_KEY, ARH_LLM_BASE_URL, ARH_LLM_MODEL, ARH_GATEWAY_PORT, ARH_GATEWAY_TOKEN
    ↓
config.yaml
    ↓
Pydantic 默认值 (最低优先级)
```

#### 配置模型树

```
ARHConfig
├── app_name, debug, command_prefix, language
├── llm: LLMProviderConfig
│   ├── provider, api_key, base_url, model, temperature, max_tokens
│   ├── fallback: LLMFallbackConfig (enabled, fallback_models, cooldown)
│   └── security: LLMSecurityConfig (max_context_tokens, auto_compact_threshold)
├── crawler: CrawlerConfig
│   ├── enabled_platforms, keywords, incremental, data_retention_days
│   └── arxiv/huggingface/github/openreview_frequency
├── gateway: GatewayConfig
│   ├── enabled_channels, host, port
│   └── security: GatewaySecurityConfig (auth_mode, token, rate_limit)
├── telegram / feishu / wechat: ChannelConfigs
├── database: DatabaseConfig (engine, sqlite_path, url, wal_mode)
├── redis: RedisConfig (enabled, url)
├── plugin: PluginConfig (enabled, disabled, extra_dirs)
├── memory: MemoryConfig (dir, max_index_lines, auto_extract, extract_interval)
└── interaction: InteractionConfig
    ├── wake_prefix, friend_auto_wake, ignore_at_all
    ├── reply_prefix, reply_with_mention, reply_with_quote
    └── segmented_reply_enabled/words_threshold/interval
```

#### 特殊机制

- **环境变量替换**：`${VAR_NAME}` 在 YAML 值中被替换，`$${...}` 转义为字面值，缺失变量保持原样
- **完整性检查**：`check_config_integrity()` 递归补全缺失配置项，保留多余项

---

## 5. 数据流详解

### 5.1 消息处理主流程

```
用户发送消息
    │
    ▼
Adapter._message_handler(raw_msg)
    │ normalize_message() → UnifiedMessage
    │
    ▼
ARHApp._on_message(unified_msg)
    │ PipelineEvent(message=unified_msg)
    │
    ▼
Pipeline.execute(event)
    │
    ├── ① WakingCheckStage
    │     检查是否满足唤醒条件
    │     不满足 → stop_propagation = True → 结束
    │     满足 → event.is_wake = True → 继续
    │
    ├── ② WhitelistCheckStage
    │     检查用户/群组权限（当前空实现，始终通过）
    │
    ├── ③ RateLimitStage
    │     检查频率限制
    │     超限 → event.reply = "请求过于频繁" → 结束
    │
    ├── ④ NLUStage
    │     nlu.parse(content) → ParsedIntent
    │     event.intent = result
    │
    ├── ⑤ PluginDispatchStage
    │     plugin_loader.dispatch_message(msg_dict)
    │     插件回复 → event.reply = reply → 结束
    │     无回复 → 继续
    │
    ├── ⑥ IntentHandleStage
    │     根据 intent 路由：
    │     SEARCH_PAPER → recommender.recommend_papers()
    │     TOPIC_RESEARCH → topic_advisor.suggest()
    │     ANALYZE_PAPER → paper_analyzer.analyze()
    │     TREND_ANALYSIS → trend_tracker.analyze_trend()
    │     其他 → 继续
    │
    ├── ⑦ MemoryInjectStage
    │     获取持久记忆 + 会话记忆
    │     event.metadata["memory_context"] = 合并后的上下文
    │
    ├── ⑧ LLMChatStage
    │     获取对话历史（ConversationManager 或 ContextManager）
    │     构建 messages: [system_prompt+memory_context] + history + [user]
    │     provider.chat(messages) → response
    │     event.set_reply(response.content)
    │     保存上下文
    │
    ├── ⑨ ResultDecorateStage（洋葱模型）
    │     前置：触发 on_decorating_result 钩子
    │     [后续Stage在此执行]
    │     后置：添加回复前缀、@提及、分段拆分
    │
    └── ⑩ RespondStage
          通过适配器发送回复
          支持分段发送（分段间有延迟）
          支持流式输出（StreamingMixin）
```

### 5.2 爬虫数据流

```
CrawlScheduler.crawl_all()
    │ asyncio.gather 并行执行
    ▼
Crawler.crawl() → List[CrawlResult]
    │
    ├── filter_by_keywords()  关键词过滤
    │
    ▼
Crawler.crawl_and_save(db)
    │
    ├── CrawlResult.uid 计算 → 去重
    ├── Classifier.classify_domain() → sub_category 分类
    ├── PaperRepository.save() → 持久化
    │
    └── EventBus.publish("crawler.new_paper", result)
          → 插件/其他模块可订阅
```

### 5.3 API 请求流

```
HTTP Request
    │
    ▼
FastAPI Route Handler
    │ 直接调用底层模块（不经过Pipeline）
    │
    ├── /api/search → Recommender.recommend_papers()
    ├── /api/chat → NLU.parse() → LLMProvider.chat()
    ├── /api/crawl → CrawlScheduler.crawl_one/all()
    ├── /api/conversations → ConversationManager.*
    └── /api/personas → PersonaManager.*
```

---

## 6. 模块依赖关系

```
main.py
  └→ core/app.py (ARHApp)
       ├→ core/config.py
       ├→ core/events.py (EventBus)
       ├→ core/scheduler.py (APScheduler)
       ├→ core/plugin.py (PluginLoader)
       │    └→ plugins/* (HelpPlugin, DailyPushPlugin)
       ├→ core/pipeline/ (Pipeline + 10 Stages)
       │    ├→ interaction/nlu.py (NLUStage)
       │    ├→ interaction/memory.py (MemoryInjectStage)
       │    ├→ interaction/context.py (LLMChatStage)
       │    ├→ data/conversation.py (LLMChatStage)
       │    ├→ interaction/persona.py (LLMChatStage)
       │    ├→ llm/* (LLMChatStage)
       │    └→ research/* (IntentHandleStage)
       ├→ gateway/base.py (BaseAdapter + Mixins)
       ├→ gateway/registry.py (AdapterRegistry)
       ├→ gateway/api.py (FastAPI)
       ├→ data/database.py (DatabaseManager)
       ├→ data/conversation.py (ConversationManager)
       ├→ interaction/persona.py (PersonaManager)
       ├→ interaction/memory.py (MemoryManager)
       ├→ llm/registry.py (LLMRegistry)
       └→ crawler/scheduler.py (CrawlScheduler)
            └→ crawler/*/crawler.py (4个爬虫实现)
```

---

## 7. 全局单例一览

| 单例 | 模块 | 获取方式 |
|------|------|---------|
| `_config` | `core/config.py` | `get_config()` |
| `event_bus` | `core/events.py` | 直接导入 |
| `scheduler` | `core/scheduler.py` | 直接导入 |
| `plugin_loader` | `core/plugin.py` | 直接导入 |
| `adapter_registry` | `gateway/registry.py` | 直接导入 |
| `llm_registry` | `llm/registry.py` | 直接导入 |
| `memory_manager` | `interaction/memory.py` | 直接导入 |
| `context_manager` | `interaction/context.py` | 直接导入 |
| `conversation_manager` | `data/conversation.py` | 直接导入 |
| `persona_manager` | `interaction/persona.py` | 直接导入 |
| `crawl_scheduler` | `crawler/scheduler.py` | 直接导入 |
| `auto_memory_extractor` | `interaction/auto_memory.py` | 直接导入 |

---

## 8. 实现完整度

| 模块 | 完整度 | 备注 |
|------|--------|------|
| 配置系统 | ✅ 完整 | 环境变量替换、完整性检查、多层Pydantic模型 |
| Pipeline | ✅ 完整 | 10阶段洋葱模型，AsyncGenerator支持 |
| 适配器框架 | ✅ 完整 | 组合式Mixin + 能力声明 |
| CLI适配器 | ✅ 完整 | 支持流式输出 |
| Telegram适配器 | ✅ 完整 | Polling模式，白名单，群组支持 |
| 飞书适配器 | 🔲 骨架 | init/start/stop已定义，SDK未集成 |
| 微信适配器 | 🔲 骨架 | init/start/stop已定义，API未集成 |
| NLU | ✅ 完整 | 指令+自然语言双模式 |
| 记忆系统 | ✅ 完整 | 双层架构（文件持久化+会话短期） |
| 人格管理 | ✅ 完整 | 2个预置+自定义CRUD |
| 多对话管理 | ✅ 完整 | Session→多Conversation，DB持久化 |
| 自动记忆提取 | ⚠️ 大部分 | 提取逻辑完整，save_memories()有签名不匹配Bug |
| OpenAI Provider | ✅ 完整 | chat + chat_stream |
| Anthropic Provider | 🔲 骨架 | NotImplementedError |
| Ollama Provider | 🔲 骨架 | NotImplementedError |
| 爬虫（4个） | ✅ 完整 | Arxiv/HuggingFace/GitHub/OpenReview全部完整 |
| 论文推荐 | 🔲 骨架 | 返回空列表 |
| 选题建议 | ⚠️ 功能性 | LLM驱动，无数据支撑 |
| 论文解读 | ⚠️ 功能性 | LLM驱动，无数据支撑 |
| 趋势分析 | ⚠️ 部分 | LLM驱动，无数据源 |
| 白名单检查 | 🔲 空实现 | 始终返回True |
| 每日推送插件 | ⚠️ 部分 | Cron注册完成，报告内容为占位符 |
| REST API | ✅ 完整 | 17个端点 |

---

## 9. 已知问题

| # | 问题 | 位置 | 说明 |
|---|------|------|------|
| 1 | AutoMemoryExtractor.save_memories() 签名不匹配 | `interaction/auto_memory.py` | 调用 `memory_manager.persistent.save(user_id=, category=, content=)` 但 `PersistentMemory.save()` 接受 `MemoryEntry` 对象 |
| 2 | MemoryInjectStage 调用方法名错误 | `pipeline/memory_inject.py` | 调用 `memory_manager.get_session()` 但实际方法名为 `get_session_memory()` |
| 3 | 上下文双重管理 | `interaction/context.py` + `data/conversation.py` | ContextManager（内存）和 ConversationManager（DB）功能重叠，LLMChatStage 中两者都存在选择逻辑 |
| 4 | PersonaManager 未注入 LLM | `pipeline/core.py` | LLMChatStage 构建 system_prompt 时只检查 `event.metadata.get("system_prompt")`，PersonaManager 的解析结果未被注入 |
| 5 | ConversationManager 未与 Pipeline 连接 | `pipeline/core.py` + `app.py` | ConversationManager 已初始化但 `_on_message()` 未获取/创建 conversation_id 传入 event.metadata |

---

## 10. 测试覆盖

`test_modules.py` — 161项测试，覆盖16个测试组：

| # | 测试组 | 项数 |
|---|--------|------|
| 1 | 配置系统 | 10 |
| 2 | Pipeline | 8 |
| 3 | 记忆系统 | 18 |
| 4 | NLU | 15 |
| 5 | 分类器 | 7 |
| 6 | 数据仓库 | 17 |
| 7 | 插件系统 | 9 |
| 8 | FastAPI API | 10 |
| 9 | 缓存管理器 | 12 |
| 10 | 事件总线+爬虫调度器 | 10 |
| 11 | 交互系统升级 | 15 |
| 12 | WakingCheck | 7 |
| 13 | ConversationManager | 7 |
| 14 | PersonaManager | 8 |
| 15 | ResultDecorateStage | 3 |
| 16 | 记忆集成 | 5 |
