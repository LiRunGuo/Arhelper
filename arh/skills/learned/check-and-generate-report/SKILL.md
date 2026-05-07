---
name: check-and-generate-report
description: 检查报告是否存在，若不存在则重新执行任务并生成报告
version: "1.0"
use_subagent: true
parameters:
  target_dir:
    type: string
    required: true
    description: 目标目录路径
  report_file:
    type: string
    required: false
    description: 报告文件名
    default: report.md
  train_script:
    type: string
    required: false
    description: 训练脚本文件名
    default: train.py
tools:
  - glob
  - exec
  - write_file
max_turns: 10
---

# Check and Generate Report

当用户说"检查X报告是否存在，不存在请重新生成"时使用此 skill。

## 执行步骤

1. `glob(pattern={target_dir}/*)` 检查目标目录是否已有产物
2. 若文件缺失（步骤1无结果），执行以下：
   - `exec` 创建目标目录 `mkdir -p {target_dir}`
   - `write_file` 创建训练脚本 `{train_script}`
   - `exec` 安装依赖 `pip install scikit-learn`
   - `exec` 执行训练脚本
3. `exec` 验证产物 `ls -la {target_dir}/`

## 产物

- `{target_dir}/{report_file}`：结构化报告（表格+排名+产物清单）
- `{target_dir}/{train_script}`：可复用的训练脚本
- `{target_dir}/results.json`：原始实验数据