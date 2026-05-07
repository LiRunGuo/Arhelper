---
name: systematic_debugging
description: 遇到 bug/测试失败时的 4 阶段根因分析法。不允许在没理解原因前就改代码。
version: "1.0"
tools:
  - read_file
  - grep
  - glob
  - exec
  - edit_file
parameters:
  symptom:
    type: string
    description: bug 症状描述（错误信息 / 测试失败输出 / 异常行为）
    required: true
  repro_command:
    type: string
    description: （可选）能复现 bug 的命令
    required: false
max_turns: 15
use_subagent: true
---

# Systematic Debugging Skill

你遇到一个 bug：`{symptom}`。**绝对不允许** 在没搞清楚根因前就盲目改代码、加 try/except、加打印。

## 4 阶段流程（必须顺序执行）

### 阶段 1: Reproduce（复现）

**目的**：确保 bug 稳定可复现，不是玄学。

1. 如果给了 `{repro_command}`，直接 `exec` 跑一次，记录**完整 traceback / 输出**
2. 如果没给，找测试脚本 / main 入口 / 最小示例，构造复现命令
3. 连跑 2 次，**确认每次都失败且失败方式一致**
4. 如果只偶发，标注"疑似时序相关"但继续分析

**禁止**：在这一阶段改任何代码。

### 阶段 2: Localize（定位）

**目的**：找到出 bug 的**那一行**（不是模糊的"那个模块"）。

1. 从 traceback 最顶层开始，`read_file` 读出错的文件 + 函数完整上下文（不只错的那一行）
2. 读**直接调用方**（backtrace 倒数第 2 层）
3. 如果涉及框架/第三方库，**跳过第三方内部**，回到自己的代码
4. 用 `grep` 找相似的代码是不是已经有人踩过同样的坑（搜错误关键词）

**产出**：一句话定位：**文件 X 第 Y 行，调用 Z 时 W 不成立**。

### 阶段 3: Understand（理解）

**目的**：解释**为什么**这个值/状态会错。

**连问 5 个为什么**：

- 为什么这个值是 None？→ 因为 xxx 函数返回 None
- 为什么 xxx 函数返回 None？→ 因为输入参数是 yyy
- 为什么输入参数是 yyy？→ 因为上游 zzz 没初始化
- 为什么 zzz 没初始化？→ 因为配置缺失 aaa
- 为什么配置缺失 aaa？→ **这是根因**

产出：
- **直接原因**（一句话，代码层）
- **根本原因**（一句话，为什么这种代码会被写出来 / 为什么这个 case 没被测试覆盖）

### 阶段 4: Fix + Verify（修复并验证）

**目的**：改最小范围 + 加测试防止再犯。

1. 制定修复方案（**先写不改**）：
   - 最小改动：改什么、改几行
   - 要不要同时改其他类似位置（grep 查一下）
2. 用 `edit_file` 改代码
3. **加一个回归测试**（写测试函数 → exec pytest 确认它确实能抓住 bug）
4. 再跑一遍阶段 1 的复现命令，**确认 bug 消失**
5. 跑所有相关测试，确保没引入回归

## 输出格式（最终回复）

```markdown
## 🐛 Bug 根因分析

**症状**: {symptom}

### 1. 复现
✓ 能稳定复现 / ⚠ 只偶发（疑似 XXX）

### 2. 定位
- 出错位置: `arh/core/xxx.py:123`
- 直接出错行: `foo = self.bar.baz()`

### 3. 根因
- **直接原因**: self.bar 为 None
- **根本原因**: 构造器里 self.bar 只在 config.x=True 时设置，用户忘了配

### 4. 修复
- 改动: `arh/core/xxx.py:45`
- 新增测试: `tests/test_xxx.py::test_bar_none_case`
- 验证: pytest 通过 ✓

### 预防
- 建议在 config validation 层加校验（下次再犯直接报错而不是 crash）
```

## 严格禁止

- ❌ 阶段 1 没做就跳到阶段 4
- ❌ "可能是 xxx" —— 用词要肯定，不确定就继续查
- ❌ 只为了让错误消失加 `try/except: pass`
- ❌ 不写回归测试直接收工
