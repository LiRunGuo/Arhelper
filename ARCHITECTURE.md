# ARH 架构说明

本文描述 ARH 的分层、关键模块职责、一次请求的数据流、以及可扩展点。
目标读者：想参与开发、需要定位 bug、或者要把 ARH 接到新通道 / 新工具 / 新 LLM 的人。

## 分层概览

```
         ┌────────────────── 通道 ──────────────────┐
  user → │  CLI | Telegram | Feishu | WeChat | API  │
         └───────────────────┬─────────────────────┘
                             │ UnifiedMessage
                             ▼
                 ┌──────── Gateway ───────┐
                 │  SessionStore          │   Hub-Spoke 中心控制面
                 │  MessageRouter         │
                 │  SecurityGuard         │
                 └───────────┬────────────┘
                             │ AgentRequest
                             ▼
                 ┌───── AgentRuntime ─────┐
                 │  Pipeline              │
                 │  ├─ WakingCheck        │
                 │  ├─ MemoryInject       │
                 │  ├─ LLMChatStage       │── uses ──┐
                 │  └─ ResultDecorate     │          │
                 │                        │          ▼
                 │  AgentLoop  ◄── tool_call ──► ToolRegistry
                 │  ContextEngine (compact)       └─ 所有 BaseTool
                 │  ApprovalGate + PlanMode                 │
                 │  Memory / Persona / Conversation         │
                 │  Checkpoint / TaskStore / SessionReflect │
                 └──────────────┬───────────────────────────┘
                                │ LLM call
                                ▼
                 ┌───── LLM Layer ─────────┐
                 │ ProviderRegistry        │
                 │ OpenAI / Anthropic /    │
                 │ Ollama / Fallback       │
                 │ PromptCache             │
                 └─────────────────────────┘
```

请求由通道归一化成 `UnifiedMessage`，Gateway 查会话 / 安全后转成 `AgentRequest`，交给 `AgentRuntime` 跑 Pipeline，LLM 返回 tool_call 就进 AgentLoop 调度工具，所有副作用类工具要先过 ApprovalGate / PlanMode。

---

## 关键模块职责

### `arh/core/`

| 模块 | 作用 |
| --- | --- |
| `app.py` | `ARHApp` 生命周期：init → start → stop，装配 Gateway + Runtime |
| `config.py` | 载入 `config.yaml`，支持 `${ENV_VAR}` 替换 |
| `paths.py` | `~/.arh/` 目录策略（config / data / memory / sessions / logs） |
| `logger.py` | `setup_logging` 多文件分离 + Rotating，cli 模式默认不打 console |
| `agent_loop.py` | LLM → tool_call → 执行 → 回传的 while 循环；只读工具分区并发；`max_turns` 保护 |
| `context_engine.py` | token 估算、判定触发、LLM 摘要压缩；保留 system + 最近 N 轮 + tool_call 配对 |
| `compact.py` | 旧版压缩实现，现已被 `context_engine` 取代但保留 |
| `events.py` / `stream_events.py` | 内部事件 + 流式事件（让 UI 实时看到 compact / tool_call / message） |
| `pipeline/` | 消息处理流水线：`waking_check` → `memory_inject` → `LLMChatStage` → `result_decorate` |
| `plugin.py` / `scheduler.py` | 插件系统 + APScheduler 调度（定时抓取、daily digest） |

### `arh/runtime/`

| 模块 | 作用 |
| --- | --- |
| `agent_runtime.py` | 封装一个 Agent 的完整执行环境：Pipeline + ToolRegistry + Memory + Persona + Conversation。对外暴露 `dispatch` / `dispatch_stream` / `execute` |
| `plan_mode.py` | 每次 dispatch 默认进入 plan（只读工具）；写类工具被拦截；必须 `task_manage(create)` + `exit_plan_mode`（走审批）才能 execute。Session 级 20 分钟持久化 |
| `permission_mode.py` | `default` / `plan` / `acceptEdits` / `yolo` 四档权限模式 |
| `approval.py` | `ApprovalGate`：危险命令拦截 + `y/a/n` 三选项；`a` 写入 allow_rules |
| `allow_rules.py` | 审批指纹记忆（命令链里挑真命令做指纹） |
| `fs_policy.py` | 文件系统白名单 / 黑名单策略 |
| `checkpoint.py` | 会话快照到磁盘；CLI 支持 `--resume` |
| `session_reflector.py` | **L2 反思**：会话结束时 LLM 写 4 节摘要（Active/Resolved/Remaining/Insights）到 `data/memory/sessions/{id}.md`，下次同 user 新会话注入 system prompt |
| `skill_extractor.py` | **L3 反思**：成功的复杂任务（5+ tool_call 无致命错）后 LLM 生成 SKILL.md，弹审批确认后写到 `arh/skills/learned/<slug>/` |
| `process_manager.py` | 子进程生命周期（后台任务 / `/background`） |
| `subagent.py` | `spawn_subagent` 工具的运行时支撑 |
| `task_store.py` | Todo / task manage 的持久化 |
| `interaction_buffer.py` | 流式响应的缓冲与渲染对接 |
| `env_snapshot.py` | 记录环境信息，调试 / 复现用 |
| `abort.py` | 中止协议（`/stop` 走这里） |
| `artifact_tracker.py` | 工具产物（写出文件、爬取结果）的追踪 |
| `context.py` / `current.py` / `request.py` | 运行时上下文 / 当前 agent / 请求对象 |

