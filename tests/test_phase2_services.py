"""Characterization tests for Phase 2: DB session / ProviderCache / ServiceContainer.

These tests pin down the new behaviors introduced by Phase 2 so future refactors
don't accidentally regress them.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest

# ---------------------------------------------------------------------------
# 1. DB session lifecycle (with-scope)
# ---------------------------------------------------------------------------


class _CountingSession:
    """Fake SQLAlchemy session that records lifecycle events."""

    def __init__(self):
        self.committed = 0
        self.rolled_back = 0
        self.closed = 0
        self.added: List[Any] = []
        self.merged: List[Any] = []

    def add(self, obj):
        self.added.append(obj)

    def merge(self, obj):
        self.merged.append(obj)
        return obj

    def commit(self):
        self.committed += 1

    def rollback(self):
        self.rolled_back += 1

    def close(self):
        self.closed += 1

    def query(self, *args, **kwargs):
        # Minimal query stub — used only for code paths that don't actually fetch
        class _Q:
            def filter(self, *a, **k):
                return self
            def order_by(self, *a, **k):
                return self
            def first(self):
                return None
            def all(self):
                return []
        return _Q()

    def expunge(self, *args, **kwargs):
        pass

    def expunge_all(self):
        pass

    def delete(self, obj):
        pass


class _FakeDB:
    """DatabaseManager stub that returns _CountingSession instances."""

    def __init__(self):
        self.sessions: List[_CountingSession] = []

    def get_session(self) -> _CountingSession:
        s = _CountingSession()
        self.sessions.append(s)
        return s


def test_conversation_manager_session_scope_closes():
    """ConversationManager._session_scope must close every session it opens."""
    from arh.data.conversation import ConversationManager

    db = _FakeDB()
    cm = ConversationManager(db_manager=db)

    # Drive a few public APIs that internally use _session_scope
    cm.new_conversation("test-session", title="t1")
    cm.list_conversations("test-session")
    cm._save_conversation(type("Stub", (), {"id": "x", "is_active": True})())

    assert len(db.sessions) >= 3, "expected at least 3 sessions opened"
    for s in db.sessions:
        assert s.closed == 1, f"every session must be closed exactly once, got {s.closed}"


def test_persona_manager_session_scope_closes():
    """PersonaManager._session_scope must close every session it opens."""
    from arh.interaction.persona import PersonaManager

    db = _FakeDB()
    pm = PersonaManager(db_manager=db)

    # Drive a few public APIs
    pm.list_all()
    pm.get("nonexistent-id")
    pm._ensure_default_personas()

    assert len(db.sessions) >= 3, "expected at least 3 sessions opened"
    for s in db.sessions:
        assert s.closed == 1, f"every session must be closed exactly once, got {s.closed}"


def test_session_scope_rolls_back_on_exception():
    """When the body raises, session.rollback() is called and session is still closed."""
    from arh.data.conversation import ConversationManager

    db = _FakeDB()
    cm = ConversationManager(db_manager=db)

    with pytest.raises(RuntimeError, match="boom"):
        with cm._session_scope() as session:
            assert session is not None
            raise RuntimeError("boom")

    assert len(db.sessions) == 1
    s = db.sessions[0]
    assert s.rolled_back == 1, "rollback must run on exception"
    assert s.closed == 1, "close must run even after exception"


def test_session_scope_yields_none_when_no_db():
    """No db_manager → yield None, no errors."""
    from arh.data.conversation import ConversationManager

    cm = ConversationManager(db_manager=None)
    with cm._session_scope() as session:
        assert session is None


# ---------------------------------------------------------------------------
# 2. ProviderCache: reuse + invalidate
# ---------------------------------------------------------------------------


class _FakeProvider:
    """Tracks construction count to verify caching."""

    construction_count = 0

    def __init__(self, config: Dict[str, Any]):
        type(self).construction_count += 1
        self.config = config


@pytest.fixture(autouse=True)
def _reset_provider_cache():
    """Clear provider cache between tests to avoid bleed."""
    from arh.llm.provider_cache import invalidate
    invalidate()
    _FakeProvider.construction_count = 0
    yield
    invalidate()


def test_provider_cache_reuses_instance_for_same_config():
    """Same (provider, model, base_url, api_key) returns same instance."""
    from arh.llm.provider_cache import get_or_build, cache_size

    cfg = {"model": "m1", "base_url": "https://x.test", "api_key": "k1"}

    p1 = get_or_build("fake", cfg, _FakeProvider)
    p2 = get_or_build("fake", cfg, _FakeProvider)
    p3 = get_or_build("fake", cfg, _FakeProvider)

    assert p1 is p2 is p3
    assert _FakeProvider.construction_count == 1
    assert cache_size() == 1


def test_provider_cache_separates_different_models():
    """Different model → different instance."""
    from arh.llm.provider_cache import get_or_build

    p_a = get_or_build("fake", {"model": "ma", "base_url": "u", "api_key": "k"}, _FakeProvider)
    p_b = get_or_build("fake", {"model": "mb", "base_url": "u", "api_key": "k"}, _FakeProvider)
    assert p_a is not p_b
    assert _FakeProvider.construction_count == 2


def test_provider_cache_separates_different_api_keys():
    """Different api_key → different instance (rotated key invalidates old client)."""
    from arh.llm.provider_cache import get_or_build

    p_a = get_or_build("fake", {"model": "m", "base_url": "u", "api_key": "k1"}, _FakeProvider)
    p_b = get_or_build("fake", {"model": "m", "base_url": "u", "api_key": "k2"}, _FakeProvider)
    assert p_a is not p_b


def test_provider_cache_invalidate_all():
    """invalidate() drops all entries."""
    from arh.llm.provider_cache import get_or_build, invalidate, cache_size

    get_or_build("fake", {"model": "m1", "api_key": "k", "base_url": ""}, _FakeProvider)
    get_or_build("fake", {"model": "m2", "api_key": "k", "base_url": ""}, _FakeProvider)
    assert cache_size() == 2

    dropped = invalidate()
    assert dropped == 2
    assert cache_size() == 0

    # Subsequent get rebuilds
    get_or_build("fake", {"model": "m1", "api_key": "k", "base_url": ""}, _FakeProvider)
    assert _FakeProvider.construction_count == 3


def test_provider_cache_invalidate_specific_provider():
    """invalidate(name) drops only that provider's entries."""
    from arh.llm.provider_cache import get_or_build, invalidate, cache_size

    get_or_build("fake-a", {"model": "m", "api_key": "k", "base_url": ""}, _FakeProvider)
    get_or_build("fake-b", {"model": "m", "api_key": "k", "base_url": ""}, _FakeProvider)
    assert cache_size() == 2

    dropped = invalidate("fake-a")
    assert dropped == 1
    assert cache_size() == 1


