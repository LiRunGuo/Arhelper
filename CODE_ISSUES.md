# Code Issues - Arhelper Project

This file documents potential code quality issues found during the Chinese-to-English translation process. These issues should be addressed in future code improvements.

## Issue Categories

- **High Severity**: Security vulnerabilities, data loss risks
- **Medium Severity**: Error handling, hardcoded strings, potential bugs
- **Low Severity**: Style inconsistencies, incomplete features

---

## High Severity Issues

### 1. Command Injection Risk in exec_cmd.py
**File**: `/home/ubuntu/projects/Arhelper/arh/tools/exec_cmd.py`
**Issue**: Shell commands executed via `/bin/sh -c` without proper input validation
**Details**: The `exec` tool executes user-provided commands. While there's an `ApprovalGate` system, it relies on pattern matching which can be bypassed.
**Recommendation**: Implement stricter input validation and sanitization for shell commands

### 2. Bare Exception Handling (Security Masking)
**Files**: Multiple files across the project
**Issue**: Widespread use of `except Exception: pass` masks real errors
**Examples**:
- `/home/ubuntu/projects/Arhelper/arh/llm/models_catalog.py` (5 occurrences)
- `/home/ubuntu/projects/Arhelper/arh/llm/model_switch.py` (7 occurrences)
- `/home/ubuntu/projects/Arhelper/arh/runtime/approval.py`
**Recommendation**: Use specific exception types and log exceptions properly

---

## Medium Severity Issues

### 3. Hardcoded Strings in Source Code
**Files**: Multiple
**Issue**: User-facing strings hardcoded in source instead of externalized to constants/config
**Examples**:
- `/home/ubuntu/projects/Arhelper/arh/cli_entry.py`: `print(f"✓ 从模板创建 {cfg_path}")`
- `/home/ubuntu/projects/Arhelper/arh/tools/exec_cmd.py`: `_DESC = ("执行 shell 命令...")`
**Recommendation**: Externalize strings to a constants file or use a proper i18n approach

### 4. Path Traversal Risk
**Files**:
- `/home/ubuntu/projects/Arhelper/arh/tools/write_file.py`
- `/home/ubuntu/projects/Arhelper/arh/tools/read_file.py`
- `/home/ubuntu/projects/Arhelper/arh/tools/edit_file.py`
**Issue**: File operations may be vulnerable if `fs_policy.validate_path()` can be bypassed
**Recommendation**: Review and strengthen path validation logic

### 5. Missing Error Context
**Files**: Multiple
**Issue**: Exception handlers that silently pass or provide generic error messages
**Example**: `/home/ubuntu/projects/Arhelper/arh/tools/grep.py`:
```python
except Exception:
    continue  # Silently skips files that can't be read
```
**Recommendation**: Log errors with context for debugging

---

## Low Severity Issues

### 6. Inconsistent Naming Conventions
**Issue**: Mix of Chinese comments with English code, inconsistent underscore usage
**Recommendation**: Standardize on English comments and follow PEP 8

### 7. TODO/FIXME Comments (Incomplete Features)
**Files**:
- `/home/ubuntu/projects/Arhelper/arh/plugins/daily_push/plugin.py` (2 TODOs)
- `/home/ubuntu/projects/Arhelper/arh/gateway/wechat/adapter.py` (1 TODO)
- `/home/ubuntu/projects/Arhelper/arh/gateway/feishu/adapter.py` (3 TODOs)
**Details**:
- TODO: 从数据库获取热点信息，推送到各通道
- TODO: 初始化飞书 SDK Client
- TODO: 启动飞书事件订阅监听
**Recommendation**: Convert TODOs to tracked issues or implement the features

### 8. Potential Issues with Character Removal
**Files**: UI files with special characters
**Issue**: Some code uses Chinese characters or special Unicode for formatting
**Example**: `/home/ubuntu/projects/Arhelper/arh/ui/icons.py` uses Unicode icons
**Note**: These should be preserved during translation (they're not Chinese text)

---

## Translation Notes

### Files Translated So Far
- [ ] Phase 1: Comments
- [ ] Phase 2: Docstrings
- [ ] Phase 3: Log messages
- [ ] Phase 4: UI text
- [ ] Phase 5: Test files

### Common Mistakes to Avoid (Reminder)
1. Don't create double docstrings - ensure exactly one `"""` opens and one `"""` closes
2. Don't use em-dash — (U+2014) outside strings
3. Escape backslashes in regex/Shell strings: use `\\;` not `\;`
4. Don't translate test assertions prematurely - update tests after source translation

---

*This file will be updated as translation progresses and new issues are discovered.*
