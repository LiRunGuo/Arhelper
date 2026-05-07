"""
RuntimeOverride — LLM 配置运行时覆盖

参考 OpenClaw state-dir 运行时配置：
- 持久化到 data/llm_state/runtime.json
- 支持 /llm set model=xxx, /llm set temp=0.5 等命令
- 覆盖 config.llm 默认值

使用：
    ov = get_runtime_override()
    ov.set("model", "gpt-4o")
    ov.save()

    # LLMProvider 初始化时：
    cfg = ov.apply_to(config.llm.model_dump())
"""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

from arh.core.logger import get_logger

logger = get_logger(__name__)


DEFAULT_OVERRIDE_PATH = "data/llm_state/runtime.json"


@dataclass
class RuntimeOverride:
    """运行时覆盖配置"""
    overrides: Dict[str, Any] = field(default_factory=dict)
    path: str = DEFAULT_OVERRIDE_PATH

    def load(self) -> None:
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self.overrides = data
                    logger.info(f"[RuntimeOverride] 载入: {data}")
            except Exception as e:
                logger.warning(f"[RuntimeOverride] 读取失败: {e}")

    def save(self) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.overrides, f, ensure_ascii=False, indent=2)

    def set(self, key: str, value: Any) -> None:
        # 简单类型转换
        if isinstance(value, str):
            v_lower = value.lower()
            if v_lower in ("true", "false"):
                value = v_lower == "true"
            else:
                # 尝试 int / float
                try:
                    if "." in value:
                        value = float(value)
                    else:
                        value = int(value)
                except ValueError:
                    pass
        self.overrides[key] = value

    def unset(self, key: str) -> None:
        self.overrides.pop(key, None)

    def get(self, key: str, default: Any = None) -> Any:
        return self.overrides.get(key, default)

    def show(self) -> str:
        if not self.overrides:
            return "(无运行时覆盖)"
        lines = []
        for k, v in sorted(self.overrides.items()):
            lines.append(f"  {k} = {v!r}")
        return "\n".join(lines)

    def apply_to(self, config_dict: Dict[str, Any]) -> Dict[str, Any]:
        """把 overrides 应用到 config dict，返回新 dict"""
        merged = dict(config_dict)
        for k, v in self.overrides.items():
            merged[k] = v
        return merged


_global_override: Optional[RuntimeOverride] = None


def get_runtime_override() -> RuntimeOverride:
    """获取全局 RuntimeOverride（懒加载）"""
    global _global_override
    if _global_override is None:
        _global_override = RuntimeOverride()
        _global_override.load()
    return _global_override
