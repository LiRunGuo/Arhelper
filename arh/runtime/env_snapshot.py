"""
EnvSnapshot — 启动时环境探测，注入 system prompt

参考 hermes-agent 的 terminal-setup skill 思路：
- 启动时自动跑 which python3/pip、检测常用 ML 包是否可用、git 状态等
- 结果写到 data/env_snapshot.json 持久化
- system_prompt 中注入 [环境信息] 块，避免 LLM 不知道用哪个解释器、哪些包能用

收益（实测对比 ML 实验日志）：
- 之前：LLM 浪费 5 个 turn 去试不同 python 路径
- 之后：第 1 轮就用对的 Python，免试错
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


# 探测时关心的常用包（按优先级）
_DEFAULT_PACKAGES_TO_CHECK = [
    "numpy", "pandas", "scikit-learn", "scipy",
    "torch", "tensorflow",
    "matplotlib", "seaborn",
    "requests", "httpx",
    "pyyaml", "rich", "prompt_toolkit",
    "transformers", "datasets",
]


@dataclass
class EnvSnapshot:
    """环境探测快照"""
    cwd: str = ""
    user: str = ""
    hostname: str = ""
    os_info: str = ""

    # Python 解释器
    python_executable: str = ""           # sys.executable —— 当前 ARH 跑在哪
    python_version: str = ""
    pip_executable: str = ""

    # 系统 PATH 中可用的 python
    python_alternatives: List[Dict[str, str]] = field(default_factory=list)
    # [{path, version}], 例：[{"path": "/usr/bin/python3", "version": "3.11.5"}]

    # 已安装包（针对 sys.executable）
    available_packages: List[Dict[str, str]] = field(default_factory=list)
    # [{name, version}]

    # git
    git_repo: bool = False
    git_branch: str = ""
    git_origin: str = ""

    # 时间戳
    probed_at: float = 0.0
    probe_duration_ms: int = 0

    def to_prompt_block(self) -> str:
        """渲染为 system prompt 注入块（≤30 行）"""
        pkg_str = ", ".join(
            f"{p['name']}={p.get('version', '?')}" for p in self.available_packages
        ) or "(已检测的包均未安装)"

        alt_lines = []
        for alt in self.python_alternatives:
            alt_lines.append(f"  - {alt['path']} ({alt.get('version', '?')})")
        alt_text = "\n".join(alt_lines) if alt_lines else "  (无其他)"

        git_line = (
            f"  - git: branch={self.git_branch} origin={self.git_origin}"
            if self.git_repo else "  - git: 当前目录非 git 仓库"
        )

        return f"""## 🖥️ 当前环境信息（启动时探测）

**优先使用以下 Python**，已经验证能 import 你需要的包：
- 推荐解释器：`{self.python_executable}` (Python {self.python_version})
- pip：`{self.pip_executable}`

**已安装的可用包**（无需 pip install）：
{pkg_str}

**其他可用的 Python 解释器**：
{alt_text}

**当前工作目录**：`{self.cwd}`
**主机/用户**：{self.hostname} / {self.user} ({self.os_info})
{git_line}

