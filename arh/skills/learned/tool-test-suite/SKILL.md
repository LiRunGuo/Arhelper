---
name: tool-test-suite
description: Run comprehensive tests on all available tools and generate report
version: "1.0"
use_subagent: true
parameters:
  output_path:
    type: string
    required: true
    description: Path to write the test report (e.g., /tmp/tool_test_report.md)
    default: /tmp/tool_test_report.md
  tools_to_test:
    type: string
    required: false
    description: Comma-separated list of tool names to test; default "all"
    default: all
tools:
  - glob
  - grep
  - read_file
  - web_search
  - web_fetch
  - task_manage
  - search_paper
  - analyze_paper
  - find_references
  - literature_review
  - research_recommend
  - exec
  - process
  - spawn_subagent
  - run_skill
  - check_deadlines
  - find_similar
  - find_citations
  - export_citation
  - find_code
  - get_oa_pdf
  - crawl
max_turns: 30
---

# Tool Test Suite

Use when the user wants to verify that all (or a subset of) available tools are functioning correctly. This skill runs representative tests for each tool and compiles a structured report.

## Execution Steps

1. **Initialize test results** – Create an empty results dictionary via `task_manage` (action=create) to track pass/fail/error per tool.
2. **Test file tools** – Run `glob` (pattern `**/*.md`), `grep` (path `{repo_path}`, pattern `TODO`), `read_file` (a known file). Record results.
3. **Test web tools** – Run `web_search` (query `test query`), `web_fetch` (url `https://example.com`). Record results.
4. **Test task management** – Run `task_manage` (action=create, update, complete) to verify lifecycle.
5. **Test paper tools** – Run `search_paper` (query `large language model survey`), `analyze_paper` (on a found paper), `find_references`, `literature_review`, `research_recommend`. Record results.
6. **Test exec tools** – Run `exec` (foreground command `echo "test"`), `exec` (background with `sleep 3`), then `process` (action=poll) to retrieve output. Record results.
7. **Test subagent/skill tools** – Run `spawn_subagent` (simple task), `run_skill` (e.g., `codebase_inspection`). Record results.
8. **Test auxiliary tools** – Run `check_deadlines`, `find_similar`, `find_citations`, `export_citation`, `find_code`, `get_oa_pdf`, `crawl` (with safe parameters). Record results.
9. **Compile report** – Use `write_file` to output structured Markdown report to `{output_path}` with sections: ✅ Fully working, ⚠️ Partial/External issues, ❌ Needs fix.

## Artifacts

- `{output_path}`: Markdown report summarizing test results for each tool, including status, test description, and any error details.