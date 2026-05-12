#!/usr/bin/env python3
"""Translate ALL _DESC and _STATIC_DESC in tool files."""
import re
import os
from pathlib import Path

# Translations for tool descriptions
TRANSLATIONS = {
    # exec_cmd.py
    '执行 shell 命令（/bin/sh -c）。支持前台/后台模式。': 'Execute shell command (/bin/sh -c). Supports foreground/background mode.',
    '默认前台：在 yield_ms 毫秒内完成即返回完整 stdout+stderr with exit_code': '- Default foreground: returns full stdout+stderr with exit_code if completed within yield_ms ms',
    'timeout未完成：自动后台化，返回 session_id 供 process tool 后续查询/控制': '- Timeout not completed: auto background, returns session_id for process tool to query/control',
    'background=true：立即后台化': '- background=true: immediate background',
    '适用场景：跑测试 / 构建 / 训练脚本 / 文件处理 / git 操作等任何命令式任务。': '\nUse cases: run tests / build / training scripts / file processing / git operations, etc.',
    
    # read_file.py
    '读取本地文件内容（带行号显示，类似 cat -n）。': 'Read local file content (with line numbers, like cat -n).',
    '默认读取前 2000 行': '- Default read first 2000 lines',
    '大文件请用 offset（起始行号，from 1 start）+ limit 分块读取': '- For large files, use offset (start line, from 1) + limit to read in chunks',
    '超过 2000 字符的行会被截断': '- Lines exceeding 2000 characters will be truncated',
    '支持任何文本文件；二进制文件会以替代字符显示': '- Supports any text file; binary files will display with replacement characters',
    
    # write_file.py
    '创建文件或完全覆盖已有文件。': 'Create file or fully overwrite existing file.',
    '文件不存在 → 创建（含父目录）': '- File not exists → create (including parent directory)',
    '文件已存在 → 完全覆盖': '- File already exists → fully overwrite',
    '如果只想修改文件局部内容，请用 edit_file tool（精确替换）': '- If you only want to modify file content locally, please use edit_file tool (precise replacement)',
    '受 fs_policy 限制：默认禁止访问 .env / *.key / secrets/* 等敏感文件': '- Restricted by fs_policy: default prohibits access to .env / *.key / secrets/* and other sensitive files',
    
    # edit_file.py
    '在已有文件中做精确字符串替换。': 'Make precise string replacement in existing file.',
    'old_string 必须与文件中某段完全匹配（含空白、缩进）': '- old_string must match exactly a segment in the file (including whitespace, indentation)',
    '默认 old_string 在文件中必须唯一；不唯一时设 replace_all=true 全局替换': '- By default old_string must be unique in file; set replace_all=true for global replacement when not unique',
    'old_string == new_string 会报错（无意义替换）': '- old_string == new_string will raise error (meaningless replacement)',
    '适合改 1-3 行；批量重写请用 write_file': '- Suitable for 1-3 lines; for batch rewrite use write_file',
    
    # grep.py
    '搜索文件内容（支持正则）。优先用 ripgrep，否则回退 Python re。': 'Search file content (supports regex). Prefers ripgrep, falls back to Python re.',
    "output_mode='files_with_matches'（默认）：只返回匹配的文件路径": "- output_mode='files_with_matches' (default): only return matching file paths",
    "output_mode='content': 返回匹配行内容（含行号）": "- output_mode='content': return matching line content (with line numbers)",
    "output_mode='count': 返回每个文件的匹配数": "- output_mode='count': return match count for each file",
    "glob 过滤如 '*.py'，type 过滤如 'py'/'rust'/'js'": "- glob filter like '*.py', type filter like 'py'/'rust'/'js'",
    '-i 大小写不敏感；-n 显示行号；-A/-B/-C 上下文行（仅 content mode）': '-i case insensitive; -n display line numbers; -A/-B/-C context lines (content mode only)',
    
    # glob_files.py
    '按 glob 模式查找文件路径，按修改时间倒序返回。': 'Find file paths by glob pattern, return sorted by modification time.',
    'Example pattern：': 'Example patterns:',
    "  - '**/*.py'        匹配所有 Python 文件": "  - '**/*.py'        matches all Python files",
    "  - 'src/**/*.tsx'   匹配 src 下所有 tsx": "  - 'src/**/*.tsx'   matches all tsx under src",
    "  - 'tests/test_*.py' 匹配 tests 下 test_ 开头": "  - 'tests/test_*.py' matches test_ prefixed files under tests",
    '默认在 workspace 根目录搜索；用 path parameter 指定子目录。': 'Default search in workspace root directory; use path parameter to specify subdirectory.',
    
    # spawn_subagent.py
    '触发一个子 Agent 执行隔离子任务。': 'Trigger a sub-agent to execute isolated subtask.',
    '适用于需要多步 tool call 的深度任务（如对比分析、深度调研），避免在父 Agent 的 context 中堆积中间过程。': 'Suitable for deep tasks requiring multiple tool calls (e.g., comparative analysis, in-depth research), avoiding accumulation of intermediate processes in parent Agent\'s context.',
    '子 Agent 有强约束：只返回结构化结果，不对话、不追问、静默 call tool。': 'Sub-agent has strong constraints: only return structured results, no conversation, no follow-up questions, silent tool calls.',
    '可选限定子 Agent 可用 tool。': 'Optionally restrict sub-agent\'s available tools.',
    
    # crawl.py
    '触发数据爬取任务。可指定平台（arxiv/github/huggingface/openreview/semanticscholar/openalex/pwc/dblp/ccf）进行数据采集。当用户需要获取最新数据或更新数据库时使用。': 'Trigger data crawling task. Can specify platform (arxiv/github/huggingface/openreview/semanticscholar/openalex/pwc/dblp/ccf) for data collection. Use when user needs to get latest data or update database.',
}

def translate_file(filepath):
    """Translate _DESC/_STATIC_DESC in a file."""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()
        
        original = content
        replaced = 0
        
        for zh, en in TRANSLATIONS.items():
            if zh in content:
                content = content.replace(zh, en)
                replaced += 1
        
        if content != original:
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(content)
            return replaced
        return 0
        
    except Exception as e:
        print(f'ERROR {filepath}: {e}')
        return 0

def main():
    # Find all tool files
    tool_files = []
    for root, dirs, files in os.walk('arh/tools'):
        dirs[:] = [d for d in dirs if d not in ('__pycache__', 'venv')]
        for file in files:
            if file.endswith('.py') and not file.startswith('test_'):
                fp = Path(root) / file
                tool_files.append(str(fp))
    
    print(f'Checking {len(tool_files)} tool files...')
    
    total_replaced = 0
    files_processed = 0
    
    for fp in tool_files:
        replaced = translate_file(fp)
        if replaced > 0:
            print(f'  Translated {replaced} items in {fp}')
            total_replaced += replaced
            files_processed += 1
    
    print(f'\nDone! Processed {files_processed} files, {total_replaced} total translations')

if __name__ == '__main__':
    main()
