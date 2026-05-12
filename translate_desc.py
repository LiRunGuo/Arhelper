#!/usr/bin/env python3
"""Translate _DESC and tool descriptions in Arh project."""
import re
import os
from pathlib import Path

# Translations for _DESC tool descriptions
TRANSLATIONS = {
    # Tool descriptions
    '执行 shell 命令（/bin/sh -c）。支持前台/后台模式。\n- 默认前台：在 yield_ms 毫秒内完成即返回完整 stdout+stderr with exit_code\n- timeout未完成：自动后台化，返回 session_id 供 process tool 后续查询/控制\n- background=true：立即后台化\n\n适用场景：跑测试 / 构建 / 训练脚本 / 文件处理 / git 操作等任何命令式任务。': 
    'Execute shell command (/bin/sh -c). Supports foreground/background mode.\n- Default foreground: returns full stdout+stderr with exit_code if completed within yield_ms ms\n- timeout not completed: auto background, returns session_id for process tool to query/control\n- background=true: immediate background\n\nUse cases: run tests / build / training scripts / file processing / git operations, etc.',
    
    '读取本地文件内容（带行号显示，类似 cat -n）。': 
    'Read local file content (with line numbers, like cat -n).',
    
    '创建文件或完全覆盖已有文件。': 
    'Create file or fully overwrite existing file.',
    
    '在已有文件中做精确字符串替换。': 
    'Make precise string replacement in existing file.',
    
    '搜索文件内容（支持正则）。优先用 ripgrep，否则回退 Python re。': 
    'Search file content (supports regex). Prefers ripgrep, falls back to Python re.',
    
    '按 glob 模式查找文件路径，按修改时间倒序返回。': 
    'Find file paths by glob pattern, return sorted by modification time.',
    
    '触发一个子 Agent 执行隔离子任务。': 
    'Trigger a sub-agent to execute isolated subtask.',
    
    '抓取指定 url 的页面内容（markdown/文本）。': 
    'Crawl page content from specified url (markdown/text).',
    
    '学术搜索：跨 DBLP / SemanticsScholar / Arxiv 的三路搜索。': 
    'Academic search: three-way search across DBLP / SemanticsScholar / Arxiv.',
    
    '从 Google Scholar / Crossref / Unpaywall 抓取论文引用信息。': 
    'Fetch paper citation info from Google Scholar / Crossref / Unpaywall.',
    
    '导出某篇论文的引用（BibTeX / APA / Chicago）。': 
    'Export citation for a paper (BibTeX / APA / Chicago).',
    
    '检查 DB/会议投稿截止日期。': 
    'Check DB/conference submission deadlines.',
    
    '推荐与当前任务相关的论文。': 
    'Recommend papers related to current task.',
    
    '读取会话任务列表；支持关键词过滤。': 
    'Read session task list; supports keyword filtering.',
    
    '读取/写入/删除会话任务。': 
    'Read/write/delete session tasks.',
    
    '进入规划模式 —— 通知用户、等待审批。': 
    'Enter planning mode - notify user, wait for approval.',
    
    '退出规划模式 —— 通知用户、恢复正常对话。': 
    'Exit planning mode - notify user, resume normal conversation.',
}

def translate_file(filepath):
    """Translate _DESC in a single file."""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()
        
        original = content
        replaced = 0
        
        # Translate _DESC variable
        for zh, en in TRANSLATIONS.items():
            if zh in content:
                content = content.replace(zh, en)
                replaced += 1
        
        # Also translate common phrases in input_schema descriptions
        common_phrases = {
            '要执行的 shell 命令': 'Shell command to execute',
            '工作目录（可选，默认当前目录）': 'Working directory (optional, default current)',
            '环境变量 dict（可选，与当前环境合并）': 'Environment variables dict (optional, merged with current)',
            '前台执行等待时间（毫秒），默认 10000 (10 秒)。超时后自动后台化。': 'Foreground execution wait time (ms), default 10000 (10s). Auto background on timeout.',
            '是否立即以后台模式启动。默认 false。': 'Whether to start in background mode immediately. Default false.',
            '总超时时间（秒，0=无限）。后台模式下仍会在超时后尝试终止进程。': 'Total timeout (seconds, 0=unlimited). Background mode still tries to terminate process after timeout.',
        }
        
        for zh, en in common_phrases.items():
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
    # Find all Python files with _DESC
    files_with_desc = []
    for root, dirs, files in os.walk('arh'):
        dirs[:] = [d for d in dirs if d not in ('__pycache__', 'venv', 'tests')]
        for file in files:
            if file.endswith('.py') and not file.startswith('test_'):
                fp = Path(root) / file
                try:
                    with open(fp, 'r', encoding='utf-8') as f:
                        if '_DESC' in f.read():
                            files_with_desc.append(str(fp))
                except:
                    pass
    
    print(f'Found {len(files_with_desc)} files with _DESC')
    
    total_replaced = 0
    files_processed = 0
    
    for fp in files_with_desc:
        replaced = translate_file(fp)
        if replaced > 0:
            print(f'  Translated {replaced} items in {fp}')
            total_replaced += replaced
            files_processed += 1
    
    print(f'\nDone! Processed {files_processed} files, {total_replaced} total translations')

if __name__ == '__main__':
    main()
