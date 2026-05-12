# Configuration Reference

ARH supports three orthogonal configuration mechanisms, all of which compose
together. This document describes their precedence and recommended usage.

## TL;DR

```
┌────────────────────────────────────────────────────────────┐
│  Highest precedence  → 5. Shell env (export ARH_LLM_*)     │
│                        4. ~/.arh/.env                      │
│                        3. project_root/.env                │
│                        2. ~/.arh/config.yaml               │
│  Lowest precedence   → 1. Pydantic defaults (config.py)    │
└────────────────────────────────────────────────────────────┘
```

**Quick start:**
```bash
mkdir -p ~/.arh
cp .env.example ~/.arh/.env
$EDITOR ~/.arh/.env             # set ARH_LLM_API_KEY
arh                              # done
```

---

## Detailed precedence

### 1. Built-in defaults (`arh/core/config.py`)

Pydantic models declare default values for every setting. These are the
fallback when nothing else specifies a value.

| Field | Default |
|---|---|
| `llm.provider` | `openai` |
| `llm.model` | `gpt-3.5-turbo` |
| `llm.max_tokens` | `65536` |
| `llm.idle_timeout` | `300.0s` |
| `llm.hard_deadline` | `3600.0s` |

### 2. `~/.arh/config.yaml` (persistent config)

User-editable YAML. Created on first run. Edit with:

```bash
arh config edit
```

YAML values **override** built-in defaults.

YAML can reference environment variables with `${VAR_NAME}`:

```yaml
llm:
  api_key: "${ARH_LLM_API_KEY}"   # resolved at load time
  base_url: "${ARH_LLM_BASE_URL}"
```

### 3. `project_root/.env` (development convenience)

Loaded **only when a `.env` file exists in the current working directory**.
Intended for developers running `arh` from inside a checked-out source tree
who want per-project overrides (e.g. test against a different model).

⚠️ **Do not commit this file** — `.gitignore` already excludes it, but
you should still avoid putting production keys here.

### 4. `~/.arh/.env` (user-level secrets)

The recommended place for **production API keys**. Loaded after the cwd
`.env`, so keys defined in **both** files take their value from cwd
(developer override). Keys defined **only** in `~/.arh/.env` still load.

This file is **never** seen by Git (it lives outside any repository).

### 5. Shell environment variables (highest)

Already-exported environment variables (e.g. set by your shell rc, CI
runner, or `docker run -e`) **always win**. The two `.env` files use
`os.environ.setdefault()`, so they never overwrite a key the shell
already provided.

```bash
ARH_LLM_API_KEY=sk-... arh   # one-shot override
```

---

## Recognized environment variables

| Variable | Purpose | Where used |
|---|---|---|
| `ARH_HOME` | Override `~/.arh` location | paths.py |
| `ARH_CONFIG` | Override `config.yaml` path | paths.py |
| `ARH_LLM_API_KEY` | LLM API key | core/config.py |
| `ARH_LLM_BASE_URL` | Custom LLM endpoint | providers/* |
| `ARH_LLM_MODEL` | Override default model | runtime/agent_runtime.py |
| `ARH_DEBUG` | `true` → write DEBUG to logs/arh.log + logs/llm_raw.log | core/logger.py |
| `ARH_CONSOLE_LOG` | `INFO` / `DEBUG` etc. — also stream to console | core/logger.py |
| `ARH_RESUME_SESSION` | Auto-resume the named session on launch | gateway/cli/adapter.py |
| `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `DEEPSEEK_API_KEY` | Provider-specific keys | llm/providers_def.py |
| `ARH_OPENALEX_EMAIL` / `ARH_CROSSREF_EMAIL` / `ARH_UNPAYWALL_EMAIL` | Polite-pool emails | research/* |
| `HTTPS_PROXY` / `HTTP_PROXY` | HTTP proxy | research/analyzer.py, crawler/base.py |

---

## Where data lives

By default everything lives under `~/.arh/`:

```
~/.arh/
├── .env             # user secrets (NOT versioned)
├── config.yaml      # persistent settings
├── data/
│   ├── arh.db       # SQLite (sessions, tasks, memories)
│   ├── audit.log    # security audit trail
│   ├── memory/      # markdown long-term memories
│   └── llm_state/   # /llm set runtime overrides
├── logs/
│   ├── arh.log      # main activity log (rotated)
│   ├── errors.log   # WARNING+ only
│   └── llm_raw.log  # only when ARH_DEBUG=true
├── skills/
│   └── learned/     # auto-saved Skills
└── cache/           # ephemeral
```

Set `ARH_HOME` to relocate the entire tree (useful for multiple isolated
profiles).

---

## Common patterns

**Switch model just for one shell:**
```bash
ARH_LLM_MODEL=anthropic/claude-3-5-sonnet arh
```

**Run with a fresh, isolated profile:**
```bash
ARH_HOME=/tmp/arh-test arh
```

**Capture every LLM byte for debugging:**
```bash
ARH_DEBUG=true arh
# Then in another terminal:
tail -f ~/.arh/logs/llm_raw.log
```

**Use OpenRouter + DeepSeek:**
```bash
# in ~/.arh/.env
ARH_LLM_API_KEY=sk-or-v1-...
ARH_LLM_BASE_URL=https://openrouter.ai/api/v1
ARH_LLM_MODEL=deepseek/deepseek-v3
```
