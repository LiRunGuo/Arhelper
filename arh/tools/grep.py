"""
grep tool - content search

Reference Claude Code's Grep tool:
- Prioritizes ripgrep (rg); falls back to Python re implementation when unavailable
- Output modes: files_with_matches (default) / content / count
- Supports glob/type filtering, context lines
"""

import asyncio
import os
import re
import shutil
from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)


_DESC = (
    "Search file content (supports regex). Prefers ripgrep, falls back to Python re.\n"
    "- output_mode='files_with_matches' (default): only return matching file paths\n"
    "- output_mode='content': return matching line content (with line numbers)\n"
    "- output_mode='count': return match count for each file\n"
    "- glob filter like '*.py', type filter like 'py'/'rust'/'js'\n"
    "- -i case insensitive; -n display line numbers; -A/-B/-C context lines (content mode only)"
)


# 简单's type → 扩展名map（rg not可用时）
TYPE_EXTENSIONS = {
    "py": [".py"],
    "python": [".py"],
    "js": [".js", ".mjs", ".cjs"],
    "ts": [".ts", ".tsx"],
    "rust": [".rs"],
    "go": [".go"],
    "java": [".java"],
    "c": [".c", ".h"],
    "cpp": [".cpp", ".hpp", ".cc", ".hh"],
    "md": [".md"],
    "yaml": [".yaml", ".yml"],
    "json": [".json"],
}


