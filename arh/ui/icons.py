"""
ARH 图标库

参考 Claude Code figures + OpenClaw 的 emoji 选择，
统一收口避免各处散落硬编码。
"""


class ICON:
    # ---- 生命周期 ----
    START = "▶"            # 开始
    END = "■"              # 结束
    DOT = "●"              # 步骤标记
    DOT_OUTLINE = "○"      # 未完成步骤

    # ---- 对话方角色 ----
    USER = "👤"
    ASSISTANT = "🤖"
    SYSTEM = "⚙"

    # ---- 思考/运行状态 ----
    THINKING = "✦"         # LLM 思考中
    THINKING_DONE = "✧"
    LLM = "🧠"

    # ---- 工具调用 ----
    TOOL = "🔧"
    TOOL_RUNNING = "⟳"
    TOOL_OK = "✓"
    TOOL_FAIL = "✗"
    TOOL_WARN = "⚠"
    TOOL_SKIP = "⊘"

    # ---- 文件/执行 ----
    FILE_READ = "📖"
    FILE_WRITE = "📝"
    FILE_EDIT = "✏️"
    FILE_DELETE = "🗑"
    FOLDER = "📁"
    EXEC = "⚡"
    SEARCH = "🔍"
    WEB = "🌐"

    # ---- 任务/计划 ----
    PLAN = "📋"
    PLAN_DONE = "▶"
    TASK_PENDING = "⏳"
    TASK_IN_PROGRESS = "🔄"
    TASK_COMPLETED = "✅"
    TASK_DELETED = "🗑"

    # ---- 记忆/压缩 ----
    MEMORY = "🧠"
    MEMORY_RECALL = "💭"
    COMPACT = "📦"
    CHECKPOINT = "💾"

    # ---- 结果/产物 ----
    ARTIFACT = "📄"
    CREATED = "+"
    MODIFIED = "~"
    PROCESS = "⚙"

    # ---- 通信/状态 ----
    INFO = "ℹ"
    OK = "✓"
    FAIL = "✗"
    WARN = "⚠"
    HOURGLASS = "⏳"
    ABORT = "⛔"
    SPINNER_DOTS = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]

    # ---- 分区/层级 ----
    TREE_BRANCH = "├"
    TREE_LEAF = "└"
    TREE_CONT = "│"
    PROMPT_ARROW = "❯"


class STATUS_ICON:
    """按 error_category 映射图标（error 场景专用）"""
    INPUT = "📝"         # 参数错误
    NETWORK = "🌐"       # 网络/超时
    AUTH = "🔒"          # 认证权限
    NOT_FOUND = "❓"     # 资源不存在
    RATE_LIMIT = "⏱"    # 限流
    INTERNAL = "💥"      # 内部错误
