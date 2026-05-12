"""
PromptCache — Prompt cache确定性辅助

参考 OpenClaw 's determinism（按字母序sort registry），
目标is让相同上下文 → 相同's system prompt 字节级 prefix，
触发 OpenAI/Anthropic 's自动 prefix cache，显著降低 token 费用。

策略：
1. tool schema 按 name 字母序sort
2. System prompt 分层固定顺序：Identity > Tools > Guidelines > (可变's Memory/Channel 放最后)
3. 同一 schema 's properties field也按字母序sort
"""

from typing import Any, Dict, List


def sort_tool_schemas(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """对tool schema columntable按 function name 字母序sort（稳定）

    注意：input_schema 内部's properties dictnotsort（JSON objectkey顺序可能影响 LLM row为）
    """
    def keyfn(schema):
        return schema.get("function", {}).get("name", "")
    return sorted(tools, key=keyfn)


def hash_prefix_segment(text: str) -> str:
    """return文本'shash摘要（用于debugcache命中）"""
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def build_deterministic_system_prompt(
    identity: str,
    tool_schemas: List[Dict[str, Any]],
    tool_guidelines: str,
    persona: str = "",
    memory: str = "",
    channel_hint: str = "",
    extra_sections: Dict[str, str] = None,
) -> str:
    """构建确定性 system prompt

    固定顺序：
    [Identity] [Tools 按 name sort] [Guidelines] [Persona] [Memory] [Channel] [Extra]

    前三段（Identity/Tools/Guidelines）完全稳定，可被 LLM prefix cache 命中。
    后面部分随 session 变化，not被cache也not影响。
    """
    parts = [identity]

    # Tools（sort后）
    if tool_schemas:
        sorted_tools = sort_tool_schemas(tool_schemas)
        tool_lines = []
        for tool in sorted_tools:
            func = tool.get("function", {})
            name = func.get("name", "")
            desc = func.get("description", "")
            if name and desc:
                short_desc = desc.split("\n")[0][:200]
                tool_lines.append(f"- {name}：{short_desc}")
        if tool_lines:
            parts.append("\n\n可用tool（按字母序）：\n" + "\n".join(tool_lines))
            parts.append("\n\n请按需使用tool，能直接回答则直接回答。")

    if tool_guidelines:
        parts.append(tool_guidelines)

    if persona:
        parts.append("\n\n" + persona.strip())

    if memory:
        parts.append("\n\n" + memory.strip())

    if channel_hint:
        parts.append(channel_hint)

    if extra_sections:
        for title, content in sorted(extra_sections.items()):
            parts.append(f"\n\n[{title}]\n{content}")

    return "".join(parts)
