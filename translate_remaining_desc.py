#!/usr/bin/env python3
"""Translate remaining _DESC in tool files - working version."""
import os
import re
from pathlib import Path

# Translations for remaining tool files
TRANSLATIONS = {
    # find_code.py
    'find论文的开源代码实现和基准测试结果。': 'Find paper\'s open-source code implementation and benchmark results.',
    '输入论文 ID or标题，返回相关的 GitHub 仓库、星标数、框架以及基准测试排名。': 'Input paper ID or title, return related GitHub repositories, star counts, frameworks, and benchmark rankings.',
    '当用户想知道「这篇论文有开源代码吗」「某个任务的 SOTA 是什么」时使用此tool。': 'Use this tool when user wants to know "Does this paper have open-source code?" or "What is the SOTA for a certain task?".',
    
    # enter_plan_mode.py
    '进入规划模式 —— 通知用户、等待审批。': 'Enter planning mode - notify user, wait for approval.',
    
    # ask_manage.py
    '管理 /ask 提问和回复。支持提问、回答、列表、关闭。': 'Manage /ask questions and replies. Supports ask, answer, list, close.',
    
    # exit_plan_mode.py
    '退出规划模式 —— 通知用户、恢复正常对话。': 'Exit planning mode - notify user, resume normal conversation.',
    
    # get_oa_pdf.py
    '获取 OA（开放获取）论文 PDF 下载链接。': 'Get OA (Open Access) paper PDF download link.',
    '输入 DOI、arXiv ID 或论文标题，返回 PDF 下载 URL（如可用）。': 'Input DOI, arXiv ID, or paper title, return PDF download URL (if available).',
    '当用户需要下载论文全文时使用。': 'Use when user needs to download paper full-text.',
    
    # find_citations.py
    '查找某篇论文的引用文献列表。': 'Find citation list of a paper.',
    '输入论文 ID，返回引用该论文的文献列表（来源：Google Scholar / Crossref）。': 'Input paper ID, return list of papers citing it (source: Google Scholar / Crossref).',
    '当用户想了解「谁引用了这篇论文」「这篇论文的影响力」时使用。': 'Use when user wants to know "Who cited this paper?" or "This paper\'s impact".',
    
    # find_similar.py
    '查找与某篇论文相似的文献。': 'Find papers similar to a given paper.',
    '输入论文 ID or标题，返回相似论文列表（来源：SemanticScholar）。': 'Input paper ID or title, return similar papers list (source: SemantiScholar).',
    '当用户想了解「相关论文」「延伸阅读」时使用。': 'Use when user wants to know "related papers" or "further reading".',
    
    # web_fetch.py
    '获取指定 URL 的网页内容。当用户需要读取某个网页的详细内容时使用。': 'Fetch web page content from specified URL. Use when user needs to read detailed content of a web page.',
    
    # check_deadlines.py
    '检查会议/期刊投稿截止日期。': 'Check conference/journal submission deadlines.',
    '返回 CCF 推荐会议/期刊的截止日期列表（来源：CCF Deadlines crawler）。': 'Return CCF recommended conference/journal deadline list (source: CCF Deadlines crawler).',
    '当用户询问「某会议什么时候截止」「投稿截止日期」时使用。': 'Use when user asks "When is the deadline for a conference?" or "Submission deadline".',
    
    # process.py
    '管理后台进程（查询、终止、获取输出）。': 'Manage background processes (query, terminate, get output).',
    '与 exec tool 配合使用：exec 返回 session_id 后，用此 tool 查询进程状态、获取输出或终止进程。': 'Use with exec tool: after exec returns session_id, use this tool to query process status, get output, or terminate process.',
    
    # resume_task.py
    '恢复之前暂停的任务。': 'Resume previously paused task.',
    '当用户说「继续」「接着」「恢复」时使用，自动加载最近的 pause 记录并恢复上下文。': 'Use when user says "continue", "proceed", or "resume", automatically load latest pause record and restore context.',
    
    # analyze.py
    '深度分析论文内容（精读模式）。': 'Deep analysis of paper content (close reading mode).',
    '输入论文 ID，返回结构化分析报告（背景、方法、实验、结论、亮点、不足）。': 'Input paper ID, return structured analysis report (background, method, experiment, conclusion, highlights, limitations).',
    '当用户需要「精读」「深度分析」「总结论文」时使用。': 'Use when user needs "close reading", "deep analysis", or "summarize paper".',
    
    # search.py
    '学术搜索：跨 DBLP / SemanticScholar / Arxiv 的三路搜索。': 'Academic search: three-way search across DBLP / SemanticScholar / Arxiv.',
    '输入关键词，返回相关论文列表（含标题、作者、摘要、引用数）。': 'Input keywords, return related papers list (with title, authors, abstract, citation count).',
    '当用户需要「搜索论文」「查找文献」「调研某个方向」时使用。': 'Use when user needs to "search papers", "find literature", or "research a direction".',
    
    # find_references.py
    '查找论文的参考文献列表。': 'Find reference list of a paper.',
    '输入论文 ID，返回该论文的参考文献列表（来源：Google Scholar / SemanticScholar）。': 'Input paper ID, return the paper\'s reference list (source: Google Scholar / SemanticScholar).',
    '当用户想了解「这篇论文引用了谁」「参考文献」时使用。': 'Use when user wants to know "Who did this paper cite?" or "reference list".',
    
    # literature_review.py
    '生成文献综述草稿。': 'Generate literature review draft.',
    '输入研究主题，返回结构化文献综述（含主题分类、关键论文、研究趋势）。': 'Input research topic, return structured literature review (with topic categorization, key papers, research trends).',
    '当用户需要「文献综述」「研究总结」「领域概览」时使用。': 'Use when user needs "literature review", "research summary", or "field overview".',
    
    # recommend.py
    '提供科研选题建议、趋势分析和研究空白点识别。': 'Provide research topic suggestions, trend analysis, and research gap identification.',
    '当用户需要选题指导、研究方向建议或了解某个领域的研究空白时使用。': 'Use when user needs topic guidance, research direction suggestions, or to understand research gaps in a field.',
}

def translate_file(filepath):
    """Translate _DESC in a single file."""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()
        
        original = content
        replaced = 0
        
        # Apply translations
        for zh, en in TRANSLATIONS.items():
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
    # Find all tool files
    tool_files = []
    for root, dirs, files in os.walk('arh/tools'):
        dirs[:] = [d for d in dirs if d not in ('__pycache__', 'venv')]
        for file in files:
            if file.endswith('.py') and not file.startswith('test_'):
                fp = Path(root) / file
                tool_files.append(str(fp))
    
    print(f'Checking {len(tool_files)} tool files for _DESC translation...\n')
    
    total_replaced = 0
    files_processed = 0
    
    for fp in tool_files:
        replaced = translate_file(fp)
        if replaced > 0:
            print(f'  Translated {replaced} items in {fp}')
            total_replaced += replaced
            files_processed += 1
    
    print(f'\nDone! Processed {files_processed} files, {total_replaced} total translations')

if __name__ == '__main__':
    main()
