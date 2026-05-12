#!/usr/bin/env python3
"""Batch translate _DESC in all tool files."""
import re
import os
from pathlib import Path

def translate_desc_text(text):
    """Translate Chinese text in _DESC to English."""
    translations = [
        ('执行 shell 命令', 'Execute shell command'),
        ('支持前台/后台模式', 'Supports foreground/background mode'),
        ('默认前台', 'Default foreground'),
        ('超时未完成', 'Timeout not completed'),
        ('自动后台化', 'Auto background'),
        ('返回 session_id', 'Return session_id'),
        ('适用场景', 'Use cases'),
        ('读取本地文件内容', 'Read local file content'),
        ('带行号显示', 'With line numbers'),
        ('类似 cat -n', 'Like cat -n'),
        ('默认读取前', 'Default read first'),
        ('大文件请用 offset', 'For large files, use offset'),
        ('分块读取', 'Read in chunks'),
        ('超过', 'Exceed'),
        ('字符的行会被截断', 'character lines will be truncated'),
        ('支持任何文本文件', 'Supports any text file'),
        ('二进制文件会以替代字符显示', 'Binary files will display with replacement characters'),
        ('创建文件或完全覆盖已有文件', 'Create file or fully overwrite existing file'),
        ('文件不存在', 'File not exists'),
        ('含父目录', 'Including parent directory'),
        ('文件已存在', 'File already exists'),
        ('完全覆盖', 'Fully overwrite'),
        ('只想修改文件局部内容', 'If you only want to modify file content locally'),
        ('请用 edit_file tool', 'Please use edit_file tool'),
        ('精确替换', 'Precise replacement'),
        ('受 fs_policy 限制', 'Restricted by fs_policy'),
        ('默认禁止访问', 'Default prohibits access'),
        ('等敏感文件', 'And other sensitive files'),
        ('在已有文件中做精确字符串替换', 'Make precise string replacement in existing file'),
        ('必须与文件中某段完全匹配', 'Must match exactly a segment in the file'),
        ('含空白、缩进', 'Including whitespace, indentation'),
        ('在文件中必须唯一', 'Must be unique in file'),
        ('不唯一时设 replace_all=true 全局替换', 'Set replace_all=true for global replacement when not unique'),
        ('会报错', 'Will raise error'),
        ('无意义替换', 'Meaningless replacement'),
        ('适合改', 'Suitable for modifying'),
        ('批量重写请用 write_file', 'For batch rewrite use write_file'),
        ('搜索文件内容', 'Search file content'),
        ('支持正则', 'Supports regex'),
        ('优先用 ripgrep', 'Prefers ripgrep'),
        ('否则回退 Python re', 'Falls back to Python re'),
        ('只返回匹配的文件路径', 'Only return matching file paths'),
        ('返回匹配行内容', 'Return matching line content'),
        ('含行号', 'With line numbers'),
        ('返回每个文件的匹配数', 'Return match count for each file'),
        ('glob 过滤如', 'Glob filter like'),
        ('type 过滤如', 'Type filter like'),
        ('大小写不敏感', 'Case insensitive'),
        ('显示行号', 'Display line numbers'),
        ('上下文行', 'Context lines'),
        ('仅 content mode', 'Content mode only'),
        ('按 glob 模式查找文件路径', 'Find file paths by glob pattern'),
        ('按修改时间倒序返回', 'Return sorted by modification time'),
        ('Example pattern', 'Example patterns'),
        ('匹配所有', 'Matches all'),
        ('匹配', 'Matches'),
        ('下所有', 'All under'),
        ('开头', 'Prefixed'),
        ('默认在 workspace 根目录搜索', 'Default search in workspace root directory'),
        ('用 path parameter 指定子目录', 'Use path parameter to specify subdirectory'),
        ('触发一个子 Agent 执行隔离子任务', 'Trigger a sub-agent to execute isolated subtask'),
        ('适用于需要多步 tool call 的深度任务', 'Suitable for deep tasks requiring multiple tool calls'),
        ('避免在父 Agent 的 context 中堆积中间过程', 'Avoid accumulating intermediate processes in parent Agent'),
        ('子 Agent 有强约束', 'Sub-agent has strong constraints'),
        ('只返回结构化结果', 'Only return structured results'),
        ('不对话、不追问、静默 call tool', 'No conversation, no follow-up questions, silent tool calls'),
        ('可选限定子 Agent 可用 tool', 'Optionally restrict sub-agent'),
        ('触发数据爬取任务', 'Trigger data crawling task'),
        ('可指定平台', 'Can specify platform'),
        ('进行数据采集', 'For data collection'),
        ('当用户需要获取最新数据或更新数据库时使用', 'Use when user needs to get latest data or update database'),
        ('搜索互联网获取信息', 'Search the internet for information'),
        ('当用户询问实时信息', 'When user asks for real-time info'),
        ('新闻或需要从网上获取资料时使用', 'News or needs to get materials from the internet'),
        ('将论文导出为引用格式', 'Export paper as citation format'),
        ('输入论文的 DOI 或 Arxiv ID', 'Input paper'),
        ('返回标准引用格式文本', 'Return standard citation format text'),
        ('当用户需要', 'When user needs'),
        ('导出引用', 'Export citation'),
        ('生成参考文献', 'Generate reference'),
        ('复制 BibTeX', 'Copy BibTeX'),
        ('查找论文的开源代码实现和基准测试结果', 'Find paper'),
        ('输入论文 ID 或标题', 'Input paper ID or title'),
        ('返回相关的 GitHub 仓库', 'Return related GitHub repositories'),
        ('星标数、框架以及基准测试排名', 'Star counts, frameworks, and benchmark rankings'),
        ('当用户想知道', 'When user wants to know'),
        ('这篇论文有开源代码吗', 'Does this paper have open-source code'),
        ('某个任务的 SOTA 是什么', 'What is the SOTA for a certain task'),
        ('进入规划模式', 'Enter planning mode'),
        ('通知用户、等待审批', 'Notify user, wait for approval'),
        ('退出规划模式', 'Exit planning mode'),
        ('恢复正常对话', 'Resume normal conversation'),
        ('管理 /ask 提问和回复', 'Manage /ask questions and replies'),
        ('支持提问、回答、列表、关闭', 'Supports ask, answer, list, close'),
        ('获取 OA（开放获取）论文 PDF 下载链接', 'Get OA (Open Access) paper PDF download link'),
        ('输入 DOI、arXiv ID 或论文标题', 'Input DOI, arXiv ID, or paper title'),
        ('返回 PDF 下载 URL', 'Return PDF download URL'),
        ('当用户需要下载论文全文时使用', 'Use when user needs to download paper full-text'),
        ('查找某篇论文的引用文献列表', 'Find citation list of a paper'),
        ('返回引用该论文的文献列表', 'Return list of papers citing it'),
        ('当用户想了解', 'When user wants to know'),
        ('谁引用了这篇论文', 'Who cited this paper'),
        ('这篇论文的影响力', 'This paper'),
        ('查找与某篇论文相似的文献', 'Find papers similar to a given paper'),
        ('返回相似论文列表', 'Return similar papers list'),
        ('当用户想了解相关论文', 'When user wants to know related papers'),
        ('延伸阅读', 'Further reading'),
        ('获取指定 URL 的网页内容', 'Fetch web page content from specified URL'),
        ('当用户需要读取某个网页的详细内容时使用', 'Use when user needs to read detailed content of a web page'),
        ('检查会议/期刊投稿截止日期', 'Check conference/journal submission deadlines'),
        ('返回 CCF 推荐会议/期刊的截止日期列表', 'Return CCF recommended conference/journal deadline list'),
        ('当用户询问', 'When user asks'),
        ('某会议什么时候截止', 'When is the deadline for a conference'),
        ('投稿截止日期', 'Submission deadline'),
        ('管理后台进程', 'Manage background processes'),
        ('查询、终止、获取输出', 'Query, terminate, get output'),
        ('与 exec tool 配合使用', 'Use with exec tool'),
        ('恢复之前暂停的任务', 'Resume previously paused task'),
        ('当用户说', 'When user says'),
        ('继续', 'Continue'),
        ('接着', 'Proceed'),
        ('恢复', 'Resume'),
        ('自动加载最近的 pause 记录并恢复上下文', 'Automatically load latest pause record and restore context'),
        ('深度分析论文内容', 'Deep analysis of paper content'),
        ('精读模式', 'Close reading mode'),
        ('输入论文 ID', 'Input paper ID'),
        ('返回结构化分析报告', 'Return structured analysis report'),
        ('背景、方法、实验、结论、亮点、不足', 'Background, method, experiment, conclusion, highlights, limitations'),
        ('当用户需要', 'When user needs'),
        ('精读', 'Close reading'),
        ('深度分析', 'Deep analysis'),
        ('总结论文', 'Summarize paper'),
        ('学术搜索', 'Academic search'),
        ('跨', 'Across'),
        ('三路搜索', 'Three-way search'),
        ('输入关键词', 'Input keywords'),
        ('返回相关论文列表', 'Return related papers list'),
        ('含标题、作者、摘要、引用数', 'With title, authors, abstract, citation count'),
        ('当用户需要', 'When user needs'),
        ('搜索论文', 'Search papers'),
        ('查找文献', 'Find literature'),
        ('调研某个方向', 'Research a direction'),
        ('查找论文的参考文献列表', 'Find reference list of a paper'),
        ('返回该论文的参考文献列表', 'Return the paper'),
        ('当用户想了解', 'When user wants to know'),
        ('这篇论文引用了谁', 'Who did this paper cite'),
        ('参考文献', 'Reference list'),
        ('生成文献综述草稿', 'Generate literature review draft'),
        ('输入研究主题', 'Input research topic'),
        ('返回结构化文献综述', 'Return structured literature review'),
        ('含主题分类、关键论文、研究趋势', 'With topic categorization, key papers, research trends'),
        ('当用户需要', 'When user needs'),
        ('文献综述', 'Literature review'),
        ('研究总结', 'Research summary'),
        ('领域概览', 'Field overview'),
        ('提供科研选题建议', 'Provide research topic suggestions'),
        ('趋势分析和研究空白点识别', 'Trend analysis and research gap identification'),
        ('当用户需要选题指导', 'When user needs topic guidance'),
        ('研究方向建议', 'Research direction suggestions'),
        ('了解某个领域的研究空白时使用', 'To understand research gaps in a field'),
    ]
    
    result = text
    for zh, en in translations:
        if zh in result:
            result = result.replace(zh, en)
    
    return result

def process_file(filepath):
    """Process a single tool file."""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()
        
        if '_DESC' not in content and '_STATIC_DESC' not in content:
            return False
        
        # Find _DESC block
        lines = content.split('\n')
        new_lines = []
        in_desc = False
        desc_lines = []
        
        for line in lines:
            if '_DESC = (' in line or '_STATIC_DESC = "' in line:
                in_desc = True
                new_lines.append(line)
            elif in_desc:
                if line.strip() == ')' or '"""' in line:
                    # End of _DESC block, process it
                    desc_text = '\n'.join(desc_lines)
                    translated = translate_desc_text(desc_text)
                    if translated != desc_text:
                        new_lines.append(translated)
                    else:
                        new_lines.extend(desc_lines)
                    new_lines.append(line)
                    in_desc = False
                    desc_lines = []
                else:
                    desc_lines.append(line)
            else:
                new_lines.append(line)
        
        new_content = '\n'.join(new_lines)
        
        if new_content != content:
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
        if process_file(fp):
            print(f'  Translated: {fp}')
            translated += 1
    
    print(f'\nDone! Translated {translated} files')

if __name__ == '__main__':
    main()