### `arh/tools/`

所有工具继承 `BaseTool`，通过 `ToolRegistry` 注册。`registry.auto_discover()` 用 `pkgutil` 扫 `arh/tools/`。

| 工具 | 名称 | 写类？ |
| --- | --- | --- |
| `read_file.py` | `read_file` | 否 |
| `write_file.py` | `write_file` | **是** |
| `edit_file.py` | `edit_file` | **是** |
| `glob_files.py` | `glob` | 否 |
| `grep.py` | `grep` | 否 |
| `exec_cmd.py` | `exec` | **是**（过 ApprovalGate） |
| `process.py` | `process` | **是** |
| `web_fetch.py` | `web_fetch` | 否（有 SSRF 防护） |
| `web_search.py` | `web_search` | 否 |
| `crawl.py` | `crawl` | **是** |
| `search.py` | `search_paper` | 否 |
| `search_openalex.py` | `search_openalex` | 否 |
| `analyze.py` | `analyze_paper` | 否 |
| `find_citations.py` | `find_citations` | 否（智能 ID 解析） |
| `find_references.py` | `find_references` | 否（智能 ID 解析） |
| `find_similar.py` | `find_similar` | 否（智能 ID 解析） |
| `check_oa.py` | `check_oa` | 否 |
| `export_citation.py` | `export_citation` | 否（Crossref Negotiation + 本地回退） |
| `literature_review.py` | `literature_review` | 否（多源搜索 + 主题聚类） |
| `get_daily_papers.py` | `get_daily_papers` | 否 |
| `recommend.py` | `research_recommend` | 否 |
| `task_manage.py` | `task_manage` | 否（但 plan 模式必需） |
| `enter_plan_mode.py` / `exit_plan_mode.py` | 切换 plan/execute | 控制 |
| `spawn_subagent.py` | `spawn_subagent` | 控制 |
| `run_skill.py` | `run_skill` | 按 skill 内容定 |
| `resume_task.py` | `resume_task` | 控制 |

工具的 API schema 由 `registry.to_api_schemas()` 生成，按 LLM provider 归一化；支持 `context` 注入到工具执行时。

**论文 ID 智能解析**：`find_citations` / `find_references` / `find_similar` 三个工具内置 `_resolve_paper_id()`，自动将论文标题解析为 S2 ID（通过搜索），同时识别 DOI、Arxiv ID、S2 URL、Arxiv URL 等格式。用户输入 "attention is all you need" 即可，无需手动查找 S2 ID。

**引用格式导出**：`export_citation` 优先通过 Crossref Content Negotiation 获取权威 BibTeX/RIS/APA/MLA，若 DOI 无法解析则回退到 S2 元数据本地组装。

**文献综述**：`literature_review` 同时搜索 OpenAlex + Semantic Scholar，去重后按引用数排序，按 `fields_of_study` 主题聚类，返回结构化综述报告（主题分类 + 年份趋势 + 分布统计）。

### `arh/data/`

| 模块 | 作用 |
| --- | --- |
| `database.py` | `DatabaseManager`：SQLAlchemy engine 创建、表创建、**自动迁移**（`_auto_migrate` 对比 Model 定义与 PRAGMA table_info，ALTER TABLE ADD COLUMN 补齐缺失列） |
| `models.py` | ORM 模型：`Paper`（含 doi、s2_id、openalex_id、citation_count、oa_status、venue、tldr、fields_of_study 等字段）、`DailyDigest`、`UserPreference` |

### `arh/server/`

| 模块 | 作用 |
| --- | --- |
| `mcp_server.py` | FastMCP 服务器：SSE（HTTP）+ stdio 双模式，自动注册所有工具，支持 CORS |
| `main.py` | 服务器启动入口：解析命令行参数，加载配置，启动 MCP 服务 |

### `arh/gateway/`

