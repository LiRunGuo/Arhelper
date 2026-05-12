#!/usr/bin/env python3
"""
Translate _DESC variables in tool files from Chinese to English.
Uses regex to find and replace _DESC blocks.
"""

import re
import os
from pathlib import Path

# English translations for each file's _DESC
TRANSLATIONS = {
    'exit_plan_mode.py': (
        "Submit execution plan and request to enter execute mode.\n"
        "**When to use**: After you have used task_manage(create) to list complete steps "
        "and gathered sufficient info using read-only tools, call this tool before executing "
        "any write operations (write_file/edit_file/exec/crawl).\n"
        "**Parameters**:\n"
        "- summary: A concise plan description telling the user what you intend to do "
        "(the user will review and approve)\n"
        "**Result**: After user approval, enters execute mode and you can call write tools."
    ),
    
    'task_manage.py': (
        "Manage task column table (TODO). Agent should use this tool to plan and track "
        "progress when starting complex tasks.\n"
        "Actions:\n"
        "- action='create' + subject + description: create new task\n"
        "- action='update' + task_id + (status/subject/...): update task "
        "(status: pending/in_progress/completed/deleted)\n"
        "- action='list' + (status/limit): list all tasks in current session\n"
        "- action='get' + task_id: view single task details\n"
        "- action='delete' + task_id: soft delete\n"
        "\nBest practices:\n"
        "1. Use create to plan before complex tasks (>= 3 steps)\n"
        "2. Update status to 'in_progress' before starting a step\n"
        "3. Update status to 'completed' immediately after finishing, don't batch\n"
        "4. Only allow one task in 'in_progress' at a time"
    ),
    
    'search.py': (
        "Search academic papers. Supports multi-source search (Arxiv/Semantic Scholar/OpenAlex), "
        "returns paper title, authors, abstract, citation count, links, etc.\n"
        "Use this tool when user needs to find papers."
    ),
    
    'find_citations.py': (
        "Find all papers that cite a given paper.\n"
        "Input the paper's Arxiv ID, DOI or Semantic Scholar URL, returns a list of papers "
        "that cite it.\n"
        "Use this tool when user wants to know 'who cited this paper' or 'what is the impact "
        "of this paper'."
    ),
    
    'find_references.py': (
        "Find all references cited by a paper.\n"
        "Input the paper's Arxiv ID, DOI or Semantic Scholar URL, returns the reference list "
        "of that paper.\n"
        "Use this tool when user wants to know 'what papers does this paper cite' or "
        "'what is the theoretical foundation of this paper'."
    ),
    
    'get_oa_pdf.py': (
        "Find free PDF download links for papers.\n"
        "Input paper's DOI or Arxiv link, returns open access status and PDF URL.\n"
        "Use this tool when user wants to 'download this paper for free' or 'find the full "
        "PDF text'."
    ),
    
    'analyze.py': (
        "Parse the core content of a paper, including research methods, experimental design, "
        "experimental results, and conclusions.\n"
        "Use when user provides a paper link or needs in-depth paper analysis.\n"
        "Supports Arxiv links, DOI, Semantic Scholar URL to automatically get abstracts "
        "and metadata."
    ),
    
    'find_similar.py': (
        "Find related papers similar to a given paper.\n"
        "Input the paper's Arxiv ID, DOI or Semantic Scholar URL, returns similar papers "
        "recommended by S2.\n"
        "Use this tool when user wants to 'find more similar papers' or 'expand reading "
        "scope'."
    ),
    
    'check_deadlines.py': (
        "Query upcoming CCF conference submission deadlines.\n"
        "Supports filtering by CCF rank and field.\n"
        "Use this tool when user wants to know 'which CCF Class A conferences are about to "
        "deadline' or 'what CCF conferences are in the CV field'."
    ),
    
    'literature_review.py': (
        "Generate literature review for a specified academic topic.\n"
        "Input research topic and time range, returns a list of key papers classified by "
        "topic and trend analysis.\n"
        "Use this tool when user needs 'review X field', 'latest progress in X field', or "
        "'what important work exists in X direction'."
    ),
    
    'process.py': (
        "Manage shell sessions backgrounded by exec tool. Common usage:\n"
        "- action='list': list all sessions (with status, command, runtime)\n"
        "- action='poll' + session_id: read new output since last read (non-blocking)\n"
        "  optional wait_ms: if no new output, wait up to this many milliseconds\n"
        "- action='log' + session_id: same as poll (more intuitive semantics)\n"
        "- action='write' + session_id + data: write to stdin "
        "(suitable for interactive programs)\n"
        "  optional close_after=true: close stdin after writing\n"
        "- action='kill' + session_id: terminate process (default SIGTERM)\n"
        "  optional signal='KILL' for forced termination\n"
        "- action='status' + session_id: query session snapshot"
    ),
    
    'recommend.py': (
        "Provide research topic suggestions, trend analysis and research gap identification.\n"
        "Use when user needs topic guidance, research direction suggestions, or "
        "understanding research gaps in a field."
    ),
    
    'resume_task.py': (
        "Resume an interrupted task from a saved checkpoint, allowing the Agent to "
        "continue execution from the interrupt point.\n"
        "Actions:\n"
        "- action='list': list recent checkpoints (with task_id, turn, save time)\n"
        "- action='resume' + task_id: resume specified task's execution "
        "(continue using previously saved messages)\n"
        "- action='delete' + task_id: delete a checkpoint\n"
        "\nTypical scenario: after network interrupt/restart during long task execution, "
        "user uses /resume <task_id> to let Agent continue."
    ),
    
    'web_fetch.py': (
        "Fetch web content from a specified URL.\n"
        "Use when needing to read detailed content of a webpage."
    ),
}

