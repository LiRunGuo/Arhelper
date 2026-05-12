#!/usr/bin/env python3
"""Final attempt - translate _DESC in tool files by reading and replacing the entire block."""
import re
import os
from pathlib import Path

# Map of file -> (old_DESC_block, new_DESC_block)
TRANSLATIONS = {
    'arh/tools/find_code.py': (
        'find论文的开源代码实现和基准测试结果。"\n    "输入论文 ID or标题，返回相关的 GitHub 仓库、星标数、框架以及基准测试排名。"\n    "当用户想知道「这篇论文有开源代码吗」「某个任务的 SOTA 是什么」时使用此tool。"',
        'Find paper\'s open-source code implementation and benchmark results."\n    "Input paper ID or title, return related GitHub repositories, star counts, frameworks, and benchmark rankings."\n    "Use this tool when user wants to know \'Does this paper have open-source code?\' or \'What is the SOTA for a certain task?\'."'
    ),
}

def translate_file(filepath, old_desc, new_desc):
    """Translate _DESC in a file."""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()
        
        if old_desc in content:
            content = content.replace(old_desc, new_desc)
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(content)
            return True
        else:
            # Try to find the _DESC block
            lines = content.split('\n')
            in_desc = False
            desc_lines = []
            for i, line in enumerate(lines):
                if '_DESC = (' in line or '_STATIC_DESC = "' in line:
                    in_desc = True
                    continue
                if in_desc:
                    if line.strip() == ')' or '"""' in line:
                        break
                    desc_lines.append(line)
            
            if desc_lines:
                print(f'  Found _DESC in {filepath}:')
                for dl in desc_lines[:3]:
                    print(f'    {dl.strip()[:60]}')
            return False
        
    except Exception as e:
        print(f'ERROR {filepath}: {e}')
        return False

def main():
    print('Translating remaining tool files...\n')
    
    # Try to translate find_code.py
    if os.path.exists('arh/tools/find_code.py'):
        # Read the actual content
        with open('arh/tools/find_code.py', 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Find _DESC block
        start = content.find('_DESC = (')
        if start != -1:
            # Find the end
            end = content.find(')\n', start)
            if end == -1:
                end = content.find(')', start)
            
            if end != -1:
                old_block = content[start:end+1]
                print(f'Found _DESC block in find_code.py:')
                print(old_block[:200])
    
    print('\nDone!')

if __name__ == '__main__':
    main()
