#!/usr/bin/env python3
"""
Translate input_schema descriptions in tool files from Chinese to English.
"""

from pathlib import Path

# Exact translations for input_schema descriptions
TRANSLATIONS = {
    'analyze.py': {
        '论文title（optional，有助于更准确的分析）':
            'Paper title (optional, helps with more accurate analysis)',
    },

    'check_deadlines.py': {
        '查询未来几个月内的截止date，默认6个月':
            'Query deadlines within next few months, default 6 months',
    },

    'crawl.py': {
        '爬取平台：arxiv, github, huggingface, openreview, semanticscholar, openalex, pwc, dblp, ccf':
            'Crawl platforms: arxiv, github, huggingface, openreview, semanticscholar, openalex, pwc, dblp, ccf',
        '爬取关键词（optional）':
            'Crawl keywords (optional)',
    },

    'edit_file.py': {
        '要替换的原文（required精确匹配，含空白）':
            'Original text to replace (exact match required, including whitespace)',
        '替换后的新文本':
            'New text after replacement',
        '是否替换所有出现（默认 false，只替换唯一一处）':
            'Whether to replace all occurrences (default false, replace only first unique match)',
    },

    'enter_plan_mode.py': {
        '进入 Plan mode的简短理由（告诉用户你为什么要先讨论方案）':
            'Brief reason for entering Plan mode (tell user why you want to discuss the plan first)',
    },

    'exec_cmd.py': {
        '要执行的 shell command':
            'Shell command to execute',
        '工作directory（optional，默认当前directory）':
            'Working directory (optional, default current directory)',
        '环境变量dict（optional，与当前环境merge）':
            'Environment variable dict (optional, merged with current environment)',
        '前台执行等待时间（毫秒），默认 10000 (10 秒)。timeout后自动背景化。':
            'Foreground execution wait time (ms), default 10000 (10 seconds). Auto-background after timeout.',
        '是否立即以后台modestart。默认 false。':
            'Whether to start in background mode immediately. Default false.',
        '总超时时间（秒，0=无限）。后台mode下仍会在timeout后尝试终止process。':
            'Total timeout (seconds, 0=unlimited). In background mode, will attempt to terminate process after timeout.',
    },

    'exit_plan_mode.py': {
        'execute计划摘要（用户看到并审批，请用清晰中文，列出关键步骤）':
            'Execution plan summary (user will review and approve, please list key steps clearly)',
    },

    'export_citation.py': {
        '论文标识符，DOI（如 10.xxxx/yyyy）or Arxiv ID':
            'Paper identifier, DOI (e.g. 10.xxxx/yyyy) or Arxiv ID',
        '导出format: bibtex(默认), ris, apa, mla':
            'Export format: bibtex (default), ris, apa, mla',
    },

    'find_citations.py': {
        '论文标识符，support Arxiv ID (如 2604.20795)、DOI、S2 URL、Arxiv URL':
            'Paper identifier, supports Arxiv ID (e.g. 2604.20795), DOI, S2 URL, Arxiv URL',
        'return结果count，默认10，最大50':
            'Number of results to return, default 10, max 50',
    },

    'find_code.py': {
        '论文标识符，support Arxiv ID (如 2106.14840v1)、DOI or论文title':
            'Paper identifier, supports Arxiv ID (e.g. 2106.14840v1), DOI or paper title',
        '查询class型: code(仅代码), benchmark(仅基准测试), both(两者，默认)':
            'Query type: code (code only), benchmark (benchmarks only), both (both, default)',
        'return结果count，默认5':
            'Number of results to return, default 5',
    },

    'find_references.py': {
        '论文标识符，support Arxiv ID (如 2604.20795)、DOI、S2 URL、Arxiv URL':
            'Paper identifier, supports Arxiv ID (e.g. 2604.20795), DOI, S2 URL, Arxiv URL',
        'return结果count，默认10，最大50':
            'Number of results to return, default 10, max 50',
    },

    'find_similar.py': {
        '论文标识符，support Arxiv ID (如 2604.20795)、DOI、S2 URL、Arxiv URL':
            'Paper identifier, supports Arxiv ID (e.g. 2604.20795), DOI, S2 URL, Arxiv URL',
        'return结果count，默认5，最大20':
            'Number of results to return, default 5, max 20',
    },

    'get_oa_pdf.py': {
        '论文标识符，DOI（如 10.xxxx/yyyy）or Arxiv URL/ID':
            'Paper identifier, DOI (e.g. 10.xxxx/yyyy) or Arxiv URL/ID',
    },

    'glob_files.py': {
        'glob mode（如 \'**/*.py\'）':
            'Glob pattern (e.g. \'**/*.py\')',
        'search起始directory（optional，默认 workspace 根）':
            'Search starting directory (optional, default workspace root)',
        'return结果count上限（默认 200）':
            'Maximum number of results to return (default 200)',
    },

    'grep.py': {
        '正则table达式 pattern':
            'Regular expression pattern',
        'searchdirectoryorfile（optional，默认 workspace 根）':
            'Search directory or file (optional, default workspace root)',
        'glob filter（如 \'*.py\'）':
            'Glob filter (e.g. \'*.py\')',
        'fileclass型filter（如 py/rust/js/go）':
            'File type filter (e.g. py/rust/js/go)',
        'outputmode（默认 files_with_matches）':
            'Output mode (default files_with_matches)',
        'size写not敏感':
            'Case insensitive',
        'content mode下displayrow号（默认 true）':
            'Display line numbers in content mode (default true)',
        'content mode下display匹配后 N row':
            'Display N lines after match in content mode',
        'content mode下display匹配前 N row':
            'Display N lines before match in content mode',
        'content mode下display匹配前后 N row':
            'Display N lines before and after match in content mode',
        '限制output条数（默认 200）':
            'Limit number of output items (default 200)',
    },

    'literature_review.py': {
        '研究主题（如 \'large language model\', \'对比学习\'）':
            'Research topic (e.g. \'large language model\', \'contrastive learning\')',
        'search最近几年\'s论文，默认3年':
            'Search papers from recent years, default 3 years',
        '最大论文数，默认15，最大30':
            'Maximum number of papers, default 15, max 30',
    },

    'process.py': {
        '操作class型':
            'Operation type',
        'session id（list 之外\'s所有 action 必需）':
            'Session id (required for all actions except list)',
        '要write stdin \'s数据（action=write 必需）':
            'Data to write to stdin (required for action=write)',
        '写完后close stdin（action=write optional，默认 false）':
            'Close stdin after writing (action=write optional, default false)',
        '终止信号（action=kill optional，默认 TERM；optional KILL）':
            'Termination signal (action=kill optional, default TERM; optional KILL)',
        'poll/log 单次return\'s最大字符数（默认 8000）':
            'Maximum characters returned by poll/log (default 8000)',
        'poll/log in无新output时最多wait\'s毫秒数（默认 0=not等）':
            'Maximum milliseconds to wait when no new output (default 0=do not wait)',
    },

    'read_file.py': {
        'filepath（相对when前 workspace or绝对path）':
            'File path (relative to current workspace or absolute path)',
        '起始row号（from 1 start，默认 1）':
            'Starting line number (starts from 1, default 1)',
        '最多readrow数（默认 2000）':
            'Maximum number of lines to read (default 2000)',
    },

    'recommend.py': {
        '操作class型：suggest（选题建议）、trend（趋势分析）、gap（None白点识别）、report（调研报告）':
            'Operation type: suggest (topic suggestion), trend (trend analysis), gap (gap identification), report (survey report)',
        '研究方向or选题':
            'Research direction or topic',
        '细分领域（optional）':
            'Subfield (optional)',
    },

    'resume_task.py': {
        '操作class型':
            'Operation type',
        'task ID（resume/delete 必需）':
            'Task ID (required for resume/delete)',
        'list returncount（默认 20）':
            'Number of items returned by list (default 20)',
    },

    'run_skill.py': {
        '要run\'s skill name':
            'Skill name to run',
        'skill \'sparameterdict，keyvalue对形式。parameter要求见各 skill \'s说明。':
            'Skill parameters in key-value pair format. Parameter requirements see each skill\'s description.',
    },

    'search.py': {
        'search关key词，可以is英文术语or中文description':
            'Search keywords, can be English terms or Chinese description',
        '细分领域筛选（optional），如 NLP、CV、强化学习':
            'Subfield filter (optional), e.g. NLP, CV, reinforcement learning',
        'return结果count，默认5':
            'Number of results to return, default 5',
        'search后端: arxiv(默认), semanticscholar, openalex, all(多源merge)':
            'Search backend: arxiv (default), semanticscholar, openalex, all (multi-source merge)',
    },

    'spawn_subagent.py': {
        '子 Agent 要complete\'staskdescription。尽量清晰具体，因为子 Agent 没有父 Agent \'s对话历史。':
            'Task description for the sub-agent to complete. Be as clear and specific as possible, as the sub-agent does not have the parent agent\'s conversation history.',
        '子 Agent 允许使用\'stoolnamecolumntable（optional）。notset则继承父 Agent \'stool访问权限。':
            'List of tool names the sub-agent is allowed to use (optional). If not set, inherits parent agent\'s tool permissions.',
        '子 Agent 最大toolcall轮数，默认 6':
            'Maximum number of tool call rounds for sub-agent, default 6',
    },

    'task_manage.py': {
        '操作class型':
            'Operation type',
        'task ID（update/get/delete 必需）':
            'Task ID (required for update/get/delete)',
        'tasktitle（祈使语气，如 \'Run tests\'）':
            'Task title (imperative mood, e.g. \'Run tests\')',
        '详细description（含验收标准）':
            'Detailed description (including acceptance criteria)',
        '进row时形式（如 \'Running tests\'）':
            'Form displayed when in progress (e.g. \'Running tests\')',
        'taskstatus（update 时使用）':
            'Task status (used when updating)',
        'list returncount（默认 50）':
            'Number of items returned by list (default 50)',
        'list isnot包含已delete（默认 false）':
            'Whether to include deleted items in list (default false)',
    },

    'web_fetch.py': {
        '要get内容\'s网页 URL':
            'Web page URL to fetch content from',
        'return内容\'s最大字符数，默认3000':
            'Maximum number of characters to return, default 3000',
    },

    'web_search.py': {
        'search查询词':
            'Search query',
        'return结果count，默认5':
            'Number of results to return, default 5',
    },

    'write_file.py': {
        'filepath（相对 workspace or绝对path）':
            'File path (relative to workspace or absolute path)',
        '要write\'s完整内容':
            'Complete content to write',
    },
}


def translate_file(filepath, translations):
    """Translate descriptions in a single file."""
    filename = filepath.name
    if filename not in translations:
        return 0

    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()

        replacements = 0
        for chinese, english in translations[filename].items():
            if chinese in content:
                content = content.replace(chinese, english)
                replacements += 1

        if replacements > 0:
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(content)
            print(f'  ✓ Translated {filename} ({replacements} descriptions)')
        else:
            print(f'  {filename}: No matching descriptions found')

        return replacements

    except Exception as e:
        print(f'  ✗ Error translating {filename}: {e}')
        return 0


def main():
    tools_dir = Path('/home/ubuntu/projects/Arhelper/arh/tools')

    print('Translating input_schema descriptions in tool files...')
    print(f'Files to translate: {len(TRANSLATIONS)}\n')

    total_replacements = 0
    for filename in sorted(TRANSLATIONS.keys()):
        filepath = tools_dir / filename
        if filepath.exists():
            total_replacements += translate_file(filepath, TRANSLATIONS)
        else:
            print(f'  File not found: {filename}')

    print(f'\nCompleted: {total_replacements} descriptions translated')


if __name__ == '__main__':
    main()
