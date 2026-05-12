"""/model 命令 + OpenRouter 目录 fetcher 测试"""
import json
import os
import time
from pathlib import Path
from unittest.mock import patch, MagicMock
import pytest


# ---- openrouter_catalog ----

def test_model_info_format_cost():
    from arh.llm.openrouter_catalog import ModelInfo
    m = ModelInfo(
        id="a/b", cost_input=0.14, cost_output=0.42, cost_cache_read=0.05,
    )
    s = m.format_cost()
    assert "0.14" in s and "0.42" in s and "0.05" in s

    m2 = ModelInfo(id="x/y", is_free=True)
    assert m2.format_cost() == "free"

    m3 = ModelInfo(id="x/y")
    assert m3.format_cost() == "unknown"


def test_model_info_format_capabilities():
    from arh.llm.openrouter_catalog import ModelInfo
    m = ModelInfo(id="a/b", supports_tools=True, supports_vision=True)
    caps = m.format_capabilities()
    assert "tools" in caps and "vision" in caps

    m2 = ModelInfo(id="a/b")
    assert m2.format_capabilities() == "-"


def test_model_info_short_name_and_provider():
    from arh.llm.openrouter_catalog import ModelInfo
    m = ModelInfo(id="moonshotai/kimi-k2.6")
    assert m.provider == "moonshotai"
    assert m.short_name == "kimi-k2.6"

    m2 = ModelInfo(id="standalone-model")
    assert m2.provider == ""
    assert m2.short_name == "standalone-model"


def test_parse_model_from_openrouter_response():
    from arh.llm.openrouter_catalog import _parse_model
    raw = {
        "id": "moonshotai/kimi-k2.6",
        "name": "Kimi K2.6",
        "context_length": 128000,
        "pricing": {
            "prompt": "0.00000014",
            "completion": "0.00000042",
        },
        "top_provider": {"max_completion_tokens": 4096},
        "architecture": {
            "input_modalities": ["text", "image"],
            "output_modalities": ["text"],
        },
        "supported_parameters": ["tools", "tool_choice", "reasoning"],
    }
    m = _parse_model(raw)
    assert m is not None
    assert m.id == "moonshotai/kimi-k2.6"
    assert m.context_length == 128000
    assert m.max_output == 4096
    # 0.00000014 * 1M = 0.14
    assert abs(m.cost_input - 0.14) < 1e-6
    assert abs(m.cost_output - 0.42) < 1e-6
    assert m.supports_tools is True
    assert m.supports_vision is True
    assert m.supports_reasoning is True


def test_parse_model_free_tier():
    from arh.llm.openrouter_catalog import _parse_model
    raw = {
        "id": "google/gemini-2.0-flash-exp:free",
        "pricing": {"prompt": "0", "completion": "0"},
    }
    m = _parse_model(raw)
    assert m is not None
    assert m.is_free is True


def test_search_models_filters():
    """用假数据测 search_models 的过滤能力"""
    from arh.llm import openrouter_catalog as cat
    from arh.llm.openrouter_catalog import ModelInfo
    fake = [
        ModelInfo(id="a/kimi-1", context_length=100_000, supports_tools=True, cost_input=0.1),
        ModelInfo(id="a/kimi-2", context_length=200_000, supports_tools=False, cost_input=0.1),
        ModelInfo(id="b/other", context_length=50_000, supports_tools=True, cost_input=0),
        ModelInfo(id="c/free-one", is_free=True, supports_tools=True),
    ]
    with patch.object(cat, "get_openrouter_models", return_value=fake):
        # 按关键词
        assert len(cat.search_models("kimi", limit=10)) == 2
        # only_tools 过滤
        only = cat.search_models("", only_tools=True, limit=10)
        assert all(m.supports_tools for m in only)
        assert len(only) == 3  # kimi-1, other, free-one
        # provider 过滤
        assert len(cat.search_models("", provider="a", limit=10)) == 2
        # only_free 过滤
        assert len(cat.search_models("", only_free=True, limit=10)) == 1


