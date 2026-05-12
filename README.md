# ARH — AI Research Helper

<p align="center">
  <strong>CLI-first Research Assistant Agent for AI Researchers</strong>
</p>

<p align="center">
  <a href="https://github.com/LiRunGuo/Arhelper"><img src="https://img.shields.io/badge/GitHub-LiRunGuo%2FArhelper-181717?style=for-the-badge&logo=github" alt="GitHub"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green?style=for-the-badge" alt="License: MIT"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.9%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.9+"></a>
  <img src="https://img.shields.io/badge/Status-0.2.0--alpha-orange?style=for-the-badge" alt="Status: Alpha">
</p>

ARH turns daily research workflows — "reading papers, searching code, running experiments, writing summaries" — into an Agent runtime with tool calling, context management, approval gates, and persistent sessions. CLI-first, with optional Telegram and other channels. All data stored locally (`~/.arh/`), your conversations, memories, and API keys never leave your machine.

<table>
<tr><td><b>Plan / Execute Hard-binding</b></td><td>Default mode only allows read-only tools. Write operations must go through planning + approval — no silent file modifications.</td></tr>
<tr><td><b>Three-layer Memory</b></td><td>Regex + LLM auto-extract user preferences / research directions; BM25 index for cross-session recall; LLM writes 4-section reflection summary at session end, auto-injected next time.</td></tr>
<tr><td><b>Skill Self-learning</b></td><td>Successful complex tasks automatically prompt to save as reusable Skill (requires user approval). Invoke via <code>/skill</code> or let LLM call directly.</td></tr>
<tr><td><b>Multi-LLM + Fallback</b></td><td>OpenAI / Anthropic / Ollama one-command switch; automatic fallback to backup models on failure with cooldown.</td></tr>
<tr><td><b>Auto Context Compression</b></td><td>When tokens exceed budget, LLM auto-summarizes old conversations, preserving system prompt + recent N turns + tool_call pairs.</td></tr>
<tr><td><b>Checkpoint & Resume</b></td><td>Session snapshots anytime, <code>--resume</code> to restore. No context loss on interruption.</td></tr>
<tr><td><b>Multi-channel Gateway</b></td><td>Hub-Spoke architecture: CLI / Telegram available; Feishu / WeChat in development. FastAPI exposes HTTP interface.</td></tr>
<tr><td><b>Research-specific Tools</b></td><td>arXiv / HuggingFace / GitHub / OpenReview crawlers, paper deep-dive, topic research, trend analysis, daily digest — out of the box.</td></tr>
</table>

---

## Installation

```bash
git clone https://github.com/LiRunGuo/Arhelper.git
cd Arhelper
pip install -e .
```

Or use Docker:

```bash
docker compose up
```

## Configuration (Important)

ARH supports three ways to configure LLM settings (in order of priority):

### 1. Environment Variables (Recommended)

Create `~/.arh/.env` file (NOT the project directory):

```bash
mkdir -p ~/.arh
cp .env.example ~/.arh/.env
$EDITOR ~/.arh/.env
```

Fill in at least:
```bash
# Required: Your LLM API Key
ARH_LLM_API_KEY=sk-or-v1-...    # OpenRouter key
# OR
ARH_LLM_API_KEY=sk-...           # OpenAI / DeepSeek direct key

# Optional: Custom API endpoint (for OpenRouter, Azure, etc.)
ARH_LLM_BASE_URL=https://openrouter.ai/api/v1

# Optional: Model name (default: gpt-3.5-turbo)
ARH_LLM_MODEL=deepseek/deepseek-v4-flash
```

You can also export in shell (for current session only):
```bash
export ARH_LLM_API_KEY="sk-..."
export ARH_LLM_BASE_URL="https://openrouter.ai/api/v1"
export ARH_LLM_MODEL="deepseek/deepseek-v4-flash"
```

### 2. Config File (`~/.arh/config.yaml`)

Copy and edit the config template:
```bash
cp config.yaml.example ~/.arh/config.yaml
$EDITOR ~/.arh/config.yaml
```

Key settings:
```yaml
llm:
  provider: "openai"        # openai / anthropic / deepseek / ollama / openrouter
  api_key: "${ARH_LLM_API_KEY}"  # Reference env var or put key directly
  base_url: "${ARH_LLM_BASE_URL}" # Custom endpoint (OpenRouter, etc.)
  model: "deepseek/deepseek-v4-flash"
  temperature: 0.7
  max_tokens: 2048
```

### 3. Project Directory (Legacy)

For development only: `config.yaml` or `.env` in project root (ARH will detect them, but **NOT recommended** for security).

---

## Provider Examples

