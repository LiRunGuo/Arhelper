"""
MessageChain 消息链system

参考 AstrBot 's MessageChain 设计，将消息split为多个component，
support纯文本、图片、@提及、回复、语音、file等多种消息class型。

核心设计：
- BaseMessageComponent: 消息component基class
- Plain / Image / At / Reply / Record / File: 具体component
- MessageChain: 消息链容器，support链式构建and文本提取
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class BaseMessageComponent:
    """消息component基class"""

    type: str = "base"

    def to_dict(self) -> Dict[str, Any]:
        """序column化为dict"""
        result = {"type": self.type}
        for k, v in self.__dict__.items():
            if k != "type":
                result[k] = v
        return result


@dataclass
class Plain(BaseMessageComponent):
    """纯文本component"""

    type: str = "plain"
    text: str = ""

    def __post_init__(self):
        if not self.text:
            raise ValueError("Plain component's text not能为None")


@dataclass
class Image(BaseMessageComponent):
    """图片component"""

    type: str = "image"
    url: str = ""
    path: str = ""


@dataclass
class At(BaseMessageComponent):
    """@提及component"""

    type: str = "at"
    user_id: str = ""
    name: str = ""


@dataclass
class Reply(BaseMessageComponent):
    """回复component"""

    type: str = "reply"
    message_id: str = ""
    sender_id: str = ""


@dataclass
class Record(BaseMessageComponent):
    """语音component"""

    type: str = "record"
    url: str = ""
    text: str = ""


@dataclass
class File(BaseMessageComponent):
    """filecomponent"""

    type: str = "file"
    url: str = ""
    name: str = ""


# componentclass型注册table（用于反序column化）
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

    将一条消息拆解为多个component's序column，support富文本table示and链式构建。

    用法：
        chain = MessageChain()
        chain.add_plain("你好").add_at("user123").add_plain("，请查看")
        text = chain.to_plain_text()  # "你好 @user123，请查看"
    """

    def __init__(self, components: Optional[List[BaseMessageComponent]] = None):
        self.components: List[BaseMessageComponent] = components or []

    def add_plain(self, text: str) -> "MessageChain":
        """add纯文本component"""
        self.components.append(Plain(text=text))
        return self

    def add_image(self, url: str, path: str = "") -> "MessageChain":
        """add图片component"""
        self.components.append(Image(url=url, path=path))
        return self

    def add_at(self, user_id: str, name: str = "") -> "MessageChain":
        """add@提及component"""
        self.components.append(At(user_id=user_id, name=name))
        return self

    def add_reply(self, message_id: str, sender_id: str = "") -> "MessageChain":
        """add回复component"""
        self.components.append(Reply(message_id=message_id, sender_id=sender_id))
        return self

    def add_record(self, url: str, text: str = "") -> "MessageChain":
        """add语音component"""
        self.components.append(Record(url=url, text=text))
        return self

    def add_file(self, url: str, name: str = "") -> "MessageChain":
        """addfilecomponent"""
        self.components.append(File(url=url, name=name))
        return self

    def add_component(self, component: BaseMessageComponent) -> "MessageChain":
        """add任意component"""
        self.components.append(component)
        return self

    def to_plain_text(self) -> str:
        """提cancel息链中's纯文本内容

        将 Plain component拼接，At componentformat化为 @name or @user_id，
        其他componentignore文本提取。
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
        """消息链isnot为None"""
        return len(self.components) == 0

    def has_component_type(self, comp_type: str) -> bool:
        """isnot包含指定class型'scomponent"""
        return any(c.type == comp_type for c in self.components)

    def get_components_by_type(self, comp_type: str) -> List[BaseMessageComponent]:
        """get指定class型's所有component"""
        return [c for c in self.components if c.type == comp_type]

    def get_first(self, comp_type: str) -> Optional[BaseMessageComponent]:
        """get指定class型's第一个component"""
        for c in self.components:
            if c.type == comp_type:
                return c
        return None

    def to_dict_list(self) -> List[Dict[str, Any]]:
        """序column化为dictcolumntable"""
        return [c.to_dict() for c in self.components]

    @classmethod
    def from_dict_list(cls, data: List[Dict[str, Any]]) -> "MessageChain":
        """fromdictcolumntable反序column化"""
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
        """from纯文本create消息链"""
        chain = cls()
        if text:
            chain.add_plain(text)
        return chain

    def __len__(self) -> int:
        return len(self.components)

    def __repr__(self) -> str:
        return f"MessageChain({self.components!r})"
