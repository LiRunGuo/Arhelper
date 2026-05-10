# ARH — AI Research Helper

<p align="center">
  <strong>面向人工智能方向研究者的 CLI-first 科研辅助 Agent</strong>
</p>

<p align="center">
  <a href="https://github.com/LiRunGuo/Arhelper"><img src="https://img.shields.io/badge/GitHub-LiRunGuo%2FArhelper-181717?style=for-the-badge&logo=github" alt="GitHub"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green?style=for-the-badge" alt="License: MIT"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.9%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.9+"></a>
  <img src="https://img.shields.io/badge/Status-0.2.0--alpha-orange?style=for-the-badge" alt="Status: Alpha">
</p>

ARH 把"读论文、查代码、跑实验、写总结"这些日常科研动作，做成一个带工具调用、上下文管理、审批守门、可持久化会话的 Agent 运行时。以命令行为主界面，按需接入 Telegram 等通道。所有数据存储在本地（`~/.arh/`），你的对话、记忆、API key 永远不会离开你的机器。

<table>
<tr><td><b>Plan / Execute 硬绑定</b></td><td>默认只给只读工具，写类操作必须先列计划再审批——不会在你不注意时悄悄改你的文件。</td></tr>
<tr><td><b>三层记忆</b></td><td>Regex + LLM 自动提取用户偏好 / 研究方向；BM25 索引跨会话召回；会话结束时 LLM 写 4 节反思摘要，下次自动注入。</td></tr>
<tr><td><b>Skill 自学习</b></td><td>成功的复杂任务自动提示保存为可复用 Skill（需用户审批确认），下次直接 <code>/skill</code> 或让 LLM 调用。</td></tr>
<tr><td><b>多 LLM + Fallback</b></td><td>OpenAI / Anthropic / Ollama 一键切换；主模型故障自动按 cooldown 切备用模型。</td></tr>
<tr><td><b>自动上下文压缩</b></td><td>Token 超预算时自动让 LLM 摘要旧对话，保留 system prompt + 最近 N 轮 + tool_call 配对。</td></tr>
<tr><td><b>Checkpoint & Resume</b></td><td>会话随时快照，<code>--resume</code> 恢复。中断不怕丢上下文。</td></tr>
<tr><td><b>多通道 Gateway</b></td><td>Hub-Spoke 架构：CLI / Telegram 已可用；飞书 / 微信开发中。FastAPI 暴露 HTTP 接口。</td></tr>
<tr><td><b>科研专用工具</b></td><td>arXiv / HuggingFace / GitHub / OpenReview 爬虫、论文深度解读、选题调研、趋势分析、每日精选——开箱即用。</td></tr>
</table>

---

## Install

```bash
git clone https://github.com/LiRunGuo/Arhelper.git
cd Arhelper
pip install -e .
```

或者用 Docker：

```bash
docker compose up
```

复制环境变量模板并填入 API key：

```bash
cp .env.example .env
$EDITOR .env      # 填 ARH_LLM_API_KEY（必填），可选 ARH_LLM_BASE_URL / ARH_LLM_MODEL
```

（可选）复制配置模板：

```bash
cp config.yaml.example config.yaml
$EDITOR config.yaml    # 调整 provider / model / gateway / crawler 等
```

`.env` 已在 `.gitignore` 中，**永远不会被提交**。

自检安装状态：

```bash
arh doctor
```

---

## Quick Start

```bash
arh                    # 交互式 CLI（= arh chat）
arh chat               # 同上
arh config             # 查看当前配置
arh config edit        # 用 $EDITOR 打开 config.yaml
arh config set K=V     # 单项改配置
arh doctor             # 环境 / 依赖 / key 自检
arh skills list         # 列出已加载的 skill
arh backup             # 打包 ~/.arh 为 tar.gz
arh version
```

未安装时也能用 `python main.py` 跑同样的子命令。

恢复上一次会话：

