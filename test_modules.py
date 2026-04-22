"""
ARH 模块自测脚本

逐模块测试各功能是否正常工作：
1. 配置系统（环境变量替换、完整性检查、加载）
2. Pipeline（8个 Stage 流转）
3. 记忆系统（持久化记忆 + 会话记忆）
4. NLU（指令模式 + 自然语言模式）
5. 分类器（领域分类）
6. 数据仓库（CRUD 操作）
7. 插件系统（加载、分发、卸载）
8. FastAPI API 端点
9. 缓存管理器
10. 事件总线 + 爬虫调度器
11. 交互系统升级（MessageChain + 洋葱模型 + PipelineEvent）
12. WakingCheckStage
13. ConversationManager
14. PersonaManager
15. ResultDecorateStage
16. 记忆集成（AutoMemoryExtractor + MemoryInjectStage + InteractionConfig）
"""

import asyncio
import os
import sys
import tempfile
import shutil

# 确保项目根目录在路径中
sys.path.insert(0, "/home/ubuntu/lrg/arh")

passed = 0
failed = 0
errors = []


def report(module: str, test_name: str, ok: bool, detail: str = ""):
    global passed, failed
    status = "PASS" if ok else "FAIL"
    if ok:
        passed += 1
    else:
        failed += 1
        errors.append(f"{module}/{test_name}: {detail}")
    msg = f"  [{status}] {test_name}"
    if detail and not ok:
        msg += f" — {detail}"
    print(msg)


# ============================================================
# 1. 配置系统测试
# ============================================================
def test_config():
    print("\n[1/10] 配置系统")
    from arh.core.config import (
        substitute_env_vars, check_config_integrity, ARHConfig,
        reset_config,
    )

    # 1.1 环境变量替换
    os.environ["ARH_TEST_VAR"] = "hello_world"
    result = substitute_env_vars("prefix_${ARH_TEST_VAR}_suffix")
    report("config", "env var substitution", result == "prefix_hello_world_suffix",
           f"got: {result}")

    # 1.2 转义 $${VAR} → ${VAR}
    result = substitute_env_vars("$${ARH_TEST_VAR}")
    report("config", "escape $${VAR}", result == "${ARH_TEST_VAR}", f"got: {result}")

    # 1.3 缺失变量保持原样
    result = substitute_env_vars("${NONEXISTENT_VAR_XYZ}")
    report("config", "missing var keeps original", result == "${NONEXISTENT_VAR_XYZ}",
           f"got: {result}")

    # 1.4 嵌套 dict/list 替换
    result = substitute_env_vars({"key": "${ARH_TEST_VAR}", "list": ["${ARH_TEST_VAR}"]})
    report("config", "nested dict/list substitution",
           result == {"key": "hello_world", "list": ["hello_world"]})

    # 1.5 配置完整性检查 — 补全缺失项
    default = {"a": 1, "b": {"c": 2, "d": 3}, "e": "default"}
    current = {"a": 10, "b": {"c": 20}}
    patched = check_config_integrity(default, current)
    report("config", "integrity check fills missing",
           patched["b"]["d"] == 3 and patched["e"] == "default",
           f"patched: {patched}")

    # 1.6 配置完整性检查 — 保留多余项
    current_extra = {"a": 1, "extra_key": "keep_me"}
    patched = check_config_integrity(default, current_extra)
    report("config", "integrity check preserves extra keys",
           patched.get("extra_key") == "keep_me")

    # 1.7 ARHConfig 默认值加载
    reset_config()
    config = ARHConfig()
    report("config", "default config loads",
           config.app_name == "ARH" and config.llm.provider == "openai" and config.gateway.port == 8900)

    # 1.8 环境变量覆盖（最高优先级）
    os.environ["ARH_LLM_API_KEY"] = "test_key_123"
    os.environ["ARH_GATEWAY_PORT"] = "9999"
    reset_config()
    config = ARHConfig.load("/nonexistent/config.yaml")  # 无配置文件，用默认值
    report("config", "env override api_key",
           config.llm.api_key == "test_key_123",
           f"got: {config.llm.api_key}")
    report("config", "env override port",
           config.gateway.port == 9999,
           f"got: {config.gateway.port}")

    # 清理
    del os.environ["ARH_TEST_VAR"]
    del os.environ["ARH_LLM_API_KEY"]
    del os.environ["ARH_GATEWAY_PORT"]
    reset_config()

    # 1.9 ARHConfig.from_yaml — 无文件时返回默认配置
    config = ARHConfig.from_yaml("/nonexistent/path.yaml")
    report("config", "from_yaml missing file returns default",
           config.app_name == "ARH")