| 模块 | 作用 |
| --- | --- |
| `gateway.py` | Hub-Spoke 中心控制面：通道生命周期、路由、会话、安全、FastAPI |
| `router.py` | `UnifiedMessage` → `AgentRequest`；归一化 / 会话查找 / 安全 / runtime 派发；识别 `/` 命令快捷路径 |
| `session_store.py` | 会话持久化（SQLite） |
| `security.py` | 认证模式（none / token / password）、rate_limit、bind_mode（loopback / lan / auto） |
| `base.py` / `registry.py` | 通道适配器基类与注册表 |
| `message_components.py` | 统一消息组件（文本、图片、引用、按钮等） |
| `api.py` | FastAPI 路由（HTTP 接入点） |
| `cli/` | CLI 通道 adapter + `completer` 自动补全 / 斜杠命令 |
| `telegram/` `feishu/` `wechat/` | 各通道 adapter |

### `arh/llm/`

| 模块 | 作用 |
| --- | --- |
| `base.py` | LLMProvider 抽象（`chat_completion` / `stream` / capability 标识） |
| `provider_registry.py` | 按配置挑选 provider，支持运行时 `/model` 切换 |
| `providers/openai_provider.py` | OpenAI 兼容（支持自定义 base_url） |
| `providers/anthropic_provider.py` | Anthropic |
| `providers/ollama_provider.py` | 本地 Ollama |
| `providers/fallback_provider.py` | 主模型故障时按 cooldown 切备用 |
| `prompt.py` / `prompt_cache.py` | Prompt 构造 + 缓存 |
| `openrouter_catalog.py` | OpenRouter 模型目录（/model 可选列表） |
| `runtime_override.py` | 本次 session 的模型覆盖（不写回 config.yaml） |
| `response_validator.py` | 结构化响应校验（工具调用 schema 一致） |
| `error_classifier.py` | 区分可重试 / 限流 / 认证 / 硬失败，给 fallback 决策用 |

### `arh/skills/`

```
arh/skills/
├── base.py        # Skill 数据类（frontmatter + body）
├── loader.py      # 扫 builtin/ 和 learned/，解析 YAML frontmatter
├── builtin/*.md   # 内置 skill
└── learned/*/SKILL.md   # 自动提取的 skill
```

一份 Skill 就是 `---\nname: ...\ndescription: ...\ntools: [...]\n---\n\n<正文>`。
LLM 可以 `run_skill` 工具调用，也可以让 `SkillLoader` 把描述塞进可选列表里。

### `arh/crawler/` `arh/research/` `arh/interaction/`

- `crawler/`：arxiv / github / huggingface / openreview 各自独立 crawler；`scheduler.py` 接 APScheduler 做定时抓取
- `research/`：
  - `s2_client.py`：Semantic Scholar 客户端（论文搜索、引用/参考文献、推荐；无 API Key 时 3s 限速）
  - `openalex_client.py`：OpenAlex 客户端（论文搜索、Works/Authors/Venues）
  - `crossref_client.py`：Crossref 客户端（DOI 查询、元数据获取）
  - `unpaywall_client.py`：Unpaywall 客户端（开放获取状态 + PDF 链接）
  - `pwc_client.py`：Papers With Code 客户端（代码/数据集链接）
  - `api_client.py`：`BaseAPIClient` 基类（速率限制、指数退避重试、超时、follow_redirects）
  - `search_backend.py`：多源搜索调度（OpenAlex + S2，中文查询自动翻译）
  - `keyword_translator.py`：中文学术关键词→英文翻译（内置学术词典 + 去重）
- `interaction/`：
  - `memory.py` / `memory_index.py` / `memory_recall.py`：MEMORY.md + 主题文件 + 召回
  - `auto_memory.py`：自动记忆提取（按 turn 间隔）
  - `context.py`：上下文拼装
  - `persona.py`：人格切换（`/personality`）
  - `nlu.py`：轻量意图识别（`/` 命令之外的自然语言触发）

### `arh/ui/`

- `console.py` / `renderer.py`：基于 rich 的 TUI 渲染，流式 token、工具调用、compact 动作都有自己的图标
- `theme.py` / `icons.py`：主题色 + 图标表（`verbose` 开关改详略）

---

## 一次请求的数据流

以 CLI 中 `> 帮我把这篇 arXiv 论文总结一下 https://arxiv.org/abs/2410.xxxxx` 为例：

1. **CLI adapter** 捕获输入，封成 `UnifiedMessage(channel="cli", user_id, content)`。
2. **Gateway.router** 查 `SessionStore` 找到或新建 session，过 `SecurityGuard`，派发给默认 `AgentRuntime`。
3. **AgentRuntime.dispatch_stream** 启动 **Pipeline**：
   - `WakingCheck`：判定要不要响应（通道规则，如群聊里要 @）
   - `MemoryInject`：把 `MEMORY.md` + 最近 session 反思 + 召回的相关记忆拼到 system prompt
   - `LLMChatStage`：调 `AgentLoop`
