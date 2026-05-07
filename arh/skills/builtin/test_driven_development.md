---
name: test_driven_development
description: TDD 流程 —— 写功能前先写测试，走 RED/GREEN/REFACTOR 三阶段。
version: "1.0"
tools:
  - read_file
  - grep
  - glob
  - write_file
  - edit_file
  - exec
parameters:
  feature:
    type: string
    description: 要实现的功能（一句话）
    required: true
  test_file:
    type: string
    description: 测试文件路径（没指定则由 skill 推断）
    required: false
max_turns: 12
use_subagent: true
---

# Test-Driven Development Skill

你要实现 `{feature}`。**先写测试，再写实现**。走 RED → GREEN → REFACTOR。

## 阶段 1: RED（写测试，让它失败）

### 1.1 理解需求
- `{feature}` 的输入是什么？输出是什么？边界情况？
- 若描述不清 → 先反问用户（不要自己假设）

### 1.2 定位测试文件
- 给了 `{test_file}` → 用它
- 没给 → `glob` 找 `tests/` 或 `test_*.py`；推断合适命名（如 `tests/test_<feature_slug>.py`）

### 1.3 写测试
**覆盖 3 类 case**：
- **Happy path**: 最典型的正确输入
- **Edge case**: 空输入 / 极大输入 / 类型边界
- **Error case**: 非法输入 / 异常处理

示例骨架：

```python
import pytest
from module import target_function   # 注意：此时 target_function 还不存在

def test_happy_path():
    assert target_function(normal_input) == expected_output

def test_empty_input():
    assert target_function([]) == []  # 或 raises

def test_invalid_input():
    with pytest.raises(ValueError):
        target_function(None)
```

### 1.4 跑测试，**确认它失败**

```
exec pytest {test_file}::test_happy_path -x
```

**必须看到失败**（因为实现还没写）。如果意外通过了，说明测试没测到点子上，回 1.3。

## 阶段 2: GREEN（写最小实现让测试通过）

### 2.1 写 **最简单** 的实现

不要一步到位。能用 `if x: return y` 搞定就不要泛化。

```python
def target_function(x):
    if x is None:
        raise ValueError("x cannot be None")
    if not x:
        return []
    return [item * 2 for item in x]  # 最朴素实现
```

### 2.2 跑测试直到全绿

```
exec pytest {test_file} -v
```

- 全绿 → 进入阶段 3
- 有红 → 只改代码让红变绿，**不要在此时重构**

## 阶段 3: REFACTOR（优化不改行为）

**前提**：所有测试必须 GREEN。

### 做什么
- 消除重复代码（DRY）
- 提取有名字的常量
- 改善命名
- 拆分过长函数

### 不做什么
- 加新功能（那是下一个 cycle）
- 改测试（测试定义了正确的行为）

### 每改一次都跑测试

```
exec pytest {test_file}
```

保持全绿。一旦红了立即回滚。

## 阶段 4: Final Check

```
exec pytest                      # 跑所有测试（确保没破坏其他）
exec pytest --cov={module}       # 若装了 pytest-cov，看覆盖率
```

## 输出格式

```markdown
## ✅ TDD 完成：{feature}

### RED
- 测试文件: `tests/test_xxx.py`
- 3 个测试 case（happy/edge/error）
- 首次运行：3 FAIL ✓（确认测试有效）

### GREEN
- 实现文件: `module/xxx.py`
- 实现策略: <一句话>
- 运行：3 PASS ✓

### REFACTOR
- <列出重构动作：如"提取 helper 函数 sanitize_input"、"DRY 掉 3 处重复"等；若无则写"无重构需要"》

### 最终测试
- 本 skill 涉及测试: 3/3 PASS
- 全部测试: X/Y PASS（无回归）
- 覆盖率: xx%（如可用）
```

## 禁止

- ❌ 不写测试就写实现（任何时候都不允许）
- ❌ 测试失败时在测试里加 assert True 让它过
- ❌ 重构阶段顺手加新功能
- ❌ 跳过 RED 直接 GREEN（如果测试一上来就绿，说明没测到点子上）