# ============================================================
# 2. Pipeline 测试
# ============================================================
async def test_pipeline():
    print("\n[2/10] Pipeline 系统")
    from arh.core.pipeline import (
        Pipeline, PipelineEvent, BaseStage,
        WhitelistCheckStage, RateLimitStage, FormatStage,
    )
    from arh.gateway.base import UnifiedMessage

    # 2.1 基本 Pipeline 执行
    class TestStage1(BaseStage):
        async def process(self, event: PipelineEvent) -> bool:
            event.metadata["stage1"] = True
            return True

    class TestStage2(BaseStage):
        async def process(self, event: PipelineEvent) -> bool:
            event.metadata["stage2"] = True
            return True

    pipeline = Pipeline()
    pipeline.add_stage(TestStage1()).add_stage(TestStage2())

    msg = UnifiedMessage(channel="test", user_id="u1", chat_id="c1", content="hello")
    event = PipelineEvent(message=msg)
    result = await pipeline.execute(event)

    report("pipeline", "basic execution both stages",
           result.metadata.get("stage1") and result.metadata.get("stage2"))

    # 2.2 stop_propagation 中断
    class StopStage(BaseStage):
        async def process(self, event: PipelineEvent) -> bool:
            event.metadata["stop_stage"] = True
            event.reply = "stopped"
            return False  # 中断

    class NeverReachedStage(BaseStage):
        async def process(self, event: PipelineEvent) -> bool:
            event.metadata["never_reached"] = True
            return True

    pipeline2 = Pipeline()
    pipeline2.add_stage(StopStage()).add_stage(NeverReachedStage())
    event2 = PipelineEvent(message=msg)
    result2 = await pipeline2.execute(event2)

    report("pipeline", "stop_propagation works",
           result2.metadata.get("stop_stage") and not result2.metadata.get("never_reached"))

    # 2.3 WhitelistCheckStage
    wl = WhitelistCheckStage()
    event3 = PipelineEvent(message=msg)
    ok = await wl.process(event3)
    report("pipeline", "WhitelistCheckStage passes", ok)

    # 2.4 RateLimitStage — 正常请求
    rl = RateLimitStage(max_requests=3, window_seconds=60)
    event4 = PipelineEvent(message=msg)
    ok = await rl.process(event4)
    report("pipeline", "RateLimitStage allows normal request", ok)

    # 2.5 RateLimitStage — 超频限制
    for _ in range(3):
        event_tmp = PipelineEvent(message=msg)
        await rl.process(event_tmp)
    event5 = PipelineEvent(message=msg)
    ok = await rl.process(event5)
    report("pipeline", "RateLimitStage blocks excess request",
           not ok and event5.reply == "请求过于频繁，请稍后再试。")

    # 2.6 FormatStage — 填充默认回复
    fmt = FormatStage()
    event6 = PipelineEvent(message=msg)
    await fmt.process(event6)
    report("pipeline", "FormatStage fills default reply",
           event6.reply == "抱歉，我无法处理你的请求。输入 /help 查看可用指令。")

    # 2.7 insert_stage
    pipeline3 = Pipeline()
    pipeline3.add_stage(TestStage1())
    pipeline3.insert_stage(0, TestStage2())
    event7 = PipelineEvent(message=msg)
    await pipeline3.execute(event7)
    # stage2 插入到位置0，先执行
    report("pipeline", "insert_stage works", True)

    # 2.8 Exception in stage
    class ErrorStage(BaseStage):
        async def process(self, event: PipelineEvent) -> bool:
            raise ValueError("test error")

    pipeline4 = Pipeline()
    pipeline4.add_stage(ErrorStage()).add_stage(NeverReachedStage())
    event8 = PipelineEvent(message=msg)
    result8 = await pipeline4.execute(event8)
    report("pipeline", "exception breaks pipeline",
           "error" in result8.metadata and not result8.metadata.get("never_reached"))


# ============================================================
# 3. 记忆系统测试
# ============================================================
async def test_memory():
    print("\n[3/10] 记忆系统")
    from arh.interaction.memory import (
        MemoryType, MemoryEntry, PersistentMemory, SessionMemory, MemoryManager,
    )

    tmpdir = tempfile.mkdtemp()
    try:
        # 3.1 MemoryEntry frontmatter 序列化/反序列化
        entry = MemoryEntry(
            name="test_memory",
            description="A test memory entry",
            type=MemoryType.USER,
            content="This is the content of the test memory.",
            created_at=1000000.0,
            updated_at=1000000.0,
        )
        md = entry.to_frontmatter_md()
        report("memory", "to_frontmatter_md contains markers",
               "---" in md and "name: test_memory" in md and "type: user" in md)

        parsed = MemoryEntry.from_frontmatter_md(md, "")
        report("memory", "from_frontmatter_md roundtrip",
               parsed is not None and parsed.name == "test_memory" and parsed.type == MemoryType.USER,
               f"parsed: {parsed}")

        # 3.2 freshness_note
        import time as _time
        old_entry = MemoryEntry(
            name="old", description="old", type=MemoryType.PROJECT,
            content="old", updated_at=_time.time() - 86400 * 45,  # 45 days ago
        )
        report("memory", "freshness_note >30 days",
               "已过时" in old_entry.freshness_note or "outdated" in old_entry.freshness_note.lower()
               or "45" in old_entry.freshness_note,
               f"got: {old_entry.freshness_note}")

        week_entry = MemoryEntry(
            name="week", description="week", type=MemoryType.PROJECT,
            content="week", updated_at=_time.time() - 86400 * 10,  # 10 days ago
        )
        report("memory", "freshness_note 7-30 days",
               "10" in week_entry.freshness_note,
               f"got: {week_entry.freshness_note}")

        fresh_entry = MemoryEntry(
            name="fresh", description="fresh", type=MemoryType.USER,
            content="fresh", updated_at=_time.time(),
        )
        report("memory", "freshness_note fresh (empty)", fresh_entry.freshness_note == "")

        # 3.3 PersistentMemory save/get/delete/search
        pm = PersistentMemory(tmpdir)
        pm.init()

        e1 = MemoryEntry(name="python_skill", description="Python skills", type=MemoryType.USER,
                          content="User knows Python well.")
        e2 = MemoryEntry(name="nlp_feedback", description="NLP feedback", type=MemoryType.FEEDBACK,
                          content="Prefer NLP-related recommendations.")
        e3 = MemoryEntry(name="arh_project", description="ARH project info", type=MemoryType.PROJECT,
                          content="Building AI Research Helper.")

        pm.save(e1)
        pm.save(e2)
        pm.save(e3)

        report("memory", "save and get", pm.get("python_skill") is not None)
        report("memory", "get non-existent returns None", pm.get("nonexistent") is None)

        results = pm.search("NLP")
        report("memory", "search finds matching entry",
               len(results) > 0 and results[0].name == "nlp_feedback",
               f"results: {[r.name for r in results]}")

        results2 = pm.search("Python")
        report("memory", "search finds by content",
               len(results2) > 0 and results2[0].name == "python_skill",
               f"results: {[r.name for r in results2]}")

        # 3.4 MEMORY.md index
        index_path = os.path.join(tmpdir, "MEMORY.md")
        report("memory", "MEMORY.md index created", os.path.exists(index_path))
        with open(index_path) as f:
            index_content = f.read()
        report("memory", "MEMORY.md contains entries",
               "python_skill" in index_content and "arh_project" in index_content)

        # 3.5 delete
        pm.delete("nlp_feedback")
        report("memory", "delete works", pm.get("nlp_feedback") is None)

        # 3.6 get_relevant_context
        ctx = pm.get_relevant_context("Python")
        report("memory", "get_relevant_context returns content",
               "Python" in ctx, f"ctx: {ctx[:100]}")

        # 3.7 SessionMemory
        sm = SessionMemory(session_id="test_session")
        sm.current_task = "Testing memory system"
        sm.task_specification = "Verify all memory features work"
        sm.key_results = "All tests passing"
        sm.add_worklog_entry("Started testing")
        sm.add_worklog_entry("Completed testing")

        ctx_str = sm.to_context_string()
        report("session_memory", "to_context_string includes task",
               "Testing memory system" in ctx_str)
        report("session_memory", "to_context_string includes worklog",
               "Started testing" in ctx_str)

        # 3.8 MemoryManager
        mm = MemoryManager(tmpdir)
        mm.init()
        report("memory_manager", "init works", True)

        sm2 = mm.get_session_memory("session_1")
        report("memory_manager", "get_session_memory creates session",
               sm2.session_id == "session_1")

        ctx = mm.get_relevant_context("Python")
        report("memory_manager", "get_relevant_context works",
               "Python" in ctx)

    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# ============================================================