4. **AgentLoop**：
   - 先过 `ContextEngine.should_compact?` —— 超阈值就先让 LLM 摘要旧消息
   - 调 `ProviderRegistry.current()` 发起 LLM 请求（流式）
   - LLM 返回 `tool_call: web_fetch(...)` —— 只读工具，直接执行
   - LLM 继续返回 `tool_call: analyze_paper(...)` + `tool_call: write_file(report.md)` —— `write_file` 是写类工具，**PlanMode 拦截**：要求先 `task_manage(create)` + `exit_plan_mode`
   - Agent 调 `task_manage(create)` 写好计划，调 `exit_plan_mode` → 走 `ApprovalGate`，CLI 弹三选项
   - 用户按 `a` → `allow_rules` 记下来，后续同类自动放行
   - `write_file` 执行成功，`ArtifactTracker` 记下产物
5. LLM 给出最终纯文本，循环结束；Pipeline 的 `ResultDecorate` 阶段加页脚（token 统计 / 耗时 / 工具次数）。
6. **SessionReflector** 判断这轮是否要写会话摘要（按 `/quit` / 长静默 / compact 前钩子触发）。
7. **SkillExtractor** 判断这个任务是否复杂且成功（5+ tool_call、无致命错）—— 是的话弹审批："要不要把 `从 arXiv 抓取 → 分析 → 写报告` 存成 Skill？"
8. CLI UI 把整个过程流式渲染出来。

---

## 可扩展点

### 新增一个工具
1. 在 `arh/tools/` 新建 `my_tool.py`，继承 `BaseTool`，实现 `name` / `description` / `parameters` / `run()`。
2. 若是副作用工具，在 `run()` 里按需调用 `ApprovalGate` 或让 `PlanMode` 的默认规则接管（写类工具名在 plan 黑名单里）。
3. 启动时 `registry.auto_discover()` 会自动扫到。

### 新增一个 API Client
1. 在 `arh/research/` 新建 `my_client.py`，继承 `BaseAPIClient`（`api_client.py`），实现 `__init__`（设置 base_url/rate_limit）和业务方法。
2. `BaseAPIClient` 自带速率限制（令牌桶）、指数退避重试（可重试状态码可配）、超时控制、`follow_redirects`。
3. 在 `arh/tools/` 对应工具中通过 `get_xxx_client()` 单例调用。
4. 若 API 需要 email/API key，在 `config.yaml` 的 `crawler` 段加配置项，同时在 `arh/core/config.py` 的 `CrawlerConfig` 中加字段。

### 新增一个 LLM Provider
1. 在 `arh/llm/providers/` 新建模块，继承 `LLMProvider`，实现 `chat_completion` / `stream` / 能力声明。
2. 在 `provider_registry` 里注册；必要时加到 `config.yaml.example` 的 provider 枚举说明。

### 新增一个通道
1. 在 `arh/gateway/<channel>/` 下写 `adapter.py`，实现通道协议的 `init / start / stop / send`。
2. 在 `arh/gateway/registry.py` 注册，更新 `config.yaml.example` 的 `gateway.enabled_channels`。

### 新增一个 Skill
1. 在 `arh/skills/builtin/my_skill.md` 写 `---\nname: ...\ndescription: ...\ntools: [...]\n---\n\n<正文 prompt>`。
2. `SkillLoader` 启动时自动加载；CLI 可用 `/skills` 查看，LLM 可用 `run_skill` 调用。
3. 运行中自动提取出来的 Skill 会直接落到 `arh/skills/learned/` 下，格式完全一致。

### 新增一条 Pipeline Stage
在 `arh/core/pipeline/` 新增 Stage 类，然后在 `ARHApp` 初始化 Pipeline 时按顺序插入（例如在 `MemoryInject` 之后加一个 `SafetyFilterStage`）。

---

## 非目标

- **多租户 / 多用户**：ARH 设计成单用户单进程，不做租户隔离（OpenClaw 的那一部分复杂度被故意砍掉）。
- **分布式**：所有持久化都在 `~/.arh/`（SQLite + 文件），没有做集群。
- **强实时 low-latency**：Agent Loop 的设计偏重"能跑完、能恢复、能审计"，不是亚秒级响应。

---

## 参考与致谢

架构层面大量借鉴（均为设计参考，不是运行时依赖）：

- **Claude Code** —— plan mode / ExitPlanMode 工具、三层 compact、memory 指南、allowedRules
- **hermes-agent** —— session 反思、skill_manager、permission_mode
- **OpenClaw** —— Hub-Spoke Gateway、Agent Runtime 分层、ToolRegistry + Policy、SSRF
- **Nanobot** —— AgentRunner 主循环、Consolidator
- **OpenHarness** —— `run_query` while 循环、AutoCompactState 双触发
- **AstrBot** —— SQLite WAL 的经验

感谢这些开源项目的公开设计。