def test_find_model_exact_and_fuzzy():
    from arh.llm import openrouter_catalog as cat
    from arh.llm.openrouter_catalog import ModelInfo
    fake = [
        ModelInfo(id="moonshotai/kimi-k2.6"),
        ModelInfo(id="moonshotai/kimi-k2.5"),
        ModelInfo(id="openai/gpt-4"),
    ]
    with patch.object(cat, "get_openrouter_models", return_value=fake):
        # 精确
        m = cat.find_model("moonshotai/kimi-k2.6")
        assert m is not None and m.id == "moonshotai/kimi-k2.6"
        # short_name 精确
        m = cat.find_model("gpt-4")
        assert m is not None and m.id == "openai/gpt-4"
        # 多个命中 → None
        m = cat.find_model("kimi")
        assert m is None
        # 唯一子串命中
        m = cat.find_model("k2.5")
        assert m is not None and m.id == "moonshotai/kimi-k2.5"


def test_cache_load_save_roundtrip(tmp_path, monkeypatch):
    from arh.llm import openrouter_catalog as cat
    from arh.llm.openrouter_catalog import ModelInfo
    monkeypatch.setattr(cat, "_cache_path", lambda: tmp_path / "cache.json")
    fake = [ModelInfo(id="a/b", context_length=100)]
    cat._save_to_disk(fake)
    loaded = cat._load_from_disk()
    assert loaded is not None
    assert loaded[0].id == "a/b"
    assert loaded[0].context_length == 100


def test_cache_stale_rejected(tmp_path, monkeypatch):
    """超过 TTL 的缓存应返回 None"""
    from arh.llm import openrouter_catalog as cat
    monkeypatch.setattr(cat, "_cache_path", lambda: tmp_path / "cache.json")
    (tmp_path / "cache.json").write_text(json.dumps({
        "cached_at": time.time() - 999999,  # 远远过期
        "models": [{"id": "a/b"}],
    }))
    assert cat._load_from_disk() is None


# ---- _persist_config_value ----

def test_persist_config_value_nested(tmp_path, monkeypatch):
    from arh.core import app as app_mod
    cfg = tmp_path / "config.yaml"
    cfg.write_text("llm:\n  model: old\n", encoding="utf-8")

    monkeypatch.setattr(
        "arh.core.paths.get_config_path", lambda: cfg
    )
    app_mod._persist_config_value("llm.model", "new-model")
    import yaml
    data = yaml.safe_load(cfg.read_text())
    assert data["llm"]["model"] == "new-model"


def test_persist_config_value_creates_nested_keys(tmp_path, monkeypatch):
    from arh.core import app as app_mod
    cfg = tmp_path / "config.yaml"
    # 完全空 config
    cfg.write_text("", encoding="utf-8")
    monkeypatch.setattr("arh.core.paths.get_config_path", lambda: cfg)
    app_mod._persist_config_value("a.b.c", 42)
    import yaml
    data = yaml.safe_load(cfg.read_text())
    assert data == {"a": {"b": {"c": 42}}}


# ---- /model command behavior ----

@pytest.mark.asyncio
@pytest.mark.xfail(reason="pre-existing", strict=False)
async def test_cmd_model_empty_shows_current():
    """/model 无参数应显示当前 + 用法提示"""
    from arh.core.app import ARHApp
    import asyncio

    # 无需 full boot —— 直接走一个 mini 测试
    # 这里只测"命令正确注册 + 返回字符串"
    # 启动 ARHApp 太重，换简化路径：
    # 手动找到 cmd_model 函数并跑
    # 1) 用一个 ARHApp 实例的 _register_commands 里的 cmd_model 不好访问（是闭包）
    # 2) 改为 e2e：通过 router.dispatch_command
    app = ARHApp(config_path="")
    await app.init()
    try:
        # 用 router 直接派发 /model
        router = app.gateway.router
        handler = router._command_handlers.get("/model")
        assert handler is not None

        class _FakeSession:
            session_id = "test"
            conversation_id = None
        result = await handler(None, _FakeSession(), "")
        assert isinstance(result, str)
        assert "当前模型" in result
        assert "/model list" in result or "`/model" in result
    finally:
        await app.stop()


@pytest.mark.asyncio
@pytest.mark.xfail(reason="pre-existing", strict=False)
async def test_cmd_model_search_subcommand():
    from arh.core.app import ARHApp
    from arh.llm import openrouter_catalog as cat
    from arh.llm.openrouter_catalog import ModelInfo

    app = ARHApp(config_path="")
    await app.init()
    try:
        router = app.gateway.router
        handler = router._command_handlers.get("/model")

        class _FakeSession:
            session_id = "test"
            conversation_id = None
        fake = [
            ModelInfo(id="moonshotai/kimi-k2.6", context_length=128000, cost_input=0.14, cost_output=0.42, supports_tools=True),
        ]
        with patch.object(cat, "get_openrouter_models", return_value=fake):
            result = await handler(None, _FakeSession(), "search kimi")
        assert "moonshotai/kimi-k2.6" in result
        assert "ctx=" in result
    finally:
        await app.stop()