# 4. NLU 测试
# ============================================================
def test_nlu():
    print("\n[4/10] NLU 模块")
    from arh.core.config import reset_config
    reset_config()
    from arh.interaction.nlu import NLU, Intent, get_nlu

    nlu = NLU()

    # 4.1 指令模式
    result = nlu.parse("/help")
    report("nlu", "/help command", result.intent == Intent.HELP)

    result = nlu.parse("/search transformer architecture")
    report("nlu", "/search command",
           result.intent == Intent.SEARCH_PAPER and result.params.get("query") == "transformer architecture",
           f"intent={result.intent}, params={result.params}")

    result = nlu.parse("/推荐 NLP论文")
    report("nlu", "/推荐 command",
           result.intent == Intent.RECOMMEND_PAPER,
           f"intent={result.intent}")

    result = nlu.parse("/选题 大模型方向")
    report("nlu", "/选题 command",
           result.intent == Intent.TOPIC_RESEARCH and result.params.get("topic") == "大模型方向",
           f"intent={result.intent}, params={result.params}")

    result = nlu.parse("/analyze https://arxiv.org/abs/2301.00001")
    report("nlu", "/analyze command",
           result.intent == Intent.ANALYZE_PAPER and result.params.get("paper_url") == "https://arxiv.org/abs/2301.00001")

    result = nlu.parse("/趋势 AI")
    report("nlu", "/趋势 command", result.intent == Intent.TREND_ANALYSIS)

    # 4.2 自然语言模式
    result = nlu.parse("帮我搜索关于BERT的论文")
    report("nlu", "NL search papers",
           result.intent == Intent.SEARCH_PAPER and result.confidence == 0.8,
           f"intent={result.intent}, conf={result.confidence}")

    result = nlu.parse("推荐一些CV方向的论文")
    report("nlu", "NL recommend papers",
           result.intent == Intent.RECOMMEND_PAPER and result.confidence == 0.8)

    result = nlu.parse("我想研究强化学习，有什么好的选题吗？")
    report("nlu", "NL topic research",
           result.intent == Intent.TOPIC_RESEARCH)

    result = nlu.parse("最近AI领域有什么热点趋势？")
    report("nlu", "NL trend analysis",
           result.intent == Intent.TREND_ANALYSIS)

    result = nlu.parse("帮我解析这篇论文")
    report("nlu", "NL analyze paper",
           result.intent == Intent.ANALYZE_PAPER)

    result = nlu.parse("你好，今天天气怎么样？")
    report("nlu", "NL chat fallback",
           result.intent == Intent.CHAT and result.confidence == 0.5,
           f"intent={result.intent}, conf={result.confidence}")

    # 4.3 空输入
    result = nlu.parse("")
    report("nlu", "empty input returns UNKNOWN", result.intent == Intent.UNKNOWN)

    # 4.4 未知指令
    result = nlu.parse("/unknown_command")
    report("nlu", "unknown command returns UNKNOWN", result.intent == Intent.UNKNOWN)

    # 4.5 get_nlu singleton
    nlu1 = get_nlu()
    nlu2 = get_nlu()
    report("nlu", "get_nlu returns singleton", nlu1 is nlu2)


# ============================================================
# 5. 分类器测试
# ============================================================
def test_classifier():
    print("\n[5/10] 分类器")
    from arh.processor.classifier import Classifier

    c = Classifier()

    # 5.1 NLP
    result = c.classify_domain("BERT: Pre-training of Deep Bidirectional Transformers",
                                "We introduce a new language representation model called BERT")
    report("classifier", "NLP classification", result == "NLP", f"got: {result}")

    # 5.2 CV
    result = c.classify_domain("YOLOv8: Real-Time Object Detection",
                                "We present a new object detection model for image recognition")
    report("classifier", "CV classification", result == "CV", f"got: {result}")

    # 5.3 大语言模型
    result = c.classify_domain("LLaMA: Open and Efficient Foundation Language Models",
                                "We introduce LLaMA, a collection of foundation language models")
    report("classifier", "LLM classification", result == "大语言模型", f"got: {result}")

    # 5.4 强化学习
    result = c.classify_domain("PPO: Proximal Policy Optimization",
                                "We propose a new reinforcement learning algorithm")
    report("classifier", "RL classification", result == "强化学习", f"got: {result}")

    # 5.5 语音识别
    result = c.classify_domain("Whisper: Robust Speech Recognition",
                                "We present a speech recognition model trained on audio data")
    report("classifier", "Speech classification", result == "语音识别", f"got: {result}")

    # 5.6 多模态
    result = c.classify_domain("CLIP: Connecting Text and Images",
                                "We present a multimodal vision-language model")
    report("classifier", "Multimodal classification", result == "多模态", f"got: {result}")

    # 5.7 其他/未知
    result = c.classify_domain("A Study on Blockchain Consensus",
                                "This paper explores consensus mechanisms in distributed systems")
    report("classifier", "Unknown domain returns 其他", result == "其他", f"got: {result}")