⚠ **重要**：调用 `exec` 运行 python 脚本时，**直接用上面"推荐解释器"的绝对路径**，不要试 `python` / `python3` 等裸命令——它们可能指向没装包的环境。
"""


def _run_capture(cmd: List[str], timeout: float = 5.0) -> str:
    """跑命令拿 stdout，失败返回空"""
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return (result.stdout or "").strip()
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return ""


def _detect_python_alternatives(current: str, max_n: int = 5) -> List[Dict[str, str]]:
    """探测 PATH 中其他可用 python"""
    candidates: List[str] = []
    seen = {os.path.realpath(current)}

    for name in ("python3", "python", "python3.11", "python3.10", "python3.12", "python3.9"):
        path = shutil.which(name)
        if path and os.path.realpath(path) not in seen:
            candidates.append(path)
            seen.add(os.path.realpath(path))
        if len(candidates) >= max_n:
            break

    # 也找 micromamba/conda
    for prefix in ("/mdr5/micromamba/bin", "/opt/conda/bin", os.path.expanduser("~/miniconda3/bin")):
        for name in ("python3", "python"):
            path = os.path.join(prefix, name)
            if os.path.exists(path) and os.path.realpath(path) not in seen:
                candidates.append(path)
                seen.add(os.path.realpath(path))
                if len(candidates) >= max_n:
                    break

    out: List[Dict[str, str]] = []
    for path in candidates[:max_n]:
        ver = _run_capture([path, "-c", "import sys; print(sys.version.split()[0])"])
        out.append({"path": path, "version": ver or "?"})
    return out


def _detect_packages(python_exe: str, packages: List[str]) -> List[Dict[str, str]]:
    """对给定 python 探测哪些包已安装"""
    if not python_exe or not os.path.exists(python_exe):
        return []
    # 一次性 import 所有 + 拿 version
    code = (
        "import importlib, importlib.metadata as m, json\n"
        f"pkgs = {packages!r}\n"
        "out = []\n"
        "for p in pkgs:\n"
        "    try:\n"
        "        # scikit-learn 的 import name 是 sklearn\n"
        "        import_name = 'sklearn' if p == 'scikit-learn' else p.replace('-', '_')\n"
        "        importlib.import_module(import_name)\n"
        "        try: ver = m.version(p)\n"
        "        except Exception: ver = '?'\n"
        "        out.append({'name': p, 'version': ver})\n"
        "    except Exception:\n"
        "        pass\n"
        "print(json.dumps(out))"
    )
    raw = _run_capture([python_exe, "-c", code], timeout=15)
    try:
        return json.loads(raw) if raw else []
    except json.JSONDecodeError:
        return []


def _detect_git() -> Dict[str, str]:
    """git 状态"""
    branch = _run_capture(["git", "rev-parse", "--abbrev-ref", "HEAD"], timeout=2)
    if not branch:
        return {"repo": False, "branch": "", "origin": ""}
    origin = _run_capture(["git", "config", "--get", "remote.origin.url"], timeout=2)
    return {
        "repo": True,
        "branch": branch,
        "origin": origin or "(未配置 origin)",
    }


def probe_environment(
    packages: Optional[List[str]] = None,
    cache_path: str = "",
    cache_ttl: float = 3600,  # 1 小时缓存
) -> EnvSnapshot:
    """探测当前环境，返回 EnvSnapshot

    若 cache 仍有效（< cache_ttl 秒），直接读缓存避免重复探测。
    """
    if not cache_path:
        try:
            from arh.core.paths import get_env_snapshot_path
            cache_path = str(get_env_snapshot_path())
        except Exception:
            cache_path = "data/env_snapshot.json"
    cache_p = Path(cache_path)
    # 尝试读缓存
    if cache_p.exists():
        try:
            mtime = cache_p.stat().st_mtime
            if time.time() - mtime < cache_ttl:
                data = json.loads(cache_p.read_text(encoding="utf-8"))
                snap = EnvSnapshot(**data)
                logger.info(f"[EnvSnapshot] 使用缓存（{int(time.time() - mtime)}s 前）")
                return snap
        except Exception as e:
            logger.debug(f"读缓存失败，重新探测: {e}")

    t0 = time.time()
    pkgs = packages or _DEFAULT_PACKAGES_TO_CHECK

    # 当前 ARH 跑在哪个 python
    py_exe = sys.executable
    py_ver = ".".join(map(str, sys.version_info[:3]))

    # 找 pip
    pip_exe = ""
    for cand in (
        os.path.join(os.path.dirname(py_exe), "pip"),
        os.path.join(os.path.dirname(py_exe), "pip3"),
    ):
        if os.path.exists(cand):
            pip_exe = cand
            break
    if not pip_exe:
        pip_exe = shutil.which("pip3") or shutil.which("pip") or ""

    # 主机信息
    try:
        hostname = os.uname().nodename
        os_info = f"{os.uname().sysname} {os.uname().release}"
    except Exception:
        hostname = "?"
        os_info = sys.platform

    snap = EnvSnapshot(
        cwd=os.getcwd(),
        user=os.environ.get("USER", os.environ.get("USERNAME", "?")),
        hostname=hostname,
        os_info=os_info,
        python_executable=py_exe,
        python_version=py_ver,
        pip_executable=pip_exe,
        python_alternatives=_detect_python_alternatives(py_exe),
        available_packages=_detect_packages(py_exe, pkgs),
    )

    git = _detect_git()
    snap.git_repo = git["repo"]
    snap.git_branch = git["branch"]
    snap.git_origin = git["origin"]

    snap.probed_at = time.time()
    snap.probe_duration_ms = int((time.time() - t0) * 1000)

    # 写缓存
    try:
        cache_p.parent.mkdir(parents=True, exist_ok=True)
        cache_p.write_text(
            json.dumps(asdict(snap), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as e:
        logger.debug(f"env_snapshot 缓存写入失败: {e}")

    logger.info(
        f"[EnvSnapshot] 探测完成: python={py_exe} "
        f"({len(snap.available_packages)} 包可用, "
        f"{len(snap.python_alternatives)} 个候选) "
        f"耗时 {snap.probe_duration_ms}ms"
    )
    return snap


# 全局缓存（避免每次 dispatch 都重读文件）
_global_snapshot: Optional[EnvSnapshot] = None


def get_snapshot() -> Optional[EnvSnapshot]:
    """获取全局 snapshot；若未初始化则懒探测"""
    global _global_snapshot
    if _global_snapshot is None:
        try:
            _global_snapshot = probe_environment()
        except Exception as e:
            logger.warning(f"环境探测失败: {e}")
            return None
    return _global_snapshot


def clear_snapshot() -> None:
    """清缓存（用于 /env probe 命令）"""
    global _global_snapshot
    _global_snapshot = None
