#!/usr/bin/env python3
"""Working translation script - extracts and translates _DESC blocks."""
import re
import os
from pathlib import Path

def translate_desc(desc_text):
    """Translate Chinese text in _DESC to English."""
    # Common translations
    translations = [
        ('执行 shell 命令', 'Execute shell command'),
        ('支持前台/后台模式', 'Supports foreground/background mode'),
        ('读取本地文件内容', 'Read local file content'),
        ('带行号显示', 'With line numbers'),
        ('类似 cat -n', 'Like cat -n'),
        ('创建文件或完全覆盖已有文件', 'Create file or fully overwrite existing file'),
        ('在已有文件中做精确字符串替换', 'Make precise string replacement in existing file'),
        ('搜索文件内容', 'Search file content'),
        ('支持正则', 'Supports regex'),
        ('优先用 ripgrep', 'Prefers ripgrep'),
        ('否则回退 Python re', 'Falls back to Python re'),
        ('按 glob 模式查找文件路径', 'Find file paths by glob pattern'),
        ('按修改时间倒序返回', 'Return sorted by modification time'),
        ('触发一个子 Agent 执行隔离子任务', 'Trigger a sub-agent to execute isolated subtask'),
        ('搜索互联网获取信息', 'Search the internet for information'),
        ('触发数据爬取任务', 'Trigger data crawling task'),
        ('可指定平台', 'Can specify platform'),
        ('将论文导出为引用格式', 'Export paper as citation format'),
        ('查找论文的开源代码实现', 'Find paper'),
        ('获取 OA', 'Get OA'),
        ('检查会议/期刊投稿截止日期', 'Check conference/journal submission deadlines'),
        ('管理后台进程', 'Manage background processes'),
        ('恢复之前暂停的任务', 'Resume previously paused task'),
        ('深度分析论文内容', 'Deep analysis of paper content'),
        ('学术搜索', 'Academic search'),
        ('查找与某篇论文相似的文献', 'Find papers similar to a given paper'),
        ('查找论文的参考文献列表', 'Find reference list of a paper'),
        ('生成文献综述草稿', 'Generate literature review draft'),
        ('提供科研选题建议', 'Provide research topic suggestions'),
    ]
    
    result = desc_text
    for zh, en in translations:
        if zh in result:
            result = result.replace(zh, en)
    
    return result

def extract_and_translate(filepath):
    """Extract _DESC block from file and translate it."""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()
        
        if '_DESC' not in content and '_STATIC_DESC' not in content:
            return False
        
        original = content
        
        # Find _DESC = ( block
        # Simple approach: find the block and translate Chinese within it
        lines = content.split('\n')
        new_lines = []
        in_desc = False
        desc_buffer = []
        
        for line in lines:
            if '_DESC = (' in line or '_STATIC_DESC = "' in line:
                in_desc = True
                new_lines.append(line)
            elif in_desc:
                if line.strip() == ')' or '"""' in line:
                    in_desc = False
                    new_lines.append(line)
                else:
                    # Translate this line
                    translated_line = translate_desc(line)
                    new_lines.append(translated_line)
            else:
                new_lines.append(line)
        
        new_content = '\n'.join(new_lines)
        
        if new_content != original:
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(new_content)
            return True
        
        return False
        
    except Exception as e:
        print(f'ERROR {filepath}: {e}')
        return False

def main():
    tool_files = []
    for root, dirs, files in os.walk('arh/tools'):
        dirs[:] = [d for d in dirs if d not in ('__pycache__', 'venv')]
        for file in files:
            if file.endswith('.py') and not file.startswith('test_'):
                fp = Path(root) / file
                tool_files.append(str(fp))
    
    print(f'Checking {len(tool_files)} tool files...\n')
    
    translated = 0
    for fp in tool_files:
        if extract_and_translate(fp):
            print(f'  Translated: {fp}')
            translated += 1
    
    print(f'\nDone! Translated {translated} files')

if __name__ == '__main__':
    main()