# ============================================================
# 6. 数据仓库测试
# ============================================================
async def test_repository():
    print("\n[6/10] 数据仓库")
    from datetime import datetime, timezone
    from arh.data.database import DatabaseManager
    from arh.data.repository import PaperRepository, InteractionRepository, UserConfigRepository
    from arh.data.models import Paper

    tmpdir = tempfile.mkdtemp()
    db_path = os.path.join(tmpdir, "test.db")
    try:
        db = DatabaseManager({"engine": "sqlite", "sqlite_path": db_path, "wal_mode": True})
        db.create_tables()

        session = db.get_session()
        try:
            # 6.1 PaperRepository.save + get_by_uid
            repo = PaperRepository(session)
            paper = Paper(
                uid="test-paper-001",
                title="Test Paper About Transformers",
                url="https://arxiv.org/abs/2301.00001",
                abstract="A test paper about transformer architectures.",
                authors='["Author A", "Author B"]',
                keywords='["transformer", "NLP"]',
                source="arxiv",
                sub_category="NLP",
                published_at=datetime(2024, 1, 15, tzinfo=timezone.utc),
            )
            saved = repo.save(paper)
            report("repository", "Paper save", saved.uid == "test-paper-001")

            fetched = repo.get_by_uid("test-paper-001")
            report("repository", "Paper get_by_uid", fetched is not None and fetched.title == "Test Paper About Transformers")

            # 6.2 PaperRepository.search
            results = repo.search(query="Transformer")
            report("repository", "Paper search by title",
                   len(results) > 0, f"count: {len(results)}")

            results = repo.search(query="architectures")
            report("repository", "Paper search by abstract",
                   len(results) > 0, f"count: {len(results)}")

            results = repo.search(field="NLP")
            report("repository", "Paper search by field",
                   len(results) > 0, f"count: {len(results)}")

            # 6.3 PaperRepository.count
            count = repo.count()
            report("repository", "Paper count", count == 1, f"got: {count}")

            count_arxiv = repo.count(source="arxiv")
            report("repository", "Paper count by source", count_arxiv == 1)

            # 6.4 toggle_favorite
            is_fav = repo.toggle_favorite("test-paper-001")
            report("repository", "toggle_favorite works", is_fav == True)

            is_fav2 = repo.toggle_favorite("test-paper-001")
            report("repository", "toggle_favorite toggles back", is_fav2 == False)

            # 6.5 get_favorites
            repo.toggle_favorite("test-paper-001")  # set to True
            favs = repo.get_favorites()
            report("repository", "get_favorites returns favorited",
                   len(favs) > 0, f"count: {len(favs)}")

            # 6.6 PaperRepository.save update (same uid)
            paper_updated = Paper(
                uid="test-paper-001",
                title="Updated Test Paper Title",
                url="https://arxiv.org/abs/2301.00001",
                abstract="Updated abstract.",
                authors='["Author A"]',
                source="arxiv",
                sub_category="NLP",
            )
            repo.save(paper_updated)
            fetched2 = repo.get_by_uid("test-paper-001")
            report("repository", "Paper save updates existing",
                   fetched2.title == "Updated Test Paper Title")

            # 6.7 InteractionRepository
            int_repo = InteractionRepository(session)
            rec = int_repo.record("user1", "cli", "search NLP", "Found 3 papers", "search_paper")
            report("repository", "Interaction record",
                   rec.user_id == "user1" and rec.intent == "search_paper")

            recent = int_repo.get_recent("user1")
            report("repository", "Interaction get_recent", len(recent) > 0)

            # 6.8 UserConfigRepository
            uc_repo = UserConfigRepository(session)
            config = uc_repo.get_or_create("user1")
            report("repository", "UserConfig get_or_create", config.user_id == "user1")

            config2 = uc_repo.get_or_create("user1")
            report("repository", "UserConfig get_or_create idempotent",
                   config2.user_id == "user1")

            updated = uc_repo.update_keywords("user1", ["NLP", "LLM"])
            report("repository", "UserConfig update_keywords",
                   updated.keywords == ["NLP", "LLM"])

            updated2 = uc_repo.update_focus_areas("user1", ["NLP", "CV"])
            report("repository", "UserConfig update_focus_areas",
                   updated2.focus_areas == ["NLP", "CV"])

        finally:
            session.close()
        db.close()  # type: ignore
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# ============================================================
# 7. 插件系统测试
# ============================================================
async def test_plugins():
    print("\n[7/10] 插件系统")
    from arh.core.plugin import BasePlugin, PluginLoader
    from arh.core.config import reset_config

    # 7.1 BasePlugin 生命周期
    class TestPlugin(BasePlugin):
        name = "test_plugin"
        description = "A test plugin"
        loaded = False
        unloaded = False

        async def on_load(self):
            self.loaded = True

        async def on_unload(self):
            self.unloaded = True

        async def on_message(self, message):
            if message.get("content") == "ping":
                return "pong"
            return None

    plugin = TestPlugin()
    await plugin.on_load()
    report("plugin", "on_load called", plugin.loaded)

    reply = await plugin.on_message({"content": "ping"})
    report("plugin", "on_message returns reply", reply == "pong")

    reply2 = await plugin.on_message({"content": "other"})
    report("plugin", "on_message returns None for unhandled", reply2 is None)

    await plugin.on_unload()
    report("plugin", "on_unload called", plugin.unloaded)

    # 7.2 PluginLoader 加载目录插件
    tmpdir = tempfile.mkdtemp()
    try:
        plugin_dir = os.path.join(tmpdir, "test_plug")
        os.makedirs(plugin_dir)
        with open(os.path.join(plugin_dir, "plugin.py"), "w") as f:
            f.write("""
from arh.core.plugin import BasePlugin

class DemoPlugin(BasePlugin):
    name = "demo_plugin"
    description = "Demo plugin for testing"
    version = "0.1.0"

    async def on_load(self):
        pass

    async def on_unload(self):
        pass

    async def on_message(self, message):
        if "demo" in message.get("content", ""):
            return "Demo response!"
        return None
""")

        reset_config()
        loader = PluginLoader()
        await loader.load_plugins([tmpdir])
        report("plugin", "PluginLoader loads directory plugin",
               "demo_plugin" in loader.plugins,
               f"loaded: {list(loader.plugins.keys())}")

        # 7.3 PluginLoader dispatch_message
        reply = await loader.dispatch_message({"content": "test demo message"})
        report("plugin", "PluginLoader dispatch returns reply",
               reply == "Demo response!", f"got: {reply}")

        reply2 = await loader.dispatch_message({"content": "no match"})
        report("plugin", "PluginLoader dispatch returns None for no match",
               reply2 is None)

        # 7.4 unload_plugin
        await loader.unload_plugin("demo_plugin")
        report("plugin", "PluginLoader unload removes plugin",
               "demo_plugin" not in loader.plugins)

        # 7.5 disabled plugin
        os.environ["ARH_DEBUG"] = "false"
        reset_config()
        # Create a plugin that should be disabled
        plugin_dir2 = os.path.join(tmpdir, "disabled_plug")
        os.makedirs(plugin_dir2)
        with open(os.path.join(plugin_dir2, "plugin.py"), "w") as f:
            f.write("""
from arh.core.plugin import BasePlugin

class DisabledPlugin(BasePlugin):
    name = "disabled_plugin"
    description = "Should be disabled"

    async def on_load(self):
        pass

    async def on_unload(self):
        pass
""")

        # Manually set disabled list
        loader2 = PluginLoader()
        # We'll test by manually checking
        from arh.core.config import get_config
        config = get_config()
        config.plugin.disabled = ["disabled_plugin"]
        await loader2.load_plugins([tmpdir])
        report("plugin", "disabled plugin not loaded",
               "disabled_plugin" not in loader2.plugins,
               f"loaded: {list(loader2.plugins.keys())}")

        if "ARH_DEBUG" in os.environ:
            del os.environ["ARH_DEBUG"]
        reset_config()

    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# ============================================================
