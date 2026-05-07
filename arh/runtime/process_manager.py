"""
进程管理器 — 后台 session 存储

参考 OpenClaw 的 bash-tools.exec/process 设计：
- exec 工具在命令超过 yieldMs 秒未结束时自动"背景化"，返回 session_id
- LLM 后续通过 process 工具（poll/log/write/kill）与 session 交互

设计简化：
- 使用 asyncio.subprocess，Linux/macOS 优先（Windows 未测试）
- 输出缓冲在内存，限制最大字符数（防爆内存）
- 自动清理：session 结束后保留 N 分钟以便 poll，然后垃圾回收
"""

import asyncio
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


# 每个 session 的输出缓冲上限（字符）
MAX_OUTPUT_CHARS = 200_000
# session 完成后保留多久（秒）
RETAIN_AFTER_EXIT_SECONDS = 1800  # 30 分钟


@dataclass
class ProcessSession:
    """后台进程 session"""
    session_id: str
    command: str
    workdir: str = ""
    process: Optional[asyncio.subprocess.Process] = None
    started_at: float = 0.0
    exited_at: Optional[float] = None
    exit_code: Optional[int] = None
    output_buffer: str = ""  # stdout + stderr 合并
    output_offset: int = 0   # 已返回给 LLM 的字节偏移
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _drain_task: Optional[asyncio.Task] = None
    _stdin_closed: bool = False

    @property
    def is_running(self) -> bool:
        return self.exited_at is None

    @property
    def duration(self) -> float:
        end = self.exited_at or time.time()
        return end - self.started_at

    def snapshot(self) -> Dict[str, any]:
        return {
            "session_id": self.session_id,
            "command": self.command[:200],
            "workdir": self.workdir,
            "status": "running" if self.is_running else "exited",
            "exit_code": self.exit_code,
            "duration_seconds": round(self.duration, 2),
            "output_size": len(self.output_buffer),
        }


