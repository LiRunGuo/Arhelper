---
name: codebase_inspection
description: 代码仓库健康度分析 —— 文件数 / 行数 / 语言分布 / Top 大文件 / TODO/FIXME / 依赖统计。
version: "1.0"
tools:
  - exec
  - glob
  - grep
  - read_file
  - write_file
parameters:
  repo_path:
    type: string
    description: 代码仓库根目录绝对路径
    required: true
  output_file:
    type: string
    description: 报告输出路径，默认 <repo_path>/code_health.md
    required: false
  languages:
    type: string
    default: "py,js,ts,go,rs"
    description: 关注的语言扩展名（逗号分隔）
max_turns: 8
use_subagent: true
---

# Codebase Inspection Skill

对代码仓库 `{repo_path}` 做健康度分析。

## 执行顺序

### 1. 基础统计

```bash
cd {repo_path}
find . -type f -name "*.py" \
  -not -path "*/.venv/*" -not -path "*/venv/*" \
  -not -path "*/__pycache__/*" -not -path "*/.git/*" \
  -not -path "*/node_modules/*" -not -path "*/dist/*" \
  | wc -l
```

- 文件总数
- 总代码行数（`find ... -exec cat {} \; | wc -l`）
- 平均每文件行数

### 2. 各子包占比

- `glob` 所有 `.py` 文件
- 按顶层目录分组统计行数
- 输出表格：目录 / 文件数 / 行数 / 占比

### 3. Top 10 大文件

```bash
find . -name "*.py" ... -exec wc -l {} \; | sort -rn | head -15
```

超过 500 行的文件重点关注（candidate for 拆分）。

### 4. TODO / FIXME / HACK 注释

```bash
grep -rn "TODO\|FIXME\|XXX\|HACK" --include="*.py" . \
  -not -path "*/.venv/*" | head -30
```

输出列表：文件 + 行号 + 注释内容。

### 5. 依赖库统计（仅 Python）

```bash
grep -rho "^from \(\w\+\)\|^import \(\w\+\)" --include="*.py" . \
  | sed 's/from //; s/import //' | sort | uniq -c | sort -rn | head -20
```

标识 Top 10 引用最多的模块（含标准库）。

### 6. （可选）测试覆盖率

若 `{repo_path}/tests/` 存在：
- 测试文件数 / 比例
- 跑 `pytest --collect-only -q | wc -l` 数测试总数

## 输出报告

保存到 `{output_file}`（默认 `{repo_path}/code_health.md`）：

```markdown
# 代码健康度报告 — <仓库名>

**生成时间**: YYYY-MM-DD HH:MM

## 总体统计

| 指标 | 数值 |
|---|---|
| 文件总数 | X |
| 代码总行数 | Y |
| 平均每文件 | Z 行 |

## 各子包分布

| 目录 | 文件数 | 代码行数 | 占比 |
|---|---|---|---|
| arh/core | 23 | 3,456 | 28% |
| ... | | | |

## Top 10 大文件

| # | 文件 | 行数 |
|---|---|---|
| 1 | x.py | 987 |

⚠ 超过 500 行的文件可能需要拆分：<列举>

## TODO / FIXME

- `x.py:42` TODO: handle edge case
- ...

（如有 0 条，明说"代码注释整洁，未见未完成标记"）

## Top 依赖

| 包名 | 引用次数 |
|---|---|
| os | 234 |
| typing | 198 |

## 建议

- <具体建议 1：如 "arh/tools/xxx.py 972 行，建议拆为 read/write/validate 三个模块"》
- <具体建议 2>
```

## 禁止

- 不要统计 `.venv / node_modules / .git / __pycache__ / dist` 里的文件
- 不要猜数字 —— 所有统计必须有对应 exec 输出佐证
- 报告里不要重复贴 grep 原始输出，要归纳