### OpenRouter (Recommended - Access 200+ Models)

```bash
# ~/.arh/.env
ARH_LLM_API_KEY=sk-or-v1-...
ARH_LLM_BASE_URL=https://openrouter.ai/api/v1
ARH_LLM_MODEL=deepseek/deepseek-v4-flash
```

Search models: `/model search <keyword>`

### OpenAI

```bash
ARH_LLM_API_KEY=sk-...
ARH_LLM_BASE_URL=https://api.openai.com/v1
ARH_LLM_MODEL=gpt-4o
```

### DeepSeek (Direct)

```bash
ARH_LLM_API_KEY=sk-...
ARH_LLM_BASE_URL=https://api.deepseek.com
ARH_LLM_MODEL=deepseek-chat
```

### Ollama (Local)

```bash
# No API key needed
ARH_LLM_API_KEY=ollama
ARH_LLM_BASE_URL=http://localhost:11434/v1
ARH_LLM_MODEL=llama3
```

### Anthropic (Claude)

```bash
ARH_LLM_API_KEY=sk-ant-...
ARH_LLM_BASE_URL=https://api.anthropic.com
ARH_LLM_MODEL=claude-3-5-sonnet-20241022
```

---

Check installation status:

```bash
arh doctor
```

---

## Quick Start

```bash
arh                    # Interactive CLI (= arh chat)
arh chat               # Same as above
arh config             # View current configuration
arh config edit        # Open config.yaml with $EDITOR
arh config set K=V     # Change single config item
arh doctor             # Environment / dependency / key self-check
arh skills list         # List loaded skills
arh backup             # Package ~/.arh as tar.gz
arh version
```

Can also run with `python main.py` for the same subcommands without installation.

Resume last session:

```bash
arh chat --resume <session_id>
# Or
ARH_RESUME_SESSION=<session_id> arh chat
```

Switch model (no restart needed):

```
/model openai/gpt-4o          # Switch for current session
/model openai/gpt-4o --global # Persist to config.yaml
/model search attention        # Search OpenRouter model catalog
```

---

## Slash Commands

Available after entering `arh chat`. Full list in `arh/gateway/cli/completer.py`.

| Group | Commands | Description |
| --- | --- | --- |
| Session | `/new` `/reset` `/history` `/save` `/title` `/branch` `/retry` `/undo` | Session lifecycle |
| Context | `/compress` `/snapshot` `/usage` `/insights` | Manual compression, snapshot, token stats |
| Execution | `/stop` `/background` `/queue` `/steer` `/btw` | Abort / background / queue / side-channel |
| Tools | `/tools` `/skills` `/plugins` `/cron` | View available capabilities |
| Mode | `/mode` `/yolo` `/verbose` `/allow-rules` | Permission mode & approval memory |
| Model | `/model` `/llm` `/provider` | Runtime model switch (`--global` writes back to config) |
| Resume | `/resume` `/checkpoints` `/tasks` `/agents` | Resume from checkpoint / active tasks |
| Other | `/config` `/profile` `/env` `/debug` `/copy` `/reload` `/quit` | — |

---

## Security

ARH runs with maximum security posture by default:

- **Plan / Execute Hard-binding**: Agent can only use read-only tools by default. Write operations (file edits, command execution, crawling) must go through `task_manage(create)` to create a plan, then `exit_plan_mode` for approval.
- **ApprovalGate**: Dangerous commands (`rm -rf`, `dd`, `mkfs`, `shutdown`, `DROP TABLE`, etc. — 13 patterns) are automatically intercepted with `y / a / n` three-way prompt. Press `a` to remember and skip future prompts for same command fingerprint.
- **PermissionMode 4 levels**: `default` (plan hard-binding) → `plan` (read-only) → `acceptEdits` (allow edits) → `yolo` (allow all, use with caution).
- **Gateway Authentication**: `config.yaml` `gateway.security.auth_mode` supports `none` / `token` / `password`. When set to `token` or `password`, unauthenticated requests are rejected.
- **SSRF Protection**: `web_fetch` tool has built-in SSRF Guard that blocks requests to internal network addresses.
- **Filesystem Policy**: `fs_policy` whitelist / blacklist to restrict paths Agent can read/write.
- **`.env` Isolation**: Sensitive info (API keys) stored in `.env`, included in `.gitignore`, never committed.

---

## Built-in Skills

Location: `arh/skills/builtin/`. Format: YAML frontmatter + Markdown body.