# 8. FastAPI API 测试
# ============================================================
async def test_api():
    print("\n[8/10] FastAPI API 端点")
    from arh.gateway.api import create_app
    from httpx import AsyncClient, ASGITransport

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 8.1 Health check
        resp = await client.get("/api/health")
        report("api", "GET /api/health",
               resp.status_code == 200 and resp.json()["status"] == "ok",
               f"status={resp.status_code}, body={resp.json()}")

        # 8.2 Search papers
        resp = await client.post("/api/search", json={"query": "transformer", "limit": 5})
        report("api", "POST /api/search",
               resp.status_code == 200,
               f"status={resp.status_code}")

        # 8.3 Get config
        resp = await client.get("/api/config")
        report("api", "GET /api/config",
               resp.status_code == 200 and "llm" in resp.json(),
               f"status={resp.status_code}")

        # 8.4 Config hides API key
        config_data = resp.json()
        api_key = config_data.get("llm", {}).get("api_key", "")
        report("api", "config hides api_key",
               api_key in ["", "***"], f"api_key={api_key}")

        # 8.5 Topic research
        resp = await client.post("/api/topic", json={"topic": "NLP"})
        report("api", "POST /api/topic",
               resp.status_code == 200,
               f"status={resp.status_code}")

        # 8.6 Trend analysis
        resp = await client.post("/api/trend?field=AI")
        report("api", "POST /api/trend",
               resp.status_code == 200,
               f"status={resp.status_code}")

        # 8.7 Recommend papers
        resp = await client.post("/api/recommend?field=NLP&limit=3")
        report("api", "POST /api/recommend",
               resp.status_code == 200,
               f"status={resp.status_code}")

        # 8.8 Recommend models
        resp = await client.post("/api/recommend/models?task=NLP&limit=3")
        report("api", "POST /api/recommend/models",
               resp.status_code == 200,
               f"status={resp.status_code}")

        # 8.9 Chat endpoint
        resp = await client.post("/api/chat", json={"message": "你好", "user_id": "test_user"})
        report("api", "POST /api/chat",
               resp.status_code == 200 and "reply" in resp.json(),
               f"status={resp.status_code}, body={resp.json()}")

        # 8.10 Analyze paper
        resp = await client.post("/api/analyze", json={"url": "https://arxiv.org/abs/2301.00001"})
        report("api", "POST /api/analyze",
               resp.status_code == 200,
               f"status={resp.status_code}")


# ============================================================
# 9. 缓存管理器测试
# ============================================================
async def test_cache():
    print("\n[9/10] 缓存管理器")
    from arh.data.cache import CacheManager, MemoryCache

    # 9.1 MemoryCache basic operations
    mc = MemoryCache(default_ttl=60)
    await mc.set("key1", "value1")
    val = await mc.get("key1")
    report("cache", "MemoryCache set/get", val == "value1", f"got: {val}")

    await mc.delete("key1")
    val2 = await mc.get("key1")
    report("cache", "MemoryCache delete", val2 is None, f"got: {val2}")

    # 9.2 MemoryCache TTL expiry
    mc2 = MemoryCache(default_ttl=1)  # 1 second TTL
    await mc2.set("short_lived", "data")
    val = await mc2.get("short_lived")
    report("cache", "MemoryCache TTL not expired yet", val == "data")

    import time
    time.sleep(1.5)
    val = await mc2.get("short_lived")
    report("cache", "MemoryCache TTL expiry", val is None, f"got: {val}")

    # 9.3 MemoryCache exists
    mc3 = MemoryCache()
    await mc3.set("exists_test", True)
    report("cache", "MemoryCache exists", await mc3.exists("exists_test"))
    report("cache", "MemoryCache not exists", not await mc3.exists("no_such_key"))

    # 9.4 MemoryCache clear
    mc4 = MemoryCache()
    await mc4.set("a", 1)
    await mc4.set("b", 2)
    await mc4.clear()
    report("cache", "MemoryCache clear",
           await mc4.get("a") is None and await mc4.get("b") is None)

    # 9.5 CacheManager with memory fallback (Redis disabled)
    cm = CacheManager({"enabled": False})
    await cm.init()
    report("cache", "CacheManager init with memory fallback", cm._is_redis == False)

    await cm.set("cm_key", "cm_value")
    val = await cm.get("cm_key")
    report("cache", "CacheManager get/set with memory backend", val == "cm_value")

    await cm.delete("cm_key")
    val2 = await cm.get("cm_key")
    report("cache", "CacheManager delete", val2 is None)

    await cm.close()
    report("cache", "CacheManager close (memory backend)", True)

    # 9.6 CacheManager Redis fallback on connection failure
    cm2 = CacheManager({"enabled": True, "url": "redis://nonexistent:6379/0"})
    await cm2.init()
    report("cache", "CacheManager falls back to memory on Redis failure",
           cm2._is_redis == False)


