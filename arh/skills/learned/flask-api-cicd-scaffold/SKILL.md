---
name: flask-api-cicd-scaffold
description: 从零搭建带CI/CD的Flask API服务（包含配置、测试、Docker）
version: "1.0"
use_subagent: true
parameters:
  task_file:
    type: string
    required: true
    description: TASK.md 文件路径，包含项目需求规格
  project_root:
    type: string
    required: true
    description: 项目根目录绝对路径
  app_name:
    type: string
    required: false
    description: Flask 应用名称，默认 flask-api
    default: flask-api
tools:
  - read_file
  - glob
  - task_manage
  - write_file
  - edit_file
  - exec
max_turns: 25
---

# Flask API + CI/CD 项目脚手架

当用户需要在指定目录下从零构建一个包含配置管理、单元测试、GitHub Actions CI/CD 和 Docker 部署的 Flask API 服务时使用。

## 执行步骤

1. `read_file` 读取 `{task_file}` 获取项目需求规格
2. `glob` 检查 `{project_root}` 现有结构，避免重复创建
3. `task_manage(action=create)` 创建任务追踪
4. `write_file` 创建 `requirements.txt`（flask、pytest、requests 等依赖）
5. `write_file` 创建 `pytest.ini` 测试配置文件
6. `write_file` 创建 `config/__init__.py` 配置模块初始化
7. `write_file` 创建 `config/settings.py` 环境配置类（development/production）
8. `write_file` 创建 `app.py` Flask 主应用（路由、健康检查、API 端点）
9. `write_file` 创建 `tests/__init__.py` 测试包初始化
10. `write_file` 创建 `tests/test_app.py` 单元测试（路由测试、边界条件）
11. `write_file` 创建 `.github/workflows/ci.yml` GitHub Actions 流水线（lint + test + 报告）
12. `write_file` 创建 `Dockerfile` 多阶段构建（安装依赖 + 运行测试 + 打包）
13. `write_file` 创建 `README.md` 项目文档
14. `exec` 运行 `cd {project_root} && pip install -r requirements.txt -q` 安装依赖
15. `exec` 运行 `cd {project_root} && pytest -v` 验证测试通过
16. 如测试失败，用 `edit_file` 修复 `app.py` 或 `tests/test_app.py`
17. 重复步骤 15-16 直至测试全部通过
18. `task_manage(action=update)` 更新任务状态为完成

## 产物

- `{project_root}/app.py` — Flask 主应用
- `{project_root}/config/settings.py` — 配置模块
- `{project_root}/tests/test_app.py` — 单元测试
- `{project_root}/.github/workflows/ci.yml` — CI/CD 流水线
- `{project_root}/Dockerfile` — 容器化构建文件
- `{project_root}/requirements.txt` — 依赖清单
- `{project_root}/pytest.ini` — 测试配置
- `{project_root}/README.md` — 项目文档