def find_desc_block(content: str) -> tuple:
    """
    Find _DESC assignment block in content.
    Handles both single-line (_DESC = "...") and multi-line (_DESC = (...)) formats.
    Returns (start_index, end_index) or (None, None) if not found.
    """
    # Try multi-line format first: _DESC = (
    start_pattern = r'^_DESC\s*=\s*\('
    match = re.search(start_pattern, content, re.MULTILINE)
    if match:
        start_idx = match.start()
        
        # Find the closing parenthesis by counting parentheses
        paren_count = 0
        in_string = False
        string_char = None
        i = match.end()  # Start right after the opening paren
        
        while i < len(content):
            char = content[i]
            
            # Handle string literals
            if in_string:
                if char == '\\':  # Escape character
                    i += 2
                    continue
                if char == string_char:
                    in_string = False
                i += 1
                continue
            
            if char in ('"', "'"):
                # Check if it's a triple quote
                if i + 2 < len(content) and content[i:i+3] in ('"""', "'''"):
                    in_string = True
                    string_char = content[i:i+3]
                    i += 3
                else:
                    in_string = True
                    string_char = char
                    i += 1
                continue
            
            if char == '(':
                paren_count += 1
            elif char == ')':
                if paren_count == 0:
                    # This is the closing paren
                    end_idx = i + 1
                    return start_idx, end_idx
                paren_count -= 1
            
            i += 1
        
        return None, None
    
    # Try single-line format: _DESC = "..."
    single_pattern = r'^_DESC\s*=\s*["\'](.*)["\']'
    match = re.search(single_pattern, content, re.MULTILINE)
    if match:
        start_idx = match.start()
        end_idx = match.end()
        return start_idx, end_idx
    
    return None, None

def translate_file(filepath: Path) -> bool:
    """Translate _DESC in a single file. Returns True if successful."""
    filename = filepath.name
    
    if filename not in TRANSLATIONS:
        print(f"  Skipping {filename} (no translation available)")
        return False
    
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Find _DESC block
        start_idx, end_idx = find_desc_block(content)
        if start_idx is None:
            print(f"  {filename}: Could not find _DESC block")
            return False
        
        # Extract the indentation of _DESC
        line_start = content.rfind('\n', 0, start_idx) + 1
        indent = content[line_start:start_idx]
        
        # Check if it's single-line or multi-line format
        desc_line = content[start_idx:end_idx]
        is_single_line = '(' not in desc_line.split('=')[1].strip()[:1]
        
        if is_single_line:
            # Single-line format: _DESC = "..."
            # Check if translation contains newlines - if so, convert to multi-line format
            translation = TRANSLATIONS[filename]
            if '\n' in translation:
                # Convert to multi-line format
                new_desc = f"{indent}_DESC = (\n"
                lines = translation.split('\n')
                for line in lines:
                    if line:
                        new_desc += f'{indent}    "{line}\\n"\n'
                    else:
                        new_desc += f'{indent}    "\\n"\n'
                new_desc = new_desc.rstrip() + "\n"
                new_desc += f"{indent})"
            else:
                # Keep as single-line format
                new_desc = f'{indent}_DESC = "{translation}"'
            new_content = content[:start_idx] + new_desc + content[end_idx:]
        else:
            # Multi-line format: _DESC = (\n ... \n)
            # Build new _DESC block
            new_desc = f"{indent}_DESC = (\n"
            # Add the translated string with proper indentation
            lines = TRANSLATIONS[filename].split('\n')
            for line in lines:
                if line:
                    new_desc += f'{indent}    "{line}\\n"\n'
                else:
                    new_desc += f'{indent}    "\\n"\n'
            new_desc = new_desc.rstrip() + "\n"
            new_desc += f"{indent})"
            
            # Replace the old _DESC block
            new_content = content[:start_idx] + new_desc + content[end_idx:]
        
        # Write back
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(new_content)
        
        print(f"  ✓ Translated {filename}")
        return True
        
    except Exception as e:
        print(f"  ✗ Error translating {filename}: {e}")
        return False

def main():
    tools_dir = Path('/home/ubuntu/projects/Arhelper/arh/tools')
    
    print("Translating _DESC variables in tool files...")
    print(f"Files to translate: {len(TRANSLATIONS)}\n")
    
    success_count = 0
    for filename in sorted(TRANSLATIONS.keys()):
        filepath = tools_dir / filename
        if filepath.exists():
            if translate_file(filepath):
                success_count += 1
        else:
            print(f"  File not found: {filename}")
    
    print(f"\nCompleted: {success_count}/{len(TRANSLATIONS)} files translated")

if __name__ == '__main__':
    main()