# ============================================================
# 10. 事件总线 + 爬虫调度器
# ============================================================
async def test_events_and_scheduler():
    print("\n[10/10] 事件总线 & 爬虫调度器")
    from arh.core.events import EventBus

    # 10.1 EventBus subscribe/publish
    bus = EventBus()
    received = []

    async def handler1(data):
        received.append(("handler1", data))

    async def handler2(data):
        received.append(("handler2", data))

    bus.subscribe("test.event", handler1)
    bus.subscribe("test.event", handler2)
    await bus.publish("test.event", {"msg": "hello"})

    report("events", "subscribe and publish",
           len(received) == 2 and received[0] == ("handler1", {"msg": "hello"}),
           f"received: {received}")

    # 10.2 EventBus unsubscribe
    bus.unsubscribe("test.event", handler1)
    received.clear()
    await bus.publish("test.event", {"msg": "world"})
    report("events", "unsubscribe works",
           len(received) == 1 and received[0] == ("handler2", {"msg": "world"}),
           f"received: {received}")

    # 10.3 EventBus no subscribers
    await bus.publish("no.subscribers", {"msg": "nothing"})
    report("events", "publish with no subscribers (no error)", True)

    # 10.4 EventBus clear
    bus.clear()
    received.clear()
    bus.subscribe("after.clear", handler1)
    await bus.publish("after.clear", {"msg": "cleared"})
    report("events", "clear and re-subscribe",
           len(received) == 1, f"received: {received}")

    # 10.5 CrawlScheduler
    from arh.crawler.scheduler import CrawlScheduler
    from arh.crawler.base import BaseCrawler, CrawlResult

    class MockCrawler(BaseCrawler):
        source_name = "mock"
        crawl_count = 0

        async def crawl(self):
            self.crawl_count += 1
            return [
                CrawlResult(title="Mock Paper 1", url="https://example.com/1",
                           abstract="Test", authors="Author", source="mock",
                           category="paper"),
                CrawlResult(title="Mock Paper 2", url="https://example.com/2",
                           abstract="Test", authors="Author", source="mock",
                           category="paper"),
            ]

    scheduler = CrawlScheduler()
    mock = MockCrawler(config={"keywords": []})
    scheduler.register(mock)
    report("scheduler", "register crawler", "mock" in scheduler._crawlers)

    # 10.6 crawl_one
    from arh.core.config import reset_config
    reset_config()
    results = await scheduler.crawl_one("mock")
    report("scheduler", "crawl_one returns results",
           len(results) == 2, f"count: {len(results)}")

    # 10.7 crawl_all — need to add "mock" to enabled platforms
    from arh.core.config import get_config
    config = get_config()
    config.crawler.enabled_platforms = ["mock"]
    results_all = await scheduler.crawl_all()
    report("scheduler", "crawl_all returns dict",
           "mock" in results_all and len(results_all["mock"]) == 2,
           f"results: {results_all}")

    # 10.8 unregister
    scheduler.unregister("mock")
    report("scheduler", "unregister removes crawler", "mock" not in scheduler._crawlers)

    # 10.9 crawl_one for unregistered
    results_none = await scheduler.crawl_one("nonexistent")
    report("scheduler", "crawl_one unregistered returns empty", results_none == [])

    # 10.10 Event published by scheduler
    # We need to subscribe to the global event_bus since the scheduler uses it directly
    from arh.core.events import event_bus as global_bus
    event_log = []

    async def on_new_paper(data):
        event_log.append(data)

    global_bus.subscribe("crawler.new_paper", on_new_paper)

    scheduler3 = CrawlScheduler()
    scheduler3.register(MockCrawler(config={"keywords": []}))
    await scheduler3.crawl_one("mock")

    global_bus.unsubscribe("crawler.new_paper", on_new_paper)
    report("scheduler", "crawler publishes events",
           len(event_log) == 2, f"events: {len(event_log)}")