class ProcessManager:
    """后台进程管理器

    提供：
    - spawn(): 启动一个进程，返回 session
    - get(): 按 session_id 查找
    - read_new_output(): 读取自上次读取以来的新输出
    - write_stdin(): 向进程写入
    - kill(): 终止进程
    - list(): 列出所有 sessions
    - gc(): 清理过期 session
    """

    def __init__(self):
        self._sessions: Dict[str, ProcessSession] = {}

    # ---- 生命周期 ----

    async def spawn(
        self,
        command: str,
        workdir: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> ProcessSession:
        """启动一个后台 shell 进程

        Args:
            command: shell 命令（通过 /bin/sh -c 执行）
            workdir: 工作目录
            env: 环境变量字典（会与当前环境合并）

        Returns:
            ProcessSession（process 字段为已创建的 subprocess）
        """
        session_id = f"proc-{uuid.uuid4().hex[:8]}"

        # 环境变量合并
        full_env = dict(os.environ)
        if env:
            full_env.update(env)

        # 工作目录
        cwd = workdir if workdir and os.path.isdir(workdir) else None

        proc = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,  # stderr 合并到 stdout
            stdin=asyncio.subprocess.PIPE,
            cwd=cwd,
            env=full_env,
        )

        session = ProcessSession(
            session_id=session_id,
            command=command,
            workdir=cwd or os.getcwd(),
            process=proc,
            started_at=time.time(),
        )

        # 启动后台 drain 协程：持续读取 stdout 到缓冲区
        session._drain_task = asyncio.create_task(self._drain_output(session))

        self._sessions[session_id] = session
        logger.info(f"[ProcessManager] spawn {session_id}: {command[:100]}")
        return session

    async def _drain_output(self, session: ProcessSession) -> None:
        """后台协程：持续读取 process.stdout 到 session.output_buffer"""
        proc = session.process
        if proc is None or proc.stdout is None:
            return

        try:
            while True:
                chunk = await proc.stdout.read(4096)
                if not chunk:
                    break
                text = chunk.decode("utf-8", errors="replace")
                async with session._lock:
                    session.output_buffer += text
                    # 防爆内存：超过上限时从头截断
                    if len(session.output_buffer) > MAX_OUTPUT_CHARS:
                        overflow = len(session.output_buffer) - MAX_OUTPUT_CHARS
                        session.output_buffer = session.output_buffer[overflow:]
                        # 同步调整 offset（避免返回已截断的数据）
                        session.output_offset = max(0, session.output_offset - overflow)
        except Exception as e:
            logger.debug(f"[ProcessManager] drain 异常 {session.session_id}: {e}")

        # 等 process 退出
        try:
            await proc.wait()
        except Exception:
            pass
        session.exited_at = time.time()
        session.exit_code = proc.returncode
        logger.info(
            f"[ProcessManager] {session.session_id} 退出 "
            f"code={session.exit_code} duration={session.duration:.1f}s"
        )

    # ---- 查询/操作 ----

    def get(self, session_id: str) -> Optional[ProcessSession]:
        return self._sessions.get(session_id)

    def list(self) -> List[Dict[str, any]]:
        """列出所有 sessions 的快照（按启动时间倒序）"""
        sessions = sorted(
            self._sessions.values(),
            key=lambda s: s.started_at,
            reverse=True,
        )
        return [s.snapshot() for s in sessions]

    async def read_new_output(
        self,
        session_id: str,
        max_bytes: int = 8000,
        wait_timeout: float = 0.0,
    ) -> Dict[str, any]:
        """读取 session 自上次读取后的新输出

        Args:
            session_id: session id
            max_bytes: 最多返回字符数
            wait_timeout: 若当前无新输出，等待最多这么多秒（支持阻塞式 poll）

        Returns:
            {
                "output": 新输出字符串,
                "is_running": 是否还在运行,
                "exit_code": 若已退出则为 int,
                "offset": 当前累计 offset,
            }
        """
        session = self._sessions.get(session_id)
        if session is None:
            return {"error": f"session {session_id} 不存在"}

        # 支持 wait: 等待新输出或进程退出
        if wait_timeout > 0:
            deadline = time.time() + wait_timeout
            while time.time() < deadline:
                async with session._lock:
                    has_new = len(session.output_buffer) > session.output_offset
                if has_new or not session.is_running:
                    break
                await asyncio.sleep(0.2)

        async with session._lock:
            available = session.output_buffer[session.output_offset:]
            chunk = available[:max_bytes]
            session.output_offset += len(chunk)
            truncated = len(available) > len(chunk)

        return {
            "output": chunk,
            "is_running": session.is_running,
            "exit_code": session.exit_code,
            "offset": session.output_offset,
            "truncated": truncated,
        }

    async def write_stdin(
        self,
        session_id: str,
        data: str,
        close_after: bool = False,
    ) -> Dict[str, any]:
        """向 session 的 stdin 写入数据"""
        session = self._sessions.get(session_id)
        if session is None:
            return {"error": f"session {session_id} 不存在"}
        if not session.is_running:
            return {"error": "session 已退出，无法写入"}
        if session._stdin_closed:
            return {"error": "stdin 已关闭"}
        if session.process is None or session.process.stdin is None:
            return {"error": "stdin 不可用"}

        try:
            session.process.stdin.write(data.encode("utf-8"))
            await session.process.stdin.drain()
            if close_after:
                session.process.stdin.close()
                session._stdin_closed = True
            return {"ok": True, "written": len(data)}
        except Exception as e:
            return {"error": str(e)}

    async def kill(self, session_id: str, signal_name: str = "TERM") -> Dict[str, any]:
        """终止 session 进程"""
        session = self._sessions.get(session_id)
        if session is None:
            return {"error": f"session {session_id} 不存在"}
        if not session.is_running:
            return {"ok": True, "note": "session 已退出"}
        if session.process is None:
            return {"error": "process 不可用"}

        try:
            if signal_name.upper() in ("KILL", "SIGKILL"):
                session.process.kill()
            else:
                session.process.terminate()
            return {"ok": True, "signal": signal_name}
        except ProcessLookupError:
            return {"ok": True, "note": "process 已不存在"}
        except Exception as e:
            return {"error": str(e)}

    async def wait_for_exit(self, session_id: str, timeout: float) -> bool:
        """等待 session 退出，超时返回 False"""
        session = self._sessions.get(session_id)
        if session is None:
            return False
        if not session.is_running:
            return True
        try:
            await asyncio.wait_for(session.process.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False

    # ---- 清理 ----

    def gc(self) -> int:
        """清理已退出超过 RETAIN_AFTER_EXIT_SECONDS 的 session"""
        now = time.time()
        to_remove = [
            sid for sid, s in self._sessions.items()
            if s.exited_at is not None and now - s.exited_at > RETAIN_AFTER_EXIT_SECONDS
        ]
        for sid in to_remove:
            self._sessions.pop(sid, None)
        if to_remove:
            logger.info(f"[ProcessManager] gc 清理 {len(to_remove)} 个 session")
        return len(to_remove)

    async def shutdown(self) -> None:
        """关闭所有 session（应用停止时调用）"""
        logger.info(f"[ProcessManager] 关闭 {len(self._sessions)} 个 session")
        for sid, session in list(self._sessions.items()):
            if session.is_running and session.process:
                try:
                    session.process.terminate()
                    await asyncio.wait_for(session.process.wait(), timeout=3.0)
                except asyncio.TimeoutError:
                    try:
                        session.process.kill()
                    except Exception:
                        pass
                except Exception:
                    pass


# 全局实例
process_manager = ProcessManager()