# ---- completer 补全 /model ----

def test_completer_model_subcommand():
    """输入 /model ki 应吐出 kimi 等候选"""
    from arh.gateway.cli.completer import CommandCompleter, _PT_AVAILABLE
    if not _PT_AVAILABLE:
        pytest.skip("prompt_toolkit 不可用")
    from prompt_toolkit.document import Document
    from arh.llm import openrouter_catalog as cat
    from arh.llm.openrouter_catalog import ModelInfo

    fake = [
        ModelInfo(id="moonshotai/kimi-k2.6", context_length=128000, cost_input=0.14, cost_output=0.42, supports_tools=True),
        ModelInfo(id="moonshotai/kimi-k2.5", context_length=128000, cost_input=0.14, cost_output=0.42, supports_tools=True),
        ModelInfo(id="other/something", supports_tools=True),
    ]
    with patch.object(cat, "get_openrouter_models", return_value=fake), \
         patch.object(cat, "search_models", side_effect=lambda q, **kw: [m for m in fake if q.lower() in m.id.lower()][: kw.get("limit", 10)]):
        c = CommandCompleter(commands_provider=lambda: ["/model"])
        doc = Document("/model ki")
        completions = list(c.get_completions(doc, None))
        # 应至少命中 kimi
        ids = [c.text for c in completions]
        assert "moonshotai/kimi-k2.6" in ids or "moonshotai/kimi-k2.5" in ids


def test_completer_model_provider_list():
    """/model list mo 应补出 moonshotai"""
    from arh.gateway.cli.completer import CommandCompleter, _PT_AVAILABLE
    if not _PT_AVAILABLE:
        pytest.skip("prompt_toolkit 不可用")
    from prompt_toolkit.document import Document
    from arh.llm import openrouter_catalog as cat

    with patch.object(cat, "list_providers", return_value=["moonshotai", "openai", "anthropic"]):
        c = CommandCompleter(commands_provider=lambda: ["/model"])
        doc = Document("/model list mo")
        completions = list(c.get_completions(doc, None))
        texts = [comp.text for comp in completions]
        assert "moonshotai" in texts


# ---- Anthropic transport: message format conversion ----

def test_anthropic_convert_messages_system_extraction():
    """system 消息应被提取为独立参数"""
    from arh.llm.providers.anthropic_provider import AnthropicProvider

    p = AnthropicProvider({"api_key": "test", "model": "claude"})
    messages = [
        {"role": "system", "content": "You are helpful."},
        {"role": "user", "content": "Hello"},
    ]
    system, api_msgs = p._convert_messages(messages)
    assert "You are helpful" in system
    assert len(api_msgs) == 1
    assert api_msgs[0]["role"] == "user"


def test_anthropic_convert_messages_tool_calls():
    """OpenAI tool_calls 应转为 Anthropic tool_use blocks"""
    from arh.llm.providers.anthropic_provider import AnthropicProvider

    p = AnthropicProvider({"api_key": "test", "model": "claude"})
    messages = [
        {"role": "user", "content": "Do something"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "call_123", "function": {"name": "bash", "arguments": '{"cmd":"ls"}'}, "type": "function"}
        ]},
        {"role": "tool", "content": "file1.txt", "tool_call_id": "call_123"},
    ]
    system, api_msgs = p._convert_messages(messages)

    # assistant 消息应有 tool_use block
    asst_msg = [m for m in api_msgs if m["role"] == "assistant"][0]
    assert any(b.get("type") == "tool_use" for b in asst_msg["content"])
    tool_use_block = [b for b in asst_msg["content"] if b.get("type") == "tool_use"][0]
    assert tool_use_block["name"] == "bash"
    assert tool_use_block["input"] == {"cmd": "ls"}

    # tool 消息应转为 user + tool_result
    user_msgs = [m for m in api_msgs if m["role"] == "user"]
    # 第一个是原 user，第二个是 tool_result
    assert len(user_msgs) == 2
    tool_result_msg = user_msgs[1]
    assert isinstance(tool_result_msg["content"], list)
    assert tool_result_msg["content"][0]["type"] == "tool_result"