```bash
arh chat --resume <session_id>
# 或
ARH_RESUME_SESSION=<session_id> arh chat
```

切换模型（无需重启）：

```
/model openai/gpt-4o          # 本次会话切换
/model openai/gpt-4o --global # 持久化到 config.yaml
/model search attention        # 搜索 OpenRouter 模型目录
```

---

## Slash Commands

进入 `arh chat` 后可用。完整列表见 `arh/gateway/cli/completer.py`。

| 分组 | 命令 | 说明 |
| --- | --- | --- |
| 会话 | `/new` `/clear` `/history` `/save` `/title` `/branch` `/retry` `/undo` | 会话生命周期 |
| 上下文 | `/compress` `/snap` `/usage` `/insights` | 手动压缩、快照、token 统计 |
| 执行 | `/stop` `/background` `/queue` `/steer` `/btw` | 中止 / 后台 / 排队 / 旁支 |
| 工具 | `/tools` `/skills` `/plugins` `/cron` | 查看可用能力 |
| 模式 | `/mode` `/yolo` `/verbose` `/allow-rules` | 权限模式 & 审批记忆 |
| 模型 | `/model` `/llm` `/provider` | 运行时切模型（`--global` 写回配置） |
| 恢复 | `/resume` `/checkpoints` `/tasks` `/agents` | 从 checkpoint 恢复 / 活跃任务 |
| 其他 | `/config` `/profile` `/env` `/debug` `/copy` `/reload` `/quit` | — |

---

## Security

ARH 默认以最高安全姿态运行：

- **Plan / Execute 硬绑定**：Agent 默认只能用只读工具。写文件、执行命令、爬取等操作必须先 `task_manage(create)` 列计划，再走 `exit_plan_mode` 审批。
- **ApprovalGate**：危险命令（`rm -rf`、`dd`、`mkfs`、`shutdown`、`DROP TABLE` 等 13 种模式）自动拦截，弹出 `y / a / n` 三选项。按 `a` 后同种命令不再打扰。
- **PermissionMode 四档**：`default`（plan 硬绑定）→ `plan`（只读）→ `acceptEdits`（允许编辑）→ `yolo`（全部放行，慎用）。
- **Gateway 认证**：`config.yaml` 中 `gateway.security.auth_mode` 支持 `none` / `token` / `password` 三种模式。设为 `token` 或 `password` 后，未经认证的请求会被拒绝。
- **SSRF 防护**：`web_fetch` 工具内置 SSRF Guard，拦截对内网地址的请求。
- **文件系统策略**：`fs_policy` 白名单 / 黑名单，限制 Agent 可读写的路径范围。
- **`.env` 隔离**：API key 等敏感信息存放在 `.env` 中，`.gitignore` 排除，永不被提交。

---

## Built-in Skills

位置：`arh/skills/builtin/`。格式：YAML frontmatter + Markdown body。

| Skill | 作用 |
| --- | --- |
| `arxiv` | 搜索、解析 arXiv 论文，出 metadata + 摘要 + BibTeX |
| `paper_deep_dive` | 一篇论文的问题背景 / 方法创新 / 实验 / 局限与启发 |
| `topic_research` | 对一个方向做完整调研，给结构化报告（主题 / 方法 / 数据集 / 空白） |
| `trend_analysis` | 一个领域的趋势热点和演化路径 |
| `daily_digest` | Arxiv / HuggingFace / GitHub 的今日精选摘要 |
| `ocr_documents` | PDF / 扫描件文字提取（pymupdf + marker-pdf） |
| `codebase_inspection` | 仓库健康度（规模 / 语言 / TODO / 依赖） |
| `github_code_review` | 分析 git diff，给出 bug / 安全 / 风格 / 性能的修改建议 |
| `systematic_debugging` | 4 阶段根因分析，没理解原因不允许改代码 |
| `test_driven_development` | RED / GREEN / REFACTOR 三段式 TDD |
| `writing_plans` | 多步任务的可执行计划生成器 |

