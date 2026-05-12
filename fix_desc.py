#!/usr/bin/env python3
"""Simple script to translate _DESC in tool files."""
import os
import re
from pathlib import Path

def translate_desc_file(filepath):
    """Translate _DESC in a single file by reading and replacing."""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()
        
        if '_DESC' not in content:
            return False
        
        original = content
        
        # Translate common patterns in _DESC
        translations = [
            ('搜索文件内容（支持正则）。优先用 ripgrep，否则回退 Python re。',
             'Search file content (supports regex). Prefers ripgrep, falls back to Python re.'),
            ('output_mode=\'files_with_matches\'（默认）：只返回匹配的文件路径\n',
             "output_mode='files_with_matches' (default): only return matching file paths\n"),
            ('output_mode=\'content\'：返回匹配行内容（含行号）\n',
             "output_mode='content': return matching line content (with line numbers)\n"),
            ('output_mode=\'count\'：返回每个文件的匹配数\n',
             "output_mode='count': return match count for each file\n"),
            ('glob 过滤如 \'*.py\'，type 过滤如 \'py\'/\'rust\'/\'js\'\n',
             "glob filter like '*.py', type filter like 'py'/'rust'/'js'\n"),
            ('-i 大小写不敏感；-n 显示行号；-A/-B/-C 上下文行（仅 content mode）',
             '-i case insensitive; -n display line numbers; -A/-B/-C context lines (content mode only)'),
            
            ('按 glob 模式查找文件路径，按修改时间倒序返回。',
             'Find file paths by glob pattern, return sorted by modification time.'),
            ('trigger一个子 Agent 执行隔离子任务。',
             'Trigger a sub-agent to execute isolated subtask.'),
            ('trigger一个子 Agent 并行执行多个隔离子任务。',
             'Trigger sub-agents to execute multiple isolated subtasks in parallel.'),
        ]
        
        for zh, en in translations:
            if zh in content:
                content = content.replace(zh, en)
        
        if content != original:
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(content)
            return True
        return False
        
    except Exception as e:
        print(f'ERROR {filepath}: {e}')
        return False

def main():
    # Find all tool files
    tool_files = []
    for root, dirs, files in os.walk('arh/tools'):
        dirs[:] = [d for d in dirs if d not in ('__pycache__', 'venv')]
        for file in files:
            if file.endswith('.py') and not file.startswith('test_'):
                fp = Path(root) / file
                tool_files.append(str(fp))
    
    print(f'Checking {len(tool_files)} tool files for _DESC...')
    
    translated = 0
    for fp in tool_files:
        if translate_desc_file(fp):
            print(f'  Translated: {fp}')
            translated += 1
    
    print(f'\nDone! Translated {translated} files')

if __name__ == '__main__':
    main()