# ---------------------------------------------------------------------------
# 3. ServiceContainer
# ---------------------------------------------------------------------------


def test_container_register_factory_lazy():
    """register(factory) is lazy: not constructed until get()."""
    from arh.core.services import ServiceContainer

    construct_count = {"n": 0}

    def factory():
        construct_count["n"] += 1
        return {"hello": "world"}

    c = ServiceContainer()
    c.register("svc", factory)
    assert construct_count["n"] == 0  # lazy

    obj = c.get("svc")
    assert construct_count["n"] == 1
    assert obj == {"hello": "world"}

    obj2 = c.get("svc")
    assert obj is obj2
    assert construct_count["n"] == 1, "factory should run only once"


def test_container_register_instance_returns_same_object():
    """register_instance gives back the exact object."""
    from arh.core.services import ServiceContainer

    sentinel = object()
    c = ServiceContainer()
    c.register_instance("x", sentinel)
    assert c.get("x") is sentinel


def test_container_replace_swaps_instance():
    """replace() lets tests swap a service mid-flight."""
    from arh.core.services import ServiceContainer

    c = ServiceContainer()
    c.register_instance("svc", "original")
    old = c.replace("svc", "replacement")
    assert old == "original"
    assert c.get("svc") == "replacement"


def test_container_unknown_service_raises_keyerror():
    """get() unknown service raises with helpful message."""
    from arh.core.services import ServiceContainer

    c = ServiceContainer()
    c.register_instance("a", 1)
    c.register_instance("b", 2)

    with pytest.raises(KeyError, match="未注册"):
        c.get("c")


def test_container_reset_clears_cache_keeps_factory():
    """reset() drops cached instances; next get() runs factory again."""
    from arh.core.services import ServiceContainer

    construct_count = {"n": 0}

    def factory():
        construct_count["n"] += 1
        return object()

    c = ServiceContainer()
    c.register("svc", factory)
    obj1 = c.get("svc")
    c.reset()
    obj2 = c.get("svc")
    assert obj1 is not obj2, "after reset, factory should run again"
    assert construct_count["n"] == 2


def test_container_reset_all_clears_factories_too():
    """reset_all() removes both instances and factories."""
    from arh.core.services import ServiceContainer

    c = ServiceContainer()
    c.register_instance("a", 1)
    c.register("b", lambda: 2)
    assert c.has("a") and c.has("b")

    c.reset_all()
    assert not c.has("a")
    assert not c.has("b")
    with pytest.raises(KeyError):
        c.get("a")


def test_container_default_singletons_registered():
    """register_default_singletons populates expected service names."""
    from arh.core.services import ServiceContainer, register_default_singletons

    c = ServiceContainer()
    register_default_singletons(c)

    expected = {
        "conversation_manager", "memory_manager", "persona_manager",
        "context_manager", "skill_loader", "plugin_loader",
        "task_store", "checkpoint_store", "process_manager",
        "subagent_manager", "allow_rule_store",
        "tool_registry", "llm_registry", "provider_registry",
        "channel_registry",
    }
    actual = set(c.list_services().keys())
    missing = expected - actual
    assert not missing, f"register_default_singletons missed: {missing}"