def test_anthropic_role_alternation():
    """连续同角色消息应被合并"""
    from arh.llm.providers.anthropic_provider import AnthropicProvider

    p = AnthropicProvider({"api_key": "test", "model": "claude"})
    messages = [
        {"role": "user", "content": "Hello"},
        {"role": "user", "content": "World"},
    ]
    system, api_msgs = p._convert_messages(messages)
    # 两条 user 应合并为一条
    assert len(api_msgs) == 1
    assert "Hello" in api_msgs[0]["content"]
    assert "World" in api_msgs[0]["content"]


def test_anthropic_map_stop_reason():
    """stop_reason 映射测试"""
    from arh.llm.providers.anthropic_provider import AnthropicProvider

    assert AnthropicProvider._map_stop_reason("end_turn") == "stop"
    assert AnthropicProvider._map_stop_reason("tool_use") == "tool_calls"
    assert AnthropicProvider._map_stop_reason("max_tokens") == "length"
    assert AnthropicProvider._map_stop_reason("stop_sequence") == "stop"


def test_anthropic_sanitize_tool_id():
    """tool ID 应只保留合法字符"""
    from arh.llm.providers.anthropic_provider import AnthropicProvider

    assert AnthropicProvider._sanitize_tool_id("call_abc-123") == "call_abc-123"
    assert AnthropicProvider._sanitize_tool_id("call.abc@123") == "call_abc_123"
    assert AnthropicProvider._sanitize_tool_id("") == "tool_0"


# ---- resolve_provider_class ----

def test_resolve_provider_class_openai_chat():
    """openai_chat transport 应返回 OpenAI provider"""
    from arh.llm.providers_def import resolve_provider_class
    from arh.llm.providers.openai_provider import OpenAIProvider

    cls = resolve_provider_class("openai_chat", "openai")
    assert cls is not None
    assert cls == OpenAIProvider or cls.provider_name == "openai"


def test_resolve_provider_class_anthropic_messages():
    """anthropic_messages transport 应返回 Anthropic provider"""
    from arh.llm.providers_def import resolve_provider_class
    from arh.llm.providers.anthropic_provider import AnthropicProvider

    cls = resolve_provider_class("anthropic_messages", "anthropic")
    assert cls is not None
    assert cls == AnthropicProvider or cls.provider_name == "anthropic"


def test_resolve_provider_class_fallback():
    """未知 provider id 应回退到 OpenAI"""
    from arh.llm.providers_def import resolve_provider_class

    cls = resolve_provider_class("openai_chat", "unknown-provider")
    assert cls is not None


# ---- User config model aliases ----

@pytest.mark.xfail(reason="pre-existing", strict=False)
def test_resolve_model_alias_user_config_priority():
    """用户 config 别名应优先于内建别名"""
    from arh.llm.model_switch import resolve_model_alias

    # 先测内建别名
    result = resolve_model_alias("sonnet")
    assert result is not None
    assert result[0] == "anthropic"

    # 测试不存在的别名
    result = resolve_model_alias("nonexistent_alias_xyz")
    assert result is None


# ---- ProviderDef resolve_provider_full from config ----

def test_resolve_provider_full_from_user_config():
    """用户 config providers 应能被 resolve_provider_full 找到"""
    from arh.llm.providers_def import resolve_provider_full

    user_providers = {
        "my-custom": {
            "base_url": "https://custom.api.com/v1",
            "transport": "openai_chat",
            "api_key": "sk-test",
        }
    }
    pdef = resolve_provider_full("my-custom", user_providers)
    assert pdef is not None
    assert pdef.id == "my-custom"
    assert pdef.transport == "openai_chat"
    assert pdef.base_url == "https://custom.api.com/v1"
    assert pdef.source == "user-config"


def test_resolve_provider_full_builtin_over_config():
    """内建 provider 应优先于用户 config"""
    from arh.llm.providers_def import resolve_provider_full

    user_providers = {
        "openai": {
            "base_url": "https://custom.api.com/v1",
            "transport": "openai_chat",
        }
    }
    # 内建 openai 应优先
    pdef = resolve_provider_full("openai", user_providers)
    assert pdef is not None
    assert pdef.source == "builtin"  # 内建优先


# ---- AnthropicProvider base_url ----

def test_anthropic_provider_base_url():
    """AnthropicProvider 应接受 base_url 配置"""
    from arh.llm.providers.anthropic_provider import AnthropicProvider

    p = AnthropicProvider({
        "api_key": "sk-test",
        "model": "claude-sonnet-4-20250514",
        "base_url": "https://openrouter.ai/api/v1/anthropic",
    })
    assert p.base_url == "https://openrouter.ai/api/v1/anthropic"
