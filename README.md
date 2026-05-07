# ARH — AI Research Helper

> 面向人工智能方向研究者的 CLI-first 科研辅助 Agent。

ARH 把"读论文、查代码、跑实验、写总结"这些日常科研动作，做成一个带工具调用、上下文管理、审批守门、可持久化会话的 Agent 运行时，以命令行为主界面，按需接入 Telegram 等通道（飞书 / 微信开发中）。

状态：**`0.2.0-alpha`** — 接口和目录结构仍可能调整。

---

## 核心特性

- **Agent Loop**：LLM → tool_call → 工具执行 → 回传的标准循环，只读工具可并发、支持 `max_turns` 保护（`arh/core/agent_loop.py`）。
- **Plan / Execute 硬绑定**：默认进入 `plan` 模式只给只读工具；写类工具（`write_file`、`edit_file`、`exec`、`crawl`…）必须先 `task_manage(create)` 列计划，再走 `exit_plan_mode` 审批才能放开（`arh/runtime/plan_mode.py`）。
- **审批守门 + allow-rules**：危险命令走 `ApprovalGate`，支持 `y / a / n` 三选项，`a` 会把指纹写入记忆，同种命令下次自动通过（`arh/runtime/approval.py`）。
- **自动上下文压缩**：按 token 预算触发，LLM 摘要旧对话、保留系统提示与最近 N 轮、且绝不拆散 `tool_call`/`tool_result` 配对（`arh/core/context_engine.py`）。
- **Checkpoint & Resume**：会话可快照到磁盘，CLI 启动时用 `--resume <id>` 或 `ARH_RESUME_SESSION` 恢复（`arh/runtime/checkpoint.py`、`arh/runtime/session_store.py`）。
- **Skill 体系**：内置 + learned 两级。`.md + YAML frontmatter` 就是一个 Skill；`SkillExtractor` 在成功任务后可把"工具序列 + 产物"自动压成可复用 Skill，需用户审批确认后才落盘（`arh/skills/`、`arh/runtime/skill_extractor.py`）。
- **多 LLM Provider + Fallback**：OpenAI / Anthropic / Ollama，加 `FallbackProvider` 在故障时按 cooldown 切备用模型（`arh/llm/providers/`、`arh/llm/provider_registry.py`）。
- **多通道 Gateway**：Hub-Spoke 架构，CLI / Telegram 已可用，飞书 / 微信开发中；FastAPI 暴露 HTTP 接口（`arh/gateway/`）。
- **记忆系统**：三层 —— 自动记忆（`auto_memory`，支持 regex 规则匹配 + LLM 语义提取）、记忆索引与召回（`memory_index` / `memory_recall`）、会话级反思（`session_reflector`）。

---

## 安装

建议 Python ≥ 3.9。

```bash
git clone https://github.com/LiRunGuo/Arhelper.git
cd Arhelper
pip install -e .
```

复制环境变量模板并填入 API key：

```bash
cp .env.example .env
$EDITOR .env      # 填 ARH_LLM_API_KEY、可选 ARH_LLM_BASE_URL / ARH_LLM_MODEL
```

（可选）复制配置模板：

```bash
cp config.yaml.example config.yaml
```

`.env` 已在 `.gitignore` 中，不会被提交。

---

## 快速开始

```bash
arh                  # 等同 arh chat，进入交互式 CLI
arh chat             # 交互式聊天
arh config           # 查看当前配置
arh config edit      # 用 $EDITOR 打开 config.yaml
arh config set K=V   # 单项改配置
arh doctor           # 环境 / 依赖 / key 自检
arh skills list      # 列出已加载的 skill
arh backup           # 打包 ~/.arh 为 tar.gz
arh migrate-home     # 把 repo 内的 data/ 搬到 ~/.arh/
arh version
```

未安装时也能用 `python main.py` 跑同样的子命令。

恢复上一次会话：

```bash
arh chat --resume <session_id>
# 或
ARH_RESUME_SESSION=<session_id> arh chat
```

---

## CLI 常用斜杠命令

进入 `arh chat` 后可用（摘录，完整见 `arh/gateway/cli/completer.py`）：

| 分组 | 命令 | 说明 |
| --- | --- | --- |
| 会话 | `/new` `/clear` `/history` `/save` `/title` `/branch` `/retry` `/undo` | 会话生命周期 |
| 上下文 | `/compress` `/snap` `/usage` `/insights` | 手动压缩、快照、token 统计 |
| 执行 | `/stop` `/background` `/queue` `/steer` `/btw` | 中止 / 后台 / 排队 / 旁支 |
| 工具 | `/tools` `/skills` `/plugins` `/cron` | 查看可用能力 |
| 模式 | `/mode` `/yolo` `/verbose` `/allow-rules` | 权限模式 & 审批记忆 |
| 模型 | `/model` `/llm` `/provider` | 运行时切模型（支持 `--global` 写回） |
| 恢复 | `/resume` `/checkpoints` `/tasks` `/agents` | 从 checkpoint 恢复 / 活跃任务 |
| 其他 | `/config` `/profile` `/env` `/debug` `/copy` `/reload` `/quit` | — |

