#!/usr/bin/env python3
"""
Translate remaining Chinese strings in cli_entry.py.
"""

translations = {
    'ed设置': 'Set',
    '[目录]': '[Directories]',
    '通过 ·': 'passed ·',
    '备份Complete': 'Backup complete',
    '解压到': 'extract to',
    '跳过（目标已存在）': 'Skipped (target already exists)',
    '读取数据': 'read data',
    '没有发现需要迁移的内容': 'No content found needing migration',
    '列出Failed': 'Listing failed',
}

def main():
    filepath = '/home/ubuntu/projects/Arhelper/arh/cli_entry.py'
    
    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()
    
    count = 0
    for chinese, english in translations.items():
        if chinese in content:
            content = content.replace(chinese, english)
            count += 1
    
    with open(filepath, 'w', encoding='utf-8') as f:
        f.write(content)
    
    print(f'Translated {count} strings in cli_entry.py')

if __name__ == '__main__':
    main()