| Skill | Purpose |
| --- | --- |
| `arxiv` | Search, parse arXiv papers, output metadata + abstract + BibTeX |
| `paper_deep_dive` | Paper's problem background / method innovation / experiments / limitations & insights |
| `topic_research` | Complete research survey on a topic, structured report (theme / methods / datasets / gaps) |
| `trend_analysis` | Trend hotspots and evolution paths in a field |
| `daily_digest` | Today's curated digest from arXiv / HuggingFace / GitHub |
| `ocr_documents` | PDF / scanned document text extraction (pymupdf + marker-pdf) |
| `codebase_inspection` | Repository health (scale / language / TODO / dependencies) |
| `github_code_review` | Analyze git diff, provide bug / security / style / performance suggestions |
| `systematic_debugging` | 4-stage root cause analysis, no code changes allowed without understanding root cause |
| `test_driven_development` | RED / GREEN / REFACTOR three-phase TDD |
| `writing_plans` | Executable plan generator for multi-step tasks |

**Self-learning Skill**: After successful complex tasks (5+ tool calls, no fatal errors), ARH automatically prompts whether to save as Skill. After confirmation, writes to `arh/skills/learned/`, auto-loaded on next startup, reusable via `/skill` or LLM tool call.

---

## Built-in Tools

31 tools, directly callable by Agent. Security policies in `arh/tools/registry.py`.

| Category | Tools | Description |
| --- | --- | --- |
| File | `read_file` `write_file` `edit_file` `glob` `grep` | Read/write / search / replace |
| Execution | `exec` `process` | Shell commands + subprocess management |
| Network | `web_fetch` `web_search` `crawl` | Web scraping / search / crawlers (with SSRF protection) |
| Paper Search | `search_paper` `search_openalex` | Multi-source paper search / OpenAlex precise search |
| Paper Analysis | `analyze_paper` `find_citations` `find_references` `find_similar` | Paper analysis / citation chain / references / similar papers |
| Open Access | `check_oa` | Unpaywall open access detection + PDF links |
| Citation Export | `export_citation` | BibTeX / RIS / APA / MLA format export |
| Literature Review | `literature_review` | Multi-source search + topic clustering + trend analysis |
| Daily Digest | `get_daily_papers` | arXiv / HuggingFace / GitHub daily digest |
| Topic Suggestion | `research_recommend` | Topic / direction suggestions |
| Agent | `task_manage` `enter_plan_mode` `exit_plan_mode` `spawn_subagent` `run_skill` `resume_task` | Task / plan / sub-agent / skill scheduling |

---

## Configuration Reference