**自学习 Skill**：成功的复杂任务（5+ 工具调用、无致命错误）完成后，ARH 自动提示是否保存为 Skill。确认后写入 `arh/skills/learned/`，下次启动自动加载，可通过 `/skill` 或 LLM 工具调用复用。

---

## Built-in Tools

19→27 个工具，Agent 可直接调用。安全策略见 `arh/tools/registry.py`。

| 类别 | 工具 | 说明 |
| --- | --- | --- |
| 文件 | `read_file` `write_file` `edit_file` `glob` `grep` | 读写 / 搜索 / 替换 |
| 执行 | `exec` `process` | Shell 命令 + 子进程管理 |
| 网络 | `web_fetch` `web_search` `crawl` | 网页抓取 / 搜索 / 爬虫（含 SSRF 防护） |
| 论文搜索 | `search_paper` `search_openalex` | 多源论文搜索 / OpenAlex 精确搜索 |
| 论文分析 | `analyze_paper` `find_citations` `find_references` `find_similar` | 论文分析 / 引用链 / 参考文献 / 相似论文 |
| 开放获取 | `check_oa` | Unpaywall 开放获取检测 + PDF 链接 |
| 引用导出 | `export_citation` | BibTeX / RIS / APA / MLA 格式导出 |
| 文献综述 | `literature_review` | 多源搜索 + 主题聚类 + 趋势分析 |
| 每日精选 | `get_daily_papers` | arXiv / HuggingFace / GitHub 每日精选 |
| 选题建议 | `research_recommend` | 选题 / 方向建议 |
| Agent | `task_manage` `enter_plan_mode` `exit_plan_mode` `spawn_subagent` `run_skill` `resume_task` | 任务 / 计划 / 子 Agent / Skill 调度 |

---

## Configuration

所有配置都在 `config.yaml.example`，关键段：

```yaml
llm:
  provider: "openai"        # openai / anthropic / ollama
  api_key: "${ARH_LLM_API_KEY}"  # 引用 .env 变量
  model: "gpt-3.5-turbo"
  fallback:
    enabled: false
    fallback_models: []     # 如 ["openai/gpt-4", "ollama/llama3"]
  security:
    auto_compact_threshold: 100000
    compress_threshold_ratio: 0.8

gateway:
  enabled_channels: ["cli"]  # cli / telegram（feishu / wechat 开发中）
  security:
    auth_mode: "none"        # none / token / password

crawler:
  enabled_platforms: ["arxiv", "huggingface", "github", "semantic_scholar", "openalex"]
  keywords: ["大语言模型", "计算机视觉"]
  semantic_scholar_api_key: ""   # 推荐，大幅提高 S2 速率
  unpaywall_email: ""            # 必填，Unpaywall API 需要
  crossref_email: ""             # 推荐，进入 Crossref polite pool
  openalex_email: ""             # 可选，进入 OpenAlex polite pool

memory:
  auto_extract: true
  extract_interval_turns: 10
```

### Environment Variables

| 变量 | 作用 | 示例 |
| --- | --- | --- |
| `ARH_LLM_API_KEY` | LLM API 密钥（**必填**） | `sk-...` |
| `ARH_LLM_BASE_URL` | 自定义 API 地址 | `https://api.openai.com/v1` |
| `ARH_LLM_MODEL` | 覆盖默认模型 | `gpt-4o` |
| `ARH_DEBUG` | 调试模式 | `true` |
| `ARH_GATEWAY_PORT` | Gateway 端口 | `8900` |
| `ARH_GATEWAY_TOKEN` | Gateway 认证 Token | `my-secret-token` |
| `ARH_RESUME_SESSION` | 恢复指定会话 | `20260507-abc123` |
| `UNPAYWALL_EMAIL` | Unpaywall API 邮箱（必需） | `you@example.com` |
| `CROSSREF_EMAIL` | Crossref API 邮箱（推荐） | `you@example.com` |
| `OPENALEX_EMAIL` | OpenAlex API 邮箱（可选） | `you@example.com` |

