---
name: github_code_review
description: 代码评审助手 —— 分析 git diff，识别问题（bug / 安全 / 风格 / 性能），给出具体修改建议。
version: "1.0"
tools:
  - exec
  - read_file
  - grep
parameters:
  target:
    type: string
    description: 评审目标 —— "HEAD" / "HEAD~3" / "main..feature-branch" / 具体 commit / PR 号（需 gh cli）
    default: "HEAD"
  focus:
    type: string
    description: 侧重方向
    enum: [all, security, performance, style, bugs]
    default: all
max_turns: 10
use_subagent: true
---

# GitHub Code Review Skill

对 `{target}` 做代码评审，侧重 `{focus}`。

## 步骤

### 1. 获取 diff

```bash
# 如果 target 看起来是 PR 号（纯数字）
gh pr diff {target}          # 需装 gh cli

# 否则本地 git
git diff {target}              # 若 target=HEAD 则 diff 最后一次改动
git log {target} -n 5 --oneline  # 看看是什么改动
```

先 `exec` 拿到完整 diff。

### 2. 扫描关注点（依次检查）

#### 2.1 Bugs（最高优先级）
- 空指针 / 未处理异常 / 边界条件
- 死循环 / 资源泄漏
- 错误的错误处理（`except Exception: pass`）

#### 2.2 Security
- SQL 注入 / 命令注入（用户输入拼进 shell/sql）
- 硬编码 API key / 密码 / token
- 路径遍历（`../`）
- 不验证的 HTTP 请求

用 `grep -n` 在 diff 涉及文件里搜 `os.system / subprocess.call(shell=True) / eval / exec` 这些危险 API。

#### 2.3 Performance
- N+1 查询 / 不必要的 list(range(n))
- 大文件全量读进内存
- 没用 async 的 I/O 密集循环

#### 2.4 Style & Readability
- 变量命名不清（`d`, `tmp`, `x1`）
- 函数超过 50 行
- 深层嵌套（>3 层 if/for）
- 魔法数字不抽常量

#### 2.5 Tests
- diff 改了逻辑但没动测试 → warning
- 改了公开 API 没更新 docstring

### 3. 产出评审报告

格式：

```markdown
## 📝 Code Review: {target}

**Focus**: {focus}
**Files changed**: X
**Net lines**: +Y -Z

### 🔴 Blocking Issues（必须改才能 merge）

1. **SQL 注入** `arh/data/query.py:45`
   ```python
   # 当前
   cursor.execute(f"SELECT * FROM t WHERE id={user_id}")
   # 建议
   cursor.execute("SELECT * FROM t WHERE id=%s", (user_id,))
   ```
   **原因**: `user_id` 来自 HTTP 参数，未 escape。

### 🟡 Non-Blocking Suggestions

1. **函数过长** `arh/core/runner.py:120` (87 lines)
   建议拆分为 `prepare() / execute() / cleanup()` 三个函数。

### 🟢 Nice-to-have

1. **文档**: 新增的 `def foo(x, y)` 没 docstring

### ✅ 做得好

- 测试覆盖了新 API
- 命名清晰
- 无硬编码密钥

### 总评

- **建议**: Approve / Request changes / Comment
- **优先级**: 先修 blocking 再看 non-blocking
```

## 规则

- **具体引用文件和行号**（不要"代码里有个地方..."）
- **给出修改示例**（不是只说"建议重构"）
- 区分 blocking / non-blocking / nice-to-have
- 如果 diff 空或非常小（<20 行），直接评审完就好，不要硬凑问题
- **禁止** 对没看见的文件评论