> **See [Configuration (Important)](#configuration-important) section above for detailed setup guide.**

### Key `config.yaml` Settings

```yaml
llm:
  provider: "openai"        # openai / anthropic / deepseek / ollama
  api_key: "${ARH_LLM_API_KEY}"  # Reference env var or put key directly
  base_url: "${ARH_LLM_BASE_URL}" # Custom endpoint (OpenRouter, etc.)
  model: "deepseek/deepseek-v4-flash"
  temperature: 0.7
  max_tokens: 2048
  fallback:
    enabled: true
    fallback_models: []     # e.g. ["openai/gpt-4o", "ollama/llama3"]

crawler:
  unpaywall_email: ""            # Required, Unpaywall API needs it
  crossref_email: ""             # Recommended, enters Crossref polite pool
  openalex_email: ""             # Optional, enters OpenAlex polite pool

gateway:
  security:
    auth_mode: "none"        # none / token / password
```

### Environment Variables

| Variable | Purpose | Example |
| --- | --- | --- |
| `ARH_LLM_API_KEY` | LLM API key (**required**) | `sk-...` |
| `ARH_LLM_BASE_URL` | Custom API endpoint | `https://openrouter.ai/api/v1` |
| `ARH_LLM_MODEL` | Override default model | `deepseek/deepseek-v4-flash` |
| `ARH_DEBUG` | Debug mode | `true` |
| `ARH_GATEWAY_PORT` | Gateway port | `8900` |
| `ARH_GATEWAY_TOKEN` | Gateway auth token | `my-secret-token` |
| `ARH_RESUME_SESSION` | Resume specified session | `20260507-abc123` |
| `UNPAYWALL_EMAIL` | Unpaywall API email (required) | `you@example.com` |
| `CROSSREF_EMAIL` | Crossref API email (recommended) | `you@example.com` |
| `OPENALEX_EMAIL` | OpenAlex API email (optional) | `you@example.com` |

> Environment variables can be referenced in `config.yaml` as `${ENV_VAR}`.

---

## Project Structure

```
arh/
├── cli_entry.py          # CLI entry point (argparse subcommands)
├── core/                 # App lifecycle / agent_loop / context_engine / logger / paths
├── runtime/              # AgentRuntime / approval / permission_mode / checkpoint / session_reflector / skill_extractor
├── tools/                # 31 LLM-callable tools + registry + ssrf_guard
├── data/                 # SQLAlchemy ORM + SQLite database (auto-migration)
├── server/               # FastMCP server (SSE/stdio dual mode)
├── gateway/              # Hub-Spoke control plane (cli ✅ / telegram ✅ / feishu 🔧 / wechat 🔧 / api)
├── llm/                  # providers / provider_registry / prompt_cache / openrouter_catalog
├── crawler/              # arxiv / huggingface / github / openreview
├── research/             # s2_client / openalex_client / crossref_client / unpaywall_client / pwc_client / search_orchestrator / keyword_translator
├── interaction/          # memory / memory_index / memory_recall / auto_memory / persona / nlu
├── skills/               # builtin (11) + learned skill loader
├── ui/                   # console / theme / renderer (rich TUI)
└── plugins/              # Built-in plugins (help / daily_push)
tests/                    # pytest cases (248 passed, 2 xfailed, covering approval/compression/session isolation/model switch/UI/CLI/academic tools/hallucination check)
docs/                     # Sub-module docs (e.g. TELEGRAM_SETUP.md)
main.py                   # Compatibility entry (= arh.cli_entry)
```

---

## Testing

```bash
pip install -e ".[dev]"
pytest                  # 248 passed, 2 xfailed
```

Coverage: approval fingerprint, context compression, logging system, session_id isolation, model switching, UI rendering, CLI commands, academic toolchain, hallucination check.

---

## Architecture

See [`ARCHITECTURE.md`](./ARCHITECTURE.md) for detailed architecture — layered diagram, module responsibilities, complete data flow of a single request, and extension points (adding tools / providers / channels / skills).

---

## Contributing

```bash
git clone https://github.com/LiRunGuo/Arhelper.git
cd Arhelper
pip install -e ".[dev]"
pytest                  # Confirm all tests pass
```

Development guidelines:

- **Code style**: `ruff check --fix` (line-length = 100, target = py39)
- **New tool**: Create new module in `arh/tools/`, inherit `BaseTool`, implement `name` / `description` / `parameters` / `run()`. `registry.auto_discover()` will automatically find it.
- **New API Client**: Create new module in `arh/research/`, inherit `BaseAPIClient` (with rate limiting, retry, timeout), call as needed in corresponding tools.
- **New Skill**: Write `.md` (YAML frontmatter + body) in `arh/skills/builtin/`, `SkillLoader` auto-loads it.
- **New LLM Provider**: Inherit `BaseLLMProvider` in `arh/llm/providers/`, implement `chat` / `stream`.
- **New Channel**: Implement `init / start / stop / send` in `arh/gateway/<channel>/`.

---

## Acknowledgments

ARH is an original implementation, written from scratch in Python. The
architectural patterns below were studied as **design inspiration** —
no source code was copied, vendored, or transcribed from these projects.
See [`NOTICE`](./NOTICE) for the full attribution and per-project
inspiration scope.

| Project | License | Inspiration scope (ideas only) |
|---|---|---|
| [Claude Code](https://www.anthropic.com/claude-code) | proprietary | plan mode, ExitPlanMode, auto-compact, memory guide, allowedRules |
| [hermes-agent](https://github.com/NousResearch/hermes-agent) | MIT | Session reflection, skill_manager, PermissionMode, OpenRouter catalog |
| [OpenClaw](https://github.com/openclaw/openclaw) | MIT | Hub-Spoke Gateway, AgentRuntime layering, ToolRegistry + Policy, security model |
| [Nanobot](https://github.com/HKUDS/nanobot) | MIT | AgentRunner loop, Consolidator |
| [OpenHarness](https://github.com/HKUDS/OpenHarness) | MIT | run_query while-loop, AutoCompactState, streaming timeout strategy |
| [AstrBot](https://github.com/AstrBotDevs/AstrBot) | **AGPL-3.0** ⚠️ | SQLite WAL convention, multi-platform adapter naming (general patterns from public docs only — **no code derived**) |

> **AGPL note**: AstrBot is licensed under AGPL-3.0, a strong copyleft
> license. ARH deliberately contains **no AstrBot source code**; only
> publicly-documented architectural conventions (e.g. enabling SQLite
> WAL mode) were referenced. Future contributions that would actually
> port AstrBot code MUST be rejected, otherwise the entire ARH project
> would have to relicense to AGPL-3.0.

---

## License

[MIT](./LICENSE) © 2025-2026 ARH Contributors

ARH itself is MIT-licensed. Third-party Python dependencies retain
their own licenses; see [`NOTICE`](./NOTICE) for the full list.
