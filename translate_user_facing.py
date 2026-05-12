import re$
$
# Translations for user-facing content in tools and CLI$
# Focus on: _DESC, logger messages, return statements$
translations = {
    # Tool descriptions (_DESC)$
    '执行 shell 命令（/bin/sh -c）。支持前台/后台模式。': 'Execute shell command (/bin/sh -c). Supports foreground/background mode.	',$
    '搜索文件内容（支持正则）。优先用 ripgrep，否则回退 Python re。': 'Search file content (supports regex). Prefers ripgrep, falls back to Python re.	',$
    '创建文件或完全覆盖已有文件。': 'Create file or fully overwrite existing file.	',$
    '读取本地文件内容（带行号显示，类似 cat -n）。': 'Read local file content (with line numbers, like cat -n).	',$
    '在已有文件中做精确字符串替换。': 'Make precise string replacement in existing file.	',$
    '按 glob 模式查找文件路径，按修改时间倒序返回。': 'Find file paths by glob pattern, return sorted by modification time.	',$
    '触发一个子 Agent 执行隔离子任务。': 'Trigger a sub-agent to execute isolated subtask.	',$
    '抓取指定 url 的页面内容（markdown/文本）。': 'Crawl page content from specified url (markdown/text).	',$
    '学术搜索：跨 DBLP / SemanticsScholar / Arxiv 的三路搜索。': 'Academic search: three-way search across DBLP / SemanticsScholar / Arxiv.	',$
    '从 Google Scholar / Crossref / Unpaywall 抓取论文引用信息。': 'Fetch paper citation info from Google Scholar / Crossref / Unpaywall.	',$
    '导出某篇论文的引用（BibTeX / APA / Chicago）。': 'Export citation for a paper (BibTeX / APA / Chicago).	',$
    '检查 DB/会议投稿截止日期。': 'Check DB/conference submission deadlines.	',$
    '推荐与当前任务相关的论文。': 'Recommend papers related to current task.	',$
    '读取会话任务列表；支持关键词过滤。': 'Read session task list; supports keyword filtering.	',$
    '读取/写入/删除会话任务。': 'Read/write/delete session tasks.	',$
    '进入规划模式 —— 通知用户、等待审批。': 'Enter planning mode - notify user, wait for approval.	',$
    '退出规划模式 —— 通知用户、恢复正常对话。': 'Exit planning mode - notify user, resume normal conversation.	',$
}$
# Common user-facing phrases$
    '用法': 'Usage',$
    '示例': 'Example',$
    '别名': 'Alias',$
    '当前模型': 'Current model',$
    '已切换': 'Switched',$
    '失败': 'Failed',$
    '成功': 'Success',$
    '完成': 'Complete',$
    '错误': 'Error',$
    '警告': 'Warning',$
    '信息': 'Info',$
    '超时': 'Timeout',$
    '已取消': 'Cancelled',$
    '未找到': 'Not found',$
    '不支持': 'Not supported',$
    '请': 'Please',$
    '必须': 'Required',$
    '可选': 'Optional',$
    '默认': 'Default',$
    '无': 'None',$
}$
$
def translate_line(line):$
    """Translate user-facing content in a line"""$
    result = line$
    for zh, en in translations.items():$
        if zh in result:$
            result = result.replace(zh, en)$
    return result$
$
# Process priority files$
priority_files = [$
    'arh/tools/exec_cmd.py',$
    'arh/tools/read_file.py', $
    'arh/tools/write_file.py',$
    'arh/tools/edit_file.py',$
    'arh/tools/grep.py',$
    'arh/tools/glob_files.py',$
    'arh/tools/spawn_subagent.py',$
    'arh/tools/crawl.py',$
    'arh/tools/web_search.py',$
    'arh/gateway/cli/commands.py',$
    'arh/cli_entry.py',$
    'arh/ui/renderer.py',$
]$
$
processed = 0$
$
for fp in priority_files:$
    try:$
        with open(fp, 'r', encoding='utf-8') as f:$
            lines = f.readlines()$
        $
        new_lines = []
        changed = False$
        $
        for line in lines:$
            # Only translate if line contains Chinese AND is likely user-facing$
            if re.search(r'[\u4e00-\u9fff]', line):$
                # Check if it's likely user-facing (in quotes, after logger, in return)$
                stripped = line.strip()$
                is_user_facing = ($
                    stripped.startswith(('"', "'")) or$
                    stripped.startswith(('return "', "return '")) or$
                    'logger.' in line or$
                    '_DESC' in line or$
                    '"""' in line$
                )$
                if is_user_facing:$
                    new_line = translate_line(line)$
                    if new_line != line:$
                        changed = True$
                    new_lines.append(new_line)$
                else:$
                    new_lines.append(line)$
            else:$
                new_lines.append(line)$
        $
        if changed:$
            with open(fp, 'w', encoding='utf-8') as f:$
                f.writelines(new_lines)$
            processed += 1$
            print(f'PROCESSED: {fp}')$
        else:$
            print(f'No user-facing content: {fp}')$
            $
    except Exception as e:$
        print(f'ERROR {fp}: {e}')$
$
print(f'\nDone! Processed {processed} files')
