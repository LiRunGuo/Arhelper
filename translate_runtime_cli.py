#!/usr/bin/env python3
"""
Translate user-facing Chinese content in runtime and CLI files.
Targets: error messages, CLI output, return statements with Chinese.
"""

from pathlib import Path

# Translation dictionary: {file_path: {chinese: english}}
TRANSLATIONS = {
    'arh/runtime/agent_runtime.py': {
        '"无效request"': '"Invalid request"',
        '"不支持的请求类型"': '"Unsupported request type"',
    },

    'arh/runtime/approval.py': {
        '拒绝执行：命令匹配危险模式': 'Execution denied: command matches dangerous pattern',
        '如确需执行，请人工干预': 'Manual intervention required if execution is necessary',
        '当前处于 Plan mode': 'Currently in Plan mode',
        '请先调 exit_plan_mode(summary=...) 提交执行计划并等待用户批准': 'Please call exit_plan_mode(summary=...) to submit execution plan and wait for user approval',
        '命令不在白名单，且 ask_mode=off': 'Command not in allowlist and ask_mode=off',
        '需要审批但未注册回调': 'Approval required but no callback registered',
        '可在集成层call approval_gate.set_approval_callback() 注册': 'Register via approval_gate.set_approval_callback() in integration layer',
        '审批回调异常': 'Approval callback exception',
        '用户拒绝执行': 'User denied execution',
        '审批回调失败': 'Approval callback failed',
        '新增持久规则': 'Added persistent rule',
        '已允许并加入规则': 'Allowed and added to rules',
        '写入规则失败': 'Failed to write rule',
    },

    'arh/gateway/cli/commands.py': {
        '已刷新模型目录': 'Refreshed model directory',
        '个模型': 'models',
        '用法：`/model search <keyword>` 例：`/model search kimi`': 'Usage: `/model search <keyword>` e.g.: `/model search kimi`',
        '切换失败': 'Switch failed',
        '别名解析': 'Alias resolved',
        'Provider 已切换': 'Provider switched',
        '未知 verbose level': 'Unknown verbose level',
        '重启后失效，Persist用 config set': 'Lost after restart, use config set to persist',
        'tool进度详细度': 'Tool progress verbosity',
        '/mode command未注册': '/mode command not registered',
        '可用tool': 'Available tools',
        '个': 'total',
        '用法：`/tools list`（enable/disable待实现）': 'Usage: `/tools list` (enable/disable not yet implemented)',
        '调度器不可用': 'Scheduler not available',
        '当前没有定时task': 'No scheduled tasks currently',
        '插件系统不可用': 'Plugin system not available',
        '无插件': 'No plugins',
        '不存在': 'does not exist',
        '已重新加载': 'Reloaded',
        '注意：不会重启已有 LLM provider': 'Note: will not restart existing LLM providers',
    },

    'arh/cli_entry.py': {
        '从模板创建': 'Created from template',
        '找不到编辑器': 'Editor not found',
        '请设置 $EDITOR 环境变量': 'Please set $EDITOR environment variable',
        '配置文件不存在': 'Config file does not exist',
        '运行 `arh config edit` 创建': 'Run `arh config edit` to create',
        '用法: arh config set <key>=<value>': 'Usage: arh config set <key>=<value>',
        '例: arh config set llm.model=gpt-4': 'e.g.: arh config set llm.model=gpt-4',
        '已设置': 'Set',
        '未知子命令': 'Unknown subcommand',
        '收到中断信号，正在停止...': 'Received interrupt signal, stopping...',
        'ARH 启动失败': 'ARH startup failed',
    },
}


def translate_file(filepath: Path, translations: dict) -> int:
    """Translate user-facing strings in a file."""
    if not filepath.exists():
        print(f'  File not found: {filepath}')
        return 0

    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()

        replacements = 0
        for chinese, english in translations.items():
            if chinese in content:
                content = content.replace(chinese, english)
                replacements += 1

        if replacements > 0:
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(content)
            print(f'  ✓ Translated {filepath.name} ({replacements} strings)')
        else:
            print(f'  {filepath.name}: No matching strings found')

        return replacements

    except Exception as e:
        print(f'  ✗ Error translating {filepath.name}: {e}')
        return 0


def main():
    project_root = Path('/home/ubuntu/projects/Arhelper')

    print('Translating user-facing Chinese content in runtime/CLI files...')
    print(f'Files to translate: {len(TRANSLATIONS)}\n')

    total_replacements = 0
    for filepath_str, translations in TRANSLATIONS.items():
        filepath = project_root / filepath_str
        total_replacements += translate_file(filepath, translations)

    print(f'\nCompleted: {total_replacements} strings translated')


if __name__ == '__main__':
    main()