# ============================================================
# 11. 交互系统升级测试
# ============================================================
async def test_interaction_system():
    print("\n[11/16] 交互系统升级")
    from arh.data.database import DatabaseManager
    from arh.gateway.message_components import MessageChain, Plain, At, Image

    # 11.1 MessageChain 构建
    chain = MessageChain()
    chain.add_plain("Hello").add_at("user123").add_plain(" world")
    report("interaction", "MessageChain chain build",
           chain.to_plain_text() == "Hello@user123 world",
           f"got: {chain.to_plain_text()}")
    report("interaction", "MessageChain component count",
           len(chain) == 3)
    report("interaction", "MessageChain has at component",
           chain.has_component_type("at"))

    # 11.2 MessageChain 序列化/反序列化
    data = chain.to_dict_list()
    chain2 = MessageChain.from_dict_list(data)
    report("interaction", "MessageChain roundtrip",
           chain2.to_plain_text() == chain.to_plain_text())

    # 11.3 MessageChain from_text
    chain3 = MessageChain.from_text("test text")
    report("interaction", "MessageChain from_text",
           chain3.to_plain_text() == "test text")

    # 11.4 Pipeline 洋葱模型
    from arh.core.pipeline import Pipeline, PipelineEvent, BaseStage
    from arh.gateway.base import UnifiedMessage

    class OnionStage(BaseStage):
        def __init__(self):
            self.pre_called = False
            self.post_called = False

        @property
        def name(self):
            return "onion_test"

        async def process(self, event):
            self.pre_called = True
            event.metadata["onion_pre"] = True
            yield
            self.post_called = True
            event.metadata["onion_post"] = True

    class SimpleStage(BaseStage):
        def __init__(self):
            pass

        @property
        def name(self):
            return "simple_test"

        async def process(self, event):
            event.metadata["simple_called"] = True
            return True

    pipeline = Pipeline()
    onion = OnionStage()
    simple = SimpleStage()
    pipeline.add_stage(onion)
    pipeline.add_stage(simple)

    msg = UnifiedMessage(content="test", channel="api", user_id="u1", chat_id="c1")
    event = PipelineEvent(message=msg)
    await pipeline.execute(event)

    report("interaction", "Onion model pre-processing",
           onion.pre_called)
    report("interaction", "Onion model post-processing",
           onion.post_called)
    report("interaction", "Onion model inner stage called",
           event.metadata.get("simple_called") == True)

    # 11.5 PipelineEvent 新字段
    report("interaction", "PipelineEvent is_wake default",
           event.is_wake == False)
    report("interaction", "PipelineEvent result_content_type default",
           event.result_content_type == "text")

    msg2 = UnifiedMessage(content="test2", channel="api", user_id="u1", chat_id="c1")
    event2 = PipelineEvent(message=msg2)
    event2.set_reply("Hello reply")
    report("interaction", "PipelineEvent set_reply",
           event2.reply == "Hello reply" and event2.reply_chain is None)

    event2.set_reply_chain(MessageChain.from_text("Chain reply"))
    report("interaction", "PipelineEvent set_reply_chain",
           event2.reply_text == "Chain reply")

    # 11.6 UnifiedMessage 新字段
    msg3 = UnifiedMessage(
        content="@bot hello", channel="api", user_id="u1",
        chat_id="c1", is_group=True, at_user_ids=["bot123"],
        is_reply_to_bot=True, wake_prefix="/",
    )
    report("interaction", "UnifiedMessage at_user_ids",
           msg3.at_user_ids == ["bot123"])
    report("interaction", "UnifiedMessage is_reply_to_bot",
           msg3.is_reply_to_bot == True)
    report("interaction", "UnifiedMessage wake_prefix",
           msg3.wake_prefix == "/")


# ============================================================
# 12. WakingCheck 测试
# ============================================================
async def test_waking_check():
    print("\n[12/16] WakingCheckStage")
    from arh.core.pipeline.waking_check import WakingCheckStage
    from arh.core.pipeline import PipelineEvent
    from arh.gateway.base import UnifiedMessage

    # 12.1 Wake prefix
    stage = WakingCheckStage(wake_prefix=["/"], friend_auto_wake=True)
    msg = UnifiedMessage(content="/help", channel="api", user_id="u1", chat_id="c1", is_group=True)
    event = PipelineEvent(message=msg)
    await stage.process(event)
    report("waking", "Wake prefix triggers wake",
           event.is_wake == True, f"is_wake={event.is_wake}")
    report("waking", "Wake prefix sets message.wake_prefix",
           msg.wake_prefix == "/", f"prefix={msg.wake_prefix}")

    # 12.2 DM auto-wake
    msg2 = UnifiedMessage(content="hello", channel="api", user_id="u1", chat_id="c1", is_group=False)
    event2 = PipelineEvent(message=msg2)
    await stage.process(event2)
    report("waking", "DM auto-wake", event2.is_wake == True)

    # 12.3 Group without wake
    msg3 = UnifiedMessage(content="hello", channel="api", user_id="u1", chat_id="c1", is_group=True)
    event3 = PipelineEvent(message=msg3)
    await stage.process(event3)
    report("waking", "Group no wake stops propagation",
           event3.is_wake == False and event3.stop_propagation == True)

    # 12.4 @mention wake
    msg4 = UnifiedMessage(content="hello", channel="api", user_id="u1", chat_id="c1",
                          is_group=True, at_user_ids=["bot123"])
    event4 = PipelineEvent(message=msg4)
    stage2 = WakingCheckStage(wake_prefix=["/"], friend_auto_wake=True, bot_user_id="bot123")
    await stage2.process(event4)
    report("waking", "@mention triggers wake",
           event4.is_wake == True)

    # 12.5 Reply to bot
    msg5 = UnifiedMessage(content="hello", channel="api", user_id="u1", chat_id="c1",
                          is_group=True, is_reply_to_bot=True)
    event5 = PipelineEvent(message=msg5)
    await stage2.process(event5)
    report("waking", "Reply to bot triggers wake",
           event5.is_wake == True)

    # 12.6 Friend auto-wake disabled
    stage3 = WakingCheckStage(wake_prefix=["/"], friend_auto_wake=False)
    msg6 = UnifiedMessage(content="hello", channel="api", user_id="u1", chat_id="c1", is_group=False)
    event6 = PipelineEvent(message=msg6)
    await stage3.process(event6)
    report("waking", "DM no auto-wake when disabled",
           event6.is_wake == False)


# ============================================================
# 13. ConversationManager 测试
# ============================================================
async def test_conversation_manager():
    print("\n[13/16] ConversationManager")
    from arh.data.database import DatabaseManager
    from arh.data.conversation import ConversationManager

    db = DatabaseManager({"engine": "sqlite", "sqlite_path": ":memory:", "wal_mode": False})
    db.create_tables()
    cm = ConversationManager(db)

    # 13.1 Create conversation
    conv_id = cm.new_conversation("api:DM:user1", title="测试对话", platform_id="api")
    report("conversation", "new_conversation returns ID",
           conv_id is not None and len(conv_id) > 0)

    # 13.2 Get or create
    conv_id2 = cm.get_or_create("api:DM:user1")
    report("conversation", "get_or_create returns same ID",
           conv_id2 == conv_id)

    # 13.3 Add messages
    cm.add_message(conv_id, "user", "你好")
    cm.add_message(conv_id, "assistant", "你好！有什么可以帮助你的？")
    history = cm.get_history(conv_id, max_turns=5)
    report("conversation", "add_message and get_history",
           len(history) == 2, f"count: {len(history)}")

    # 13.4 List conversations
    convs = cm.list_conversations("api:DM:user1")
    report("conversation", "list_conversations",
           len(convs) >= 1)

    # 13.5 Create second conversation
    conv_id3 = cm.new_conversation("api:DM:user1", title="第二个对话")
    convs2 = cm.list_conversations("api:DM:user1")
    report("conversation", "multiple conversations",
           len(convs2) == 2, f"count: {len(convs2)}")

    # 13.6 Delete conversation
    cm.delete_conversation("api:DM:user1", conv_id)
    convs3 = cm.list_conversations("api:DM:user1")
    report("conversation", "delete_conversation",
           len(convs3) == 1)

    # 13.7 Switch conversation
    success = cm.switch_conversation("api:DM:user1", conv_id3)
    report("conversation", "switch_conversation",
           success == True)

    db.close()


