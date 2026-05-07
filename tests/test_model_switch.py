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