class GrepTool(BaseTool):
    concurrency_class = "read_only"

    @property
    def name(self) -> str:
        return "grep"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Regular expression pattern",
                },
                "path": {
                    "type": "string",
                    "description": "Search directory or file (optional, default workspace root)",
                },
                "glob": {
                    "type": "string",
                    "description": "Glob filter (e.g. '*.py')",
                },
                "type": {
                    "type": "string",
                    "description": "File type filter (e.g. py/rust/js/go)",
                },
                "output_mode": {
                    "type": "string",
                    "enum": ["files_with_matches", "content", "count"],
                    "description": "Output mode (default files_with_matches)",
                },
                "-i": {
                    "type": "boolean",
                    "description": "Case insensitive",
                },
                "-n": {
                    "type": "boolean",
                    "description": "Display line numbers in content mode (default true)",
                },
                "-A": {"type": "integer", "description": "Display N lines after match in content mode"},
                "-B": {"type": "integer", "description": "Display N lines before match in content mode"},
                "-C": {"type": "integer", "description": "Display N lines before and after match in content mode"},
                "head_limit": {
                    "type": "integer",
                    "description": "Limit number of output items (default 200)",
                },
            },
            "required": ["pattern"],
        }

    def is_read_only(self) -> bool:
        return True

    def get_timeout(self) -> float:
        return 30.0

    def get_max_result_chars(self) -> int:
        return 30000

    def get_display_summary(self) -> str:
        return "searchfile内容"

    async def execute(self, **kwargs) -> ToolResult:
        pattern = self._require_str(kwargs, "pattern", "pattern")
        path = self._optional_str(kwargs, "path")
        glob_pat = self._optional_str(kwargs, "glob")
        type_filter = self._optional_str(kwargs, "type")
        output_mode = self._optional_str(kwargs, "output_mode", default="files_with_matches")
        case_insensitive = bool(kwargs.get("-i", False))
        show_line_numbers = bool(kwargs.get("-n", True))
        after = self._optional_int(kwargs, "-A", default=0, min_val=0, max_val=20)
        before = self._optional_int(kwargs, "-B", default=0, min_val=0, max_val=20)
        context = self._optional_int(kwargs, "-C", default=0, min_val=0, max_val=20)
        head_limit = self._optional_int(kwargs, "head_limit", default=200, min_val=1, max_val=2000)

        if context > 0:
            after = max(after, context)
            before = max(before, context)

        if output_mode not in ("files_with_matches", "content", "count"):
            return ToolResult.input_error(
                f"output_mode 仅support files_with_matches/content/count, got {output_mode}",
                param="output_mode",
            )

        from arh.runtime.fs_policy import fs_policy
        try:
            search_path = fs_policy.validate_path(path or ".", operation="read")
        except Exception as e:
            return ToolResult.input_error(str(e), param="path")

        # 优先用 ripgrep
        rg_bin = shutil.which("rg")
        if rg_bin:
            return await self._rg_search(
                rg_bin, pattern, search_path, glob_pat, type_filter,
                output_mode, case_insensitive, show_line_numbers,
                after, before, head_limit,
            )
        else:
            return self._python_search(
                pattern, search_path, glob_pat, type_filter,
                output_mode, case_insensitive, show_line_numbers,
                after, before, head_limit,
            )

    # ---- ripgrep 后端 ----
    async def _rg_search(
        self, rg_bin, pattern, search_path, glob_pat, type_filter,
        output_mode, case_insensitive, show_line_numbers,
        after, before, head_limit,
    ) -> ToolResult:
        args = [rg_bin]

        if output_mode == "files_with_matches":
            args.append("-l")
        elif output_mode == "count":
            args.append("-c")
        else:  # content
            if show_line_numbers:
                args.append("-n")
            if after > 0:
                args.extend(["-A", str(after)])
            if before > 0:
                args.extend(["-B", str(before)])

        if case_insensitive:
            args.append("-i")
        if glob_pat:
            args.extend(["-g", glob_pat])
        if type_filter:
            args.extend(["-t", type_filter])

        # head limit via --max-count? rg --max-count is per-file 限制，这里用 -m not合适
        # 直接限制总output，用 ! head not雅；改为 Python 端截断
        args.extend(["--", pattern, search_path])

        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=25.0)
        except asyncio.TimeoutError:
            return ToolResult.network_error("ripgrep timeout")
        except Exception as e:
            return ToolResult.internal_error(f"ripgrep failed: {e}")

        stdout = stdout_b.decode("utf-8", errors="replace")
        stderr = stderr_b.decode("utf-8", errors="replace")

        # rg exit code: 0=有匹配, 1=无匹配, 2=error
        if proc.returncode == 1:
            return ToolResult.ok(
                f"未匹配 pattern={pattern!r}",
                data={"matches": 0, "pattern": pattern, "path": search_path},
            )
        if proc.returncode == 2:
            return ToolResult.internal_error(f"ripgrep error: {stderr.strip()[:300]}")

        lines = [l for l in stdout.splitlines() if l]
        truncated = len(lines) > head_limit
        lines = lines[:head_limit]

        # output
        body = "\n".join(lines)
        if truncated:
            body += f"\n... (ed截断to {head_limit} row)"

        return ToolResult.ok(
            output=body,
            data={
                "pattern": pattern,
                "output_mode": output_mode,
                "lines": len(lines),
                "truncated": truncated,
                "backend": "ripgrep",
            },
        )

    # ---- Python re 后端 ----
    def _python_search(
        self, pattern, search_path, glob_pat, type_filter,
        output_mode, case_insensitive, show_line_numbers,
        after, before, head_limit,
    ) -> ToolResult:
        try:
            regex = re.compile(pattern, re.IGNORECASE if case_insensitive else 0)
        except re.error as e:
            return ToolResult.input_error(f"Invalid regex pattern: {e}", param="pattern")

        # 收集候选file
        candidates: List[str] = []
        if os.path.isfile(search_path):
            candidates = [search_path]
        else:
            for root, dirs, files in os.walk(search_path):
                # skip常见无关directory
                dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__", ".venv", "venv")]
                for fn in files:
                    full = os.path.join(root, fn)
                    if glob_pat:
                        import fnmatch as fnm
                        if not fnm.fnmatch(fn, glob_pat):
                            continue
                    if type_filter:
                        exts = TYPE_EXTENSIONS.get(type_filter.lower())
                        if exts and not any(fn.endswith(e) for e in exts):
                            continue
                    candidates.append(full)

        results_files = []
        results_count: Dict[str, int] = {}
        results_content_lines: List[str] = []

        for fp in candidates:
            try:
                with open(fp, "r", encoding="utf-8", errors="replace") as f:
                    content_lines = f.readlines()
            except Exception:
                continue

            matched_line_idx = []
            for i, line in enumerate(content_lines):
                if regex.search(line):
                    matched_line_idx.append(i)

            if not matched_line_idx:
                continue

            results_files.append(fp)
            results_count[fp] = len(matched_line_idx)

            if output_mode == "content":
                rel = fp
                try:
                    from arh.runtime.fs_policy import fs_policy
                    rel = os.path.relpath(fp, fs_policy.workspace_root)
                except Exception:
                    pass
                # 收集匹配row（含上下文）
                printed = set()
                for idx in matched_line_idx:
                    start = max(0, idx - before)
                    end = min(len(content_lines), idx + after + 1)
                    for j in range(start, end):
                        if j in printed:
                            continue
                        printed.add(j)
                        line_text = content_lines[j].rstrip("\n")
                        if show_line_numbers:
                            results_content_lines.append(f"{rel}:{j+1}:{line_text}")
                        else:
                            results_content_lines.append(f"{rel}:{line_text}")
                    # 加分隔
                    if before or after:
                        results_content_lines.append("--")

        # outputformat
        if output_mode == "files_with_matches":
            truncated = len(results_files) > head_limit
            results_files = results_files[:head_limit]
            if not results_files:
                return ToolResult.ok(f"未匹配 pattern={pattern!r}", data={"matches": 0})
            rel_paths = []
            from arh.runtime.fs_policy import fs_policy
            for fp in results_files:
                try:
                    rel_paths.append(os.path.relpath(fp, fs_policy.workspace_root))
                except ValueError:
                    rel_paths.append(fp)
            body = "\n".join(rel_paths)
            if truncated:
                body += f"\n... (ed截断 {head_limit})"
            return ToolResult.ok(output=body, data={
                "matches": len(results_files), "files": results_files,
                "backend": "python",
            })
        elif output_mode == "count":
            sorted_counts = sorted(results_count.items(), key=lambda x: -x[1])[:head_limit]
            from arh.runtime.fs_policy import fs_policy
            lines = []
            for fp, n in sorted_counts:
                try:
                    rel = os.path.relpath(fp, fs_policy.workspace_root)
                except ValueError:
                    rel = fp
                lines.append(f"{rel}:{n}")
            body = "\n".join(lines) if lines else f"未匹配 pattern={pattern!r}"
            return ToolResult.ok(output=body, data={"counts": dict(sorted_counts), "backend": "python"})
        else:  # content
            truncated = len(results_content_lines) > head_limit
            output_lines = results_content_lines[:head_limit]
            body = "\n".join(output_lines)
            if truncated:
                body += f"\n... (ed截断 {head_limit})"
            if not output_lines:
                return ToolResult.ok(f"未匹配 pattern={pattern!r}", data={"matches": 0})
            return ToolResult.ok(output=body, data={
                "lines": len(output_lines), "truncated": truncated, "backend": "python",
            })
