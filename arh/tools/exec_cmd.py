"""
exec 工具 — 执行 shell 命令

参考 OpenClaw 的 exec 工具设计：
- 默认前台执行，在 yieldMs 毫秒内完成 → 返回完整输出
- 超过 yieldMs 未完成 → 自动背景化，返回 session_id 供后续 process 工具查询
- 显式 background=True → 立即背景化

安全：
- 命令通过 shell 执行（/bin/sh -c），用户需要对输入负责
- 可通过 ApprovalGate（Phase H）做危险命令拦截
- workdir 可选限定在 workspace 内（由 fs_policy 辅助）
"""

import asyncio
import time
from typing import Any, Dict, Optional

from arh.core.logger import get_logger
from arh.tools.base import BaseTool, ToolResult

logger = get_logger(__name__)

_DESC = (
    "执行 shell 命令（/bin/sh -c）。支持前台/后台模式。\n"
    "- 默认前台：在 yield_ms 毫秒内完成即返回完整 stdout+stderr 与 exit_code\n"
    "- 超时未完成：自动背景化，返回 session_id 供 process 工具后续查询/控制\n"
    "- background=true：立即背景化\n"
    "\n适用场景：跑测试 / 构建 / 训练脚本 / 文件处理 / git 操作等任何命令行任务。"
)


class ExecTool(BaseTool):
    concurrency_class = "exclusive"

    """执行 shell 命令"""

    @property
    def name(self) -> str:
        return "exec"

    def get_description(self, context=None) -> str:
        return _DESC

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "要执行的 shell 命令",
                },
                "workdir": {
                    "type": "string",
                    "description": "工作目录（可选，默认当前目录）",
                },
                "env": {
                    "type": "object",
                    "description": "环境变量字典（可选，与当前环境合并）",
                    "additionalProperties": {"type": "string"},
                },
                "yield_ms": {
                    "type": "integer",
                    "description": "前台执行等待时间（毫秒），默认 10000 (10 秒)。超时后自动背景化。",
                },
                "background": {
                    "type": "boolean",
                    "description": "是否立即以后台模式启动。默认 false。",
                },
                "timeout": {
                    "type": "integer",
                    "description": "总超时时间（秒，0=无限）。后台模式下仍会在超时后尝试终止进程。",
                },
            },
            "required": ["command"],
        }

    def is_read_only(self) -> bool:
        return False  # 命令可能修改文件/系统状态

    def requires_plan(self) -> bool:
        return True

    def get_timeout(self) -> float:
        # 工具自身的 asyncio.wait_for 外框超时（不含审批等待）
        # 实际命令超时由 yield_ms + timeout 参数控制
        # 设为 180s：超过需用 background=True 模式
        return 180.0

    def get_max_result_chars(self) -> int:
        return 12000  # 命令输出可能较长

    def get_display_summary(self) -> str:
        return "执行 shell 命令"

    async def execute(self, **kwargs) -> ToolResult:
        command = self._require_str(kwargs, "command", "命令")
        workdir = self._optional_str(kwargs, "workdir")
        env = kwargs.get("env") or {}
        yield_ms = self._optional_int(kwargs, "yield_ms", default=10000, min_val=0, max_val=600000)
        background = bool(kwargs.get("background", False))
        timeout_seconds = self._optional_int(kwargs, "timeout", default=0, min_val=0, max_val=7200)

        # env 必须是 {str: str}
        if env and not isinstance(env, dict):
            return ToolResult.input_error("env 必须是字典")
        env_str = {str(k): str(v) for k, v in env.items()} if env else None

        # NOTE: 审批（approval_gate.check_exec）已由 AgentLoop._execute_single 在
        # asyncio.wait_for 之外统一处理，这里不再重复询问。这样审批等待 y/N
        # 的时间不会计入 tool.get_timeout()。

        from arh.runtime.process_manager import process_manager
        try:
            session = await process_manager.spawn(
                command=command,
                workdir=workdir or None,
                env=env_str,
            )
        except Exception as e:
            logger.error(f"[exec] spawn 失败: {e}", exc_info=True)
            return ToolResult.internal_error(f"启动进程失败: {e}")

        logger.info(f"[exec] session={session.session_id} cmd={command[:80]!r} bg={background}")

        # 立即后台：返回 session_id
        if background:
            return ToolResult.ok(
                output=f"已在后台启动: session_id={session.session_id}\n命令: {command[:200]}",
                data={
                    "status": "running",
                    "session_id": session.session_id,
                    "command": command,
                    "mode": "background",
                },
            )

        # 前台：等待 yield_ms 或进程结束
        yield_seconds = yield_ms / 1000.0
        exited = await process_manager.wait_for_exit(session.session_id, timeout=yield_seconds)

        # 若超过 yield_ms 仍未结束 + 指定了总 timeout，继续等
        if not exited and timeout_seconds > 0:
            remaining = timeout_seconds - yield_seconds
            if remaining > 0:
                exited = await process_manager.wait_for_exit(session.session_id, timeout=remaining)
            if not exited:
                # 超过总超时：尝试 terminate
                await process_manager.kill(session.session_id, signal_name="TERM")
                await process_manager.wait_for_exit(session.session_id, timeout=2.0)
                # 仍未退出 → kill -9
                refreshed = process_manager.get(session.session_id)
                if refreshed and refreshed.is_running:
                    await process_manager.kill(session.session_id, signal_name="KILL")

        # 读取输出
        chunk = await process_manager.read_new_output(session.session_id, max_bytes=20000)
        output = chunk.get("output", "")
        still_running = chunk.get("is_running", False)
        exit_code = chunk.get("exit_code")

        if still_running:
            # 前台超时但 yield_ms 设计：返回已有输出 + session_id
            return ToolResult.ok(
                output=(
                    f"命令仍在运行（已超过 yield_ms={yield_ms}ms，自动背景化）。\n"
                    f"session_id={session.session_id}\n"
                    f"后续请用 process 工具（action=poll 或 log）查询进度。\n"
                    f"\n--- 已输出 ---\n{output}"
                ),
                data={
                    "status": "running",
                    "session_id": session.session_id,
                    "command": command,
                    "mode": "foreground_yielded",
                    "partial_output": output,
                },
            )

        # 已退出
        success = exit_code == 0
        header = (
            f"✓ 命令完成 exit_code={exit_code}"
            if success else
            f"✗ 命令失败 exit_code={exit_code}"
        )
        body = output if output else "(无输出)"
        return ToolResult.ok(
            output=f"{header}\nsession={session.session_id}\n\n--- 输出 ---\n{body}",
            data={
                "status": "exited",
                "session_id": session.session_id,
                "exit_code": exit_code,
                "command": command,
                "output": output,
                "success": success,
            },
        )
