---
name: ml-model-comparison
description: 使用 sklearn 对比多个分类模型（5折CV），输出性能报告和差异分析
version: "1.0"
use_subagent: true
parameters:
  output_dir:
    type: string
    required: true
    description: 实验输出目录，如 /tmp/ml_exp
  models:
    type: string
    required: false
    description: 逗号分隔的模型列表
    default: LogisticRegression,RandomForest,SVC
  cv_folds:
    type: integer
    required: false
    description: 交叉验证折数
    default: 5
tools:
  - exec
  - write_file
  - read_file
max_turns: 10
---

# ML Model Comparison

当用户需要对比多个 sklearn 分类器的性能并生成报告时使用。

## 执行步骤

1. `exec` 创建目录 `mkdir -p {output_dir}`
2. `write_file` 创建 `train.py`，包含：
   - 生成数据：`make_classification(n_samples=1000, n_features=20, random_state=42)`
   - 导入指定模型，用 `cross_validate(scv={cv_folds}, return_train_score=False)`
   - 收集 `accuracy` 和 `f1_weighted` 指标，输出 `results.json`
3. `exec` 用可用 Python 环境运行脚本 `python {output_dir}/train.py`
4. 若报错，根据错误信息调整导入或环境后重试
5. `read_file` 读取 `results.json`
6. `write_file` 生成 `report.md`，含：
   - 汇总表格（模型 | Accuracy | F1 | 排名）
   - 差异分析：若某模型低于最优 >5%，给出原因
   - 产物清单

## 产物

- `{output_dir}/train.py`：训练脚本
- `{output_dir}/results.json`：原始指标数据
- `{output_dir}/report.md`：对比报告（含表格和差异分析）