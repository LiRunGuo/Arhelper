#!/usr/bin/env python3
"""Batch translate _DESC in all tool files."""
import re
import os
from pathlib import Path

# Comprehensive translations for _DESC content
TRANSLATIONS = {
    # Common phrases
    'read本地file内容（带row号display，class似 cat -n）': 'Read local file content (with line numbers, like cat -n)',
    '默认read前 2000 row': 'Default read first 2000 lines',
    '大file请用 offset（起始row号，from 1 start）+ limit 分块read': 'For large files, use offset (start line, from 1) + limit to read in chunks',
    '超ed 2000 字符\'srow会被截断': 'Lines exceeding 2000 characters will be truncated',
    'support任何文本file；二进制file会以替代字符display': 'Supports any text file; binary files will display with replacement characters',
    
    'createfileor完全覆盖ed有file': 'Create file or fully overwrite existing file',
    'filenot存在 → create（含父directory）': 'File not exists → create (including parent directory)',
    'file已存在 → 完全覆盖': 'File already exists → fully overwrite',
    'if只想修改filelocal内容，请用 edit_file tool（精确替换）': 'If you only want to modify file content, please use edit_file tool (precise replacement)',
    '受 fs_policy 限制：默认禁止访问 .env / *.key / secrets/* 等敏感file': 'Restricted by fs_policy: default prohibits access to .env / *.key / secrets/* and other sensitive files',
    
    'ined有file中做精确string替换': 'Make precise string replacement in existing file',
    'old_string requiredwithfile中某段完全匹配（含None白、缩进）': 'old_string must match exactly a segment in the file (including whitespace, indentation)',
    '默认 old_string infile中requiredunique；notunique时设 replace_all=true global替换': 'By default old_string must be unique in file; set replace_all=true for global replacement',
    'old_string == new_string 会报错（无意义替换）': 'old_string == new_string will raise error (meaningless replacement)',
    '适合改 1-3 row；批量重写请用 write_file': 'Suitable for 1-3 lines; for batch rewrite use write_file',
    
    '搜索file内容（support正则）。优先用 ripgrep，否则回退 Python re': 'Search file content (supports regex). Prefers ripgrep, falls back to Python re',
    '按 glob 模式查找file路径，按修改时间倒序return': 'Find file paths by glob pattern, return sorted by modification time',
    
    '触发一个子 Agent 执行隔离子任务': 'Trigger a sub-agent to execute isolated subtask',
    '触发一个子 Agent 并行执行多个隔离子任务': 'Trigger sub-agents to execute multiple isolated subtasks in parallel',
    
    '抓取指定 url 的页面内容（markdown/文本）': 'Crawl page content from specified url (markdown/text)',
    '学术搜索：跨 DBLP / SemanticsScholar / Arxiv 的三路搜索': 'Academic search: three-way search across DBLP / SemanticsScholar / Arxiv',
    '从 Google Scholar / Crossref / Unpaywall 抓取论文引用信息': 'Fetch paper citation info from Google Scholar / Crossref / Unpaywall',
    '导出某篇论文的引用（BibTeX / APA / Chicago）': 'Export citation for a paper (BibTeX / APA / Chicago)',
    '检查 DB/会议投稿截止日期': 'Check DB/conference submission deadlines',
    '推荐与当前任务相关的论文': 'Recommend papers related to current task',
}

def translate_file(filepath):
    """Translate _DESC in a single file."""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            lines = f.readlines()
        
        new_lines = []
        changed = False
        in_desc = False
        desc_lines = []
        
        for line in lines:
            if '_DESC = (' in line:
                in_desc = True
                new_lines.append(line)
            elif in_desc:
                if line.strip() == ')':
                    # End of _DESC, process it
                    desc_text = ''.join(desc_lines)
                    translated_text = desc_text
                    for zh, en in TRANSLATIONS.items():
                        if zh in translated_text:
                            translated_text = translated_text.replace(zh, en)
                    
                    # Reconstruct the _DESC block
                    if translated_text != desc_text:
                        changed = True
                        # Keep the same format
                        new_lines.append(translated_text)
                    else:
                        new_lines.extend(desc_lines)
                    
                    new_lines.append(line)
                    in_desc = False
                    desc_lines = []
                else:
                    desc_lines.append(line)
            else:
                new_lines.append(line)
        
        if changed:
            with open(filepath, 'w', encoding='utf-8') as f:
                f.writelines(new_lines)
            return True
        return False
        
    except Exception as e:
        print(f'ERROR {filepath}: {e}')
        return False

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
    
    files_processed = 0
    for fp in tool_files:
        if translate_file(fp):
            print(f'  Translated: {fp}')
            files_processed += 1
    
    print(f'\nDone! Processed {files_processed} files')

if __name__ == '__main__':
    main()
