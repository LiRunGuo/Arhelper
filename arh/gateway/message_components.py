"""
MessageChain 消息链系统

参考 AstrBot 的 MessageChain 设计，将消息拆分为多个组件，
支持纯文本、图片、@提及、回复、语音、文件等多种消息类型。

核心设计：
- BaseMessageComponent: 消息组件基类
- Plain / Image / At / Reply / Record / File: 具体组件
- MessageChain: 消息链容器，支持链式构建和文本提取
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class BaseMessageComponent:
    """消息组件基类"""

    type: str = "base"

    def to_dict(self) -> Dict[str, Any]:
        """序列化为字典"""
        result = {"type": self.type}
        for k, v in self.__dict__.items():
            if k != "type":
                result[k] = v
        return result


@dataclass
class Plain(BaseMessageComponent):
    """纯文本组件"""

    type: str = "plain"
    text: str = ""

    def __post_init__(self):
        if not self.text:
            raise ValueError("Plain 组件的 text 不能为空")


@dataclass
class Image(BaseMessageComponent):
    """图片组件"""

    type: str = "image"
    url: str = ""
    path: str = ""


@dataclass
class At(BaseMessageComponent):
    """@提及组件"""

    type: str = "at"
    user_id: str = ""
    name: str = ""


@dataclass
class Reply(BaseMessageComponent):
    """回复组件"""

    type: str = "reply"
    message_id: str = ""
    sender_id: str = ""


@dataclass
class Record(BaseMessageComponent):
    """语音组件"""

    type: str = "record"
    url: str = ""
    text: str = ""


@dataclass
class File(BaseMessageComponent):
    """文件组件"""

    type: str = "file"
    url: str = ""
    name: str = ""


# 组件类型注册表（用于反序列化）
_COMPONENT_TYPES = {
    "plain": Plain,
    "image": Image,
    "at": At,
    "reply": Reply,
    "record": Record,
    "file": File,
}


class MessageChain:
    """消息链

    将一条消息拆解为多个组件的序列，支持富文本表示和链式构建。

    用法：
        chain = MessageChain()
        chain.add_plain("你好").add_at("user123").add_plain("，请查看")
        text = chain.to_plain_text()  # "你好 @user123，请查看"
    """

    def __init__(self, components: Optional[List[BaseMessageComponent]] = None):
        self.components: List[BaseMessageComponent] = components or []

    def add_plain(self, text: str) -> "MessageChain":
        """添加纯文本组件"""
        self.components.append(Plain(text=text))
        return self

    def add_image(self, url: str, path: str = "") -> "MessageChain":
        """添加图片组件"""
        self.components.append(Image(url=url, path=path))
        return self

    def add_at(self, user_id: str, name: str = "") -> "MessageChain":
        """添加@提及组件"""
        self.components.append(At(user_id=user_id, name=name))
        return self

    def add_reply(self, message_id: str, sender_id: str = "") -> "MessageChain":
        """添加回复组件"""
        self.components.append(Reply(message_id=message_id, sender_id=sender_id))
        return self

    def add_record(self, url: str, text: str = "") -> "MessageChain":
        """添加语音组件"""
        self.components.append(Record(url=url, text=text))
        return self

    def add_file(self, url: str, name: str = "") -> "MessageChain":
        """添加文件组件"""
        self.components.append(File(url=url, name=name))
        return self

    def add_component(self, component: BaseMessageComponent) -> "MessageChain":
        """添加任意组件"""
        self.components.append(component)
        return self

    def to_plain_text(self) -> str:
        """提取消息链中的纯文本内容

        将 Plain 组件拼接，At 组件格式化为 @name 或 @user_id，
        其他组件忽略文本提取。
        """
        parts = []
        for comp in self.components:
            if isinstance(comp, Plain):
                parts.append(comp.text)
            elif isinstance(comp, At):
                mention = comp.name or comp.user_id
                if mention:
                    parts.append(f"@{mention}")
        return "".join(parts)

    def is_empty(self) -> bool:
        """消息链是否为空"""
        return len(self.components) == 0

    def has_component_type(self, comp_type: str) -> bool:
        """是否包含指定类型的组件"""
        return any(c.type == comp_type for c in self.components)

    def get_components_by_type(self, comp_type: str) -> List[BaseMessageComponent]:
        """获取指定类型的所有组件"""
        return [c for c in self.components if c.type == comp_type]

    def get_first(self, comp_type: str) -> Optional[BaseMessageComponent]:
        """获取指定类型的第一个组件"""
        for c in self.components:
            if c.type == comp_type:
                return c
        return None

    def to_dict_list(self) -> List[Dict[str, Any]]:
        """序列化为字典列表"""
        return [c.to_dict() for c in self.components]

    @classmethod
    def from_dict_list(cls, data: List[Dict[str, Any]]) -> "MessageChain":
        """从字典列表反序列化"""
        chain = cls()
        for item in data:
            comp_type = item.get("type", "")
            comp_cls = _COMPONENT_TYPES.get(comp_type)
            if comp_cls:
                kwargs = {k: v for k, v in item.items() if k != "type"}
                try:
                    chain.components.append(comp_cls(**kwargs))
                except (TypeError, ValueError):
                    pass
        return chain

    @classmethod
    def from_text(cls, text: str) -> "MessageChain":
        """从纯文本创建消息链"""
        chain = cls()
        if text:
            chain.add_plain(text)
        return chain

    def __len__(self) -> int:
        return len(self.components)

    def __repr__(self) -> str:
        return f"MessageChain({self.components!r})"
