#!/usr/bin/env python3
"""Translate _DESC in tool files - simple version."""
import re
import os
from pathlib import Path

# Simple translations for _DESC content
TRANSLATIONS = {
    'read本地file内容（带row号display，class似 cat -n）。': 'Read local file content (with line numbers, like cat -n).',
    '默认read前 2000 row': 'Default read first 2000 lines',
    '大file请用 offset（起始row号，from 1 start）+ limit 分块read': 'For large files, use offset (start line, from 1) + limit to read in chunks',
    '超ed 2000 字符\'srow会被截断': 'Lines exceeding 2000 characters will be truncated',
    'support任何文本file；二进制file会以替代字符display': 'Supports any text file; binary files will display with replacement characters',
    
    'create file或完全覆盖已有file。': 'Create file or fully overwrite existing file.',
    '写入本地file（完全覆盖）。': 'Write local file (fully overwrite).',
    '在已有file中做精确字符串替换。': 'Make precise string replacement in existing file.',
    
    '搜索file内容（support正则）。优先用 ripgrep，否则回退 Python re。': 'Search file content (supports regex). Prefers ripgrep, falls back to Python re.',
    '按 glob 模式查找file路径，按修改时间倒序return。': 'Find file paths by glob pattern, return sorted by modification time.',
    
    '触发一个子 Agent 执行隔离子任务。': 'Trigger a sub-agent to execute isolated subtask.',
    '触发一个子 Agent 并行执行多个隔离子任务。': 'Trigger sub-agents to execute multiple isolated subtasks in parallel.',
}

def translate_file(filepath):
    """Translate _DESC in a file."""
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
    # Find all tool files with _DESC
    tool_files = []
    for root, dirs, files in os.walk('arh/tools'):
        dirs[:] = [d for d in dirs if d not in ('__pycache__', 'venv')]
        for file in files:
            if file.endswith('.py') and not file.startswith('test_'):
                fp = Path(root) / file
                try:
                    with open(fp, 'r', encoding='utf-8') as f:
                        if '_DESC' in f.read():
                            tool_files.append(str(fp))
                except:
                    pass
    
    print(f'Found {len(tool_files)} tool files with _DESC')
    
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