---

## 内置 Skill

位置：`arh/skills/builtin/`。

| Skill | 作用 |
| --- | --- |
| `arxiv` | 搜索、解析 arXiv 论文，出 metadata + 摘要 + BibTeX |
| `paper_deep_dive` | 一篇论文的问题背景 / 方法创新 / 实验 / 局限与启发 |
| `topic_research` | 对一个方向做完整调研，给结构化报告（主题 / 方法 / 数据集 / 空白） |
| `trend_analysis` | 一个领域的趋势热点和演化路径 |
| `daily_digest` | Arxiv/HF/GitHub 的今日精选摘要 |
| `ocr_documents` | PDF / 扫描件文字提取（pymupdf + marker-pdf） |
| `codebase_inspection` | 仓库健康度（规模 / 语言 / TODO / 依赖） |
| `github_code_review` | 分析 git diff，给出 bug / 安全 / 风格 / 性能的修改建议 |
| `systematic_debugging` | 4 阶段根因分析，没理解原因不允许改代码 |
| `test_driven_development` | RED / GREEN / REFACTOR 三段式 TDD |
| `writing_plans` | 多步任务的可执行计划生成器 |

自动提取的 Skill 会落到 `arh/skills/learned/`。

---

## 内置工具（LLM 可调用）

| 类别 | 工具 |
| --- | --- |
| 文件 | `read_file` `write_file` `edit_file` `glob` `grep` |
| 执行 | `exec` `process` |
| 网络 | `web_fetch` `web_search` `crawl` |
| 科研 | `search_paper` `analyze_paper` `research_recommend` |
| Agent | `task_manage` `enter_plan_mode` `exit_plan_mode` `spawn_subagent` `run_skill` `resume_task` |

策略与 allow/deny 在 `arh/tools/registry.py`；SSRF / 危险命令走 `arh/tools/ssrf_guard.py` + `arh/runtime/approval.py`。

---

## 配置速览

所有配置都在 `config.yaml.example`，常用段：

- `llm`：provider / api_key / model / temperature / `fallback` / `security`（max_context_tokens、auto_compact_threshold）
- `crawler`：启用平台 / 频率 / 关键词 / 增量
- `gateway`：启用通道（`cli` / `telegram`；`feishu` / `wechat` 开发中）/ host/port / `security.auth_mode`（none/token/password）/ bind_mode
- `memory`：记忆目录 / MEMORY.md 行数上限 / 是否自动提取
- `database`：sqlite / mysql / postgresql（默认 sqlite + WAL）

敏感值请写到 `.env`（例如 `ARH_LLM_API_KEY`），配置里用 `${ARH_LLM_API_KEY}` 引用。

---

## 目录结构

```
arh/
├── cli_entry.py          # CLI 入口（argparse 子命令）
├── core/                 # App 生命周期 / agent_loop / context_engine / logger / paths
├── runtime/              # AgentRuntime / approval / plan_mode / checkpoint / session_reflector / skill_extractor ...
├── tools/                # 所有 LLM 可调用工具 + registry
├── gateway/              # Hub-Spoke 控制面（cli / telegram ✅ | feishu / wechat 开发中 / api）
├── llm/                  # providers / provider_registry / prompt_cache / openrouter_catalog
├── crawler/              # arxiv / huggingface / github / openreview
├── research/             # advisor / analyzer / recommender / tracker
├── interaction/          # memory / memory_index / memory_recall / auto_memory / persona / nlu
├── skills/               # builtin + learned skill loader
├── ui/                   # console / theme / renderer（rich）
└── plugins/              # 内置插件（help / daily_push）
tests/                    # pytest 用例（approval / compress / session_id / model_switch ...）
docs/                     # 子模块文档（如 TELEGRAM_SETUP.md）
main.py                   # 兼容老用法的入口（= arh.cli_entry）
```

---

## 测试

```bash
pip install -e ".[dev]"
pytest
```

已有用例覆盖：审批指纹、上下文压缩、日志系统、session_id 隔离、模型切换、UI 渲染、CLI 命令、幻觉检查。

---

## 设计参考

架构设计大量借鉴了以下项目，详细见 [`ARCHITECTURE.md`](./ARCHITECTURE.md)：

- Claude Code —— plan mode / ExitPlanMode / auto-compact / memory 指南
- hermes-agent —— 会话反思 / skill_manager / 权限模式
- OpenClaw —— Hub-Spoke Gateway / Agent Runtime 分层 / ToolRegistry + Policy
- Nanobot —— AgentRunner 循环 / Consolidator
- OpenHarness —— run_query while 循环 / AutoCompactState
- AstrBot —— SQLite WAL 经验

这些是设计上的参考，不是运行时依赖。

---

## License

[MIT](./LICENSE)
