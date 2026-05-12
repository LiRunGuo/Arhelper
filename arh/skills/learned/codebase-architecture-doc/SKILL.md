---
name: codebase-architecture-doc
description: Analyze project source code and generate architecture document
version: "1.0"
use_subagent: true
parameters:
  project_path:
    type: string
    required: true
    description: Absolute path to the project root directory
  output_path:
    type: string
    required: true
    description: Output markdown file path for the architecture document
    default: /tmp/architecture.md
tools:
  - glob
  - exec
  - read_file
  - write_file
max_turns: 20
---

# Codebase Architecture Document

Use when the user wants a comprehensive analysis of a project's source code structure, key modules, and design patterns, output as a markdown document.

## Execution Steps

1. `glob` list all files in `{project_path}` to get an overview of the project layout
2. `exec` run `cd {project_path} && find . -type f -name "*.py" | head -100` to enumerate Python source files (adjust extension as needed)
3. `read_file` the main configuration files (e.g., `pyproject.toml`, `setup.py`, `package.json`) to understand project metadata and dependencies
4. `read_file` the main entry points (e.g., `main.py`, `run.py`, `__init__.py` in root) to understand startup flow
5. `read_file` key module files identified from step 2 (e.g., core modules, agent loop, tool registry, gateway, plugins) to extract architecture details
6. `write_file` the compiled architecture document to `{output_path}` with sections: overview, directory structure, core modules, data flow, design patterns, file responsibilities

## Artifacts

- `{output_path}`: Markdown document containing project architecture analysis, including ASCII diagrams, module descriptions, and key design patterns