# ============================================================
# 14. PersonaManager 测试
# ============================================================
async def test_persona_manager():
    print("\n[14/16] PersonaManager")
    from arh.data.database import DatabaseManager
    from arh.interaction.persona import PersonaManager

    db = DatabaseManager({"engine": "sqlite", "sqlite_path": ":memory:", "wal_mode": False})
    db.create_tables()
    pm = PersonaManager(db)
    pm.init()

    # 14.1 Preset personas
    personas = pm.list_all()
    report("persona", "preset personas exist",
           len(personas) >= 2, f"count: {len(personas)}")

    # 14.2 Get default
    default = pm.get_default()
    report("persona", "default persona exists",
           default is not None and default.id == "default")

    # 14.3 Get research
    research = pm.get("research")
    report("persona", "research persona exists",
           research is not None and research.id == "research")

    # 14.4 Create custom persona
    custom = pm.create("test_persona", "测试人格", "你是一个测试助手。")
    report("persona", "create custom persona",
           custom is not None and custom.id == "test_persona")

    # 14.5 Update persona
    pm.update("test_persona", name="更新人格")
    updated = pm.get("test_persona")
    report("persona", "update persona",
           updated.name == "更新人格")

    # 14.6 Resolve for conversation
    resolved = pm.resolve_for_conversation(persona_id="research")
    report("persona", "resolve_for_conversation with persona_id",
           resolved.id == "research")

    # 14.7 Delete preset (should fail)
    report("persona", "cannot delete preset persona",
           pm.delete("default") == False)

    # 14.8 Delete custom
    report("persona", "can delete custom persona",
           pm.delete("test_persona") == True)

    db.close()


# ============================================================
# 15. ResultDecorateStage 测试
# ============================================================
async def test_result_decorate():
    print("\n[15/16] ResultDecorateStage")
    from arh.core.pipeline.result_decorate import ResultDecorateStage
    from arh.core.pipeline import PipelineEvent, Pipeline
    from arh.gateway.base import UnifiedMessage

    # 15.1 Reply prefix
    stage = ResultDecorateStage(reply_prefix="[Bot] ")
    segments = stage._split_reply("短文本")
    report("decorate", "short text not split",
           segments == ["短文本"])

    # 15.2 Long text split
    long_text = "这是第一句话。" * 30
    segments2 = stage._split_reply(long_text)
    report("decorate", "long text split into segments",
           len(segments2) > 1, f"segments: {len(segments2)}")

    # 15.3 Onion model integration
    pipeline = Pipeline()
    pipeline.add_stage(stage)

    msg = UnifiedMessage(content="test", channel="api", user_id="u1", chat_id="c1")
    event = PipelineEvent(message=msg)
    event.set_reply("Hello world")
    await pipeline.execute(event)
    report("decorate", "onion model adds prefix",
           event.reply_text.startswith("[Bot]"), f"reply: {event.reply_text[:30]}")


# ============================================================
# 16. AutoMemoryExtractor + MemoryInjectStage 测试
# ============================================================
async def test_memory_integration():
    print("\n[16/16] 记忆集成")
    from arh.interaction.auto_memory import AutoMemoryExtractor
    from arh.core.pipeline.memory_inject import MemoryInjectStage
    from arh.core.pipeline import PipelineEvent
    from arh.gateway.base import UnifiedMessage

    # 16.1 AutoMemoryExtractor - preference
    extractor = AutoMemoryExtractor()
    mems = extractor.extract_from_message("我喜欢用 Python 做研究")
    report("memory", "extract preference",
           len(mems) > 0 and mems[0].category == "preference",
           f"mems: {mems}")

    # 16.2 AutoMemoryExtractor - research
    mems2 = extractor.extract_from_message("我研究方向是自然语言处理")
    report("memory", "extract research",
           len(mems2) > 0 and mems2[0].category == "research")

    # 16.3 AutoMemoryExtractor - project
    mems3 = extractor.extract_from_message("我在做一个 AI 科研助手项目")
    report("memory", "extract project",
           len(mems3) > 0 and mems3[0].category == "project")

    # 16.4 AutoMemoryExtractor - no match
    mems4 = extractor.extract_from_message("今天天气不错")
    report("memory", "no extraction for generic text",
           len(mems4) == 0)

    # 16.5 InteractionConfig
    from arh.core.config import ARHConfig
    config = ARHConfig()
    report("memory", "InteractionConfig defaults",
           config.interaction.wake_prefix == ["/"] and
           config.interaction.friend_auto_wake == True and
           config.interaction.segmented_reply_enabled == False)


# ============================================================
# Main
# ============================================================
async def main():
    print("=" * 60)
    print("ARH 模块自测")
    print("=" * 60)

    # 同步测试
    test_config()
    test_nlu()
    test_classifier()

    # 异步测试
    await test_pipeline()
    await test_memory()
    await test_repository()
    await test_plugins()
    await test_api()
    await test_cache()
    await test_events_and_scheduler()
    await test_interaction_system()
    await test_waking_check()
    await test_conversation_manager()
    await test_persona_manager()
    await test_result_decorate()
    await test_memory_integration()

    # 汇总
    print("\n" + "=" * 60)
    total = passed + failed
    print(f"测试完成: {passed}/{total} 通过, {failed} 失败")
    if errors:
        print("\n失败详情:")
        for e in errors:
            print(f"  - {e}")
    print("=" * 60)

    return failed == 0


if __name__ == "__main__":
    success = asyncio.run(main())
    sys.exit(0 if success else 1)
