---
name: source-code-architecture-analysis
description: Analyze source code repo and generate architecture document
version: "1.0"
use_subagent: true
parameters:
  repo_path:
    type: string
    required: true
    description: Absolute path to the source code repository to analyze
  output_path:
    type: string
    required: true
    description: Output markdown file path for the architecture document
    default: /tmp/ARCHITECTURE.md
tools:
  - glob
  - exec
  - read_file
  - write_file
max_turns: 10
---

# Source Code Architecture Analysis

Use when the user wants to understand the high-level architecture of a codebase (e.g., Claude Code sourcemap) and produce a structured markdown document covering core modules, data flow, and design patterns.

## Execution Steps

1. `glob` list top-level files and directories in {repo_path} to understand project structure
2. `exec` run `find {repo_path} -type f \( -name "*.ts" -o -name "*.js" -o -name "*.json" \) | head -50` to locate key source files
3. `read_file` read `package.json` (if exists) to identify entry points and dependencies
4. `read_file` read core modules (e.g., main entry, bridge, task/tool system, state management) based on file names and directory structure
5. `write_file` output a comprehensive architecture document to {output_path}, covering: module overview, data flow, design patterns, key components, and file relationships

## Artifacts

- `{output_path}`: Markdown document with architecture analysis (core modules, data flow, design patterns, file map)