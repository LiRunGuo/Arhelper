---
name: python-logging-integration
description: 为 Python 项目添加完整的日志系统（logging.ini + 配置初始化 + 模块集成）
version: "1.0"
use_subagent: true
parameters:
  project_path:
    type: string
    required: true
    description: 项目根目录路径
  task_file:
    type: string
    required: false
    description: 任务描述文件路径
    default: "{project_path}/TASK.md"
tools:
  - glob
  - read_file
  - write_file
  - edit_file
  - exec
max_turns: 15
---

# Python Logging Integration

当需要为 Python 项目添加完整的日志系统（日志配置、初始化、各模块集成）时使用。

## 执行步骤

1. `glob` 扫描 `{project_path}` 下所有 `.py` 文件结构
2. `read_file` 读取 `{task_file}` 了解任务需求
3. `read_file` 读取项目主要模块（app.py、utils.py、config/*.py）了解代码结构
4. `write_file` 创建 `{project_path}/config/logging.ini` 定义日志格式和处理器
5. `write_file` 修改 `{project_path}/config/__init__.py` 添加日志初始化逻辑
6. `read_file` 读取各配置文件（api.py、database.py 等）
7. `edit_file` 在 app.py 中添加 logger 实例和日志调用
8. `edit_file` 在 utils.py 中添加 logger 实例和日志调用
9. `edit_file` 在 config/*.py 中添加日志初始化
10. `exec` 运行测试验证日志功能

## 产物

- `{project_path}/config/logging.ini`：日志配置文件
- `{project_path}/config/__init__.py`：日志初始化模块
- 修改后的各 Python 模块：包含 logger 实例和日志调用
- `{project_path}/logs/app.log`：生成的日志文件