配置文件中可用 `${ENV_VAR}` 引用环境变量。

---

## Project Structure

```
arh/
├── cli_entry.py          # CLI 入口（argparse 子命令）
├── core/                 # App 生命周期 / agent_loop / context_engine / logger / paths
├── runtime/              # AgentRuntime / approval / plan_mode / checkpoint / session_reflector / skill_extractor
├── tools/                # 27 个 LLM 可调用工具 + registry + ssrf_guard
├── data/                 # SQLAlchemy ORM + SQLite 数据库（auto-migration）
├── server/               # FastMCP 服务器（SSE/stdio 双模式）
├── gateway/              # Hub-Spoke 控制面（cli ✅ / telegram ✅ / feishu 🔧 / wechat 🔧 / api）
├── llm/                  # providers / provider_registry / prompt_cache / openrouter_catalog
├── crawler/              # arxiv / huggingface / github / openreview
├── research/             # s2_client / openalex_client / crossref_client / unpaywall_client / pwc_client / search_backend / keyword_translator
├── interaction/          # memory / memory_index / memory_recall / auto_memory / persona / nlu
├── skills/               # builtin (11) + learned skill loader
├── ui/                   # console / theme / renderer（rich TUI）
└── plugins/              # 内置插件（help / daily_push）
tests/                    # pytest 用例（192 个，覆盖审批/压缩/会话隔离/模型切换/UI/CLI/学术工具/幻觉检查）
docs/                     # 子模块文档（如 TELEGRAM_SETUP.md）
main.py                   # 兼容入口（= arh.cli_entry）
```

---

## Testing

```bash
pip install -e ".[dev]"
pytest                  # 192 tests
```

覆盖：审批指纹、上下文压缩、日志系统、session_id 隔离、模型切换、UI 渲染、CLI 命令、学术工具链、幻觉检查。

---

## Architecture

详见 [`ARCHITECTURE.md`](./ARCHITECTURE.md)——分层图、各模块职责、一次请求的完整数据流、扩展点（新增工具 / Provider / 通道 / Skill / Pipeline Stage）。

---

## Contributing

```bash
git clone https://github.com/LiRunGuo/Arhelper.git
cd Arhelper
pip install -e ".[dev]"
pytest                  # 确认测试通过
```

开发规范：

- 代码风格：`ruff check --fix`（line-length = 100, target = py39）
- 新工具：在 `arh/tools/` 新建模块，继承 `BaseTool`，实现 `name` / `description` / `parameters` / `run()`。`registry.auto_discover()` 会自动扫到。
- 新 API Client：在 `arh/research/` 新建模块，继承 `BaseAPIClient`（带速率限制、重试、超时），在对应工具中按需调用。
- 新 Skill：在 `arh/skills/builtin/` 写 `.md`（YAML frontmatter + body），`SkillLoader` 自动加载。
- 新 LLM Provider：在 `arh/llm/providers/` 继承 `BaseLLMProvider`，实现 `chat` / `stream`。
- 新通道：在 `arh/gateway/<channel>/` 实现 `init / start / stop / send`。

---

## Design References

架构设计借鉴了以下项目（均为设计参考，非运行时依赖）：

- **Claude Code** —— plan mode / ExitPlanMode / auto-compact / memory 指南 / allowedRules
- **hermes-agent** —— 会话反思 / skill_manager / 权限模式 / OpenRouter 目录集成
- **OpenClaw** —— Hub-Spoke Gateway / Agent Runtime 分层 / ToolRegistry + Policy / 安全模型
- **Nanobot** —— AgentRunner 循环 / Consolidator
- **OpenHarness** —— run_query while 循环 / AutoCompactState
- **AstrBot** —— SQLite WAL 经验

---

## License

[MIT](./LICENSE)
