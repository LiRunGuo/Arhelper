#!/usr/bin/env python3
"""
Translate remaining Chinese strings in cli_entry.py.
"""

translations = {
    '当前ed使用 ~/.arh 模式，无需迁移': 'Currently using ~/.arh mode, migration not needed',
    '迁移': 'Migrating',
    '中止': 'Abort',
    '跳过（目标已存在）': 'Skipped (target already exists)',
    '迁移:': 'Migrated:',
    '下次启动会从': 'Next startup will read from',
    '如需回滚，把': 'To rollback, rename',
    '改名或设': 'or set',
    '覆盖': 'to override',
    '没有发现需要迁移的内容': 'No content found needing migration',
    '共': 'Total',
    '个 skill': 'skills',
    '列出失败': 'Listing failed',
    '未知 skills 子命令': 'Unknown skills subcommand',
    '模式)': 'mode)',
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
