"""
学术工具扩展单元测试

覆盖 Phase 1-4 新增的所有模块：
- API Clients (OpenAlex, Unpaywall, Crossref, DBLP, PWC)
- PaperEnricher
- SearchBackend / SearchOrchestrator
- KeywordTranslator
- CitationGraph
- Tools: get_oa_pdf, check_deadlines, find_code
- Crawlers: OpenAlex, DBLP, CCF Deadlines
- Recommender keyword integration
- CrawlTool source enum
"""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# Helper: run async tests
# ---------------------------------------------------------------------------

def run_async(coro):
    """同步运行异步协程"""
    return asyncio.get_event_loop().run_until_complete(coro)


# ===========================================================================
# 1. KeywordTranslator
# ===========================================================================

class TestKeywordTranslator:
    """中英学术术语翻译"""

    def test_translate_chinese_keywords_appends_english(self):
        from arh.research.keyword_translator import translate_chinese_keywords
        result = translate_chinese_keywords("大语言模型")
        assert "大语言模型" in result
        assert "large language model" in result

    def test_translate_preserves_english_only_query(self):
        from arh.research.keyword_translator import translate_chinese_keywords
        result = translate_chinese_keywords("transformer attention")
        assert result == "transformer attention"

    def test_translate_multiple_terms(self):
        from arh.research.keyword_translator import translate_chinese_keywords
        result = translate_chinese_keywords("大语言模型 强化学习")
        assert "large language model" in result
        assert "reinforcement learning" in result

    def test_translate_no_duplicate_english(self):
        from arh.research.keyword_translator import translate_chinese_keywords
        # If English term already in query, don't add again
        result = translate_chinese_keywords("large language model 推理")
        assert result.count("large language model") == 1

    def test_extract_bilingual_keywords(self):
        from arh.research.keyword_translator import extract_bilingual_keywords
        cn, en = extract_bilingual_keywords("大语言模型 强化学习")
        assert "大语言模型" in cn
        assert "强化学习" in cn
        assert "large language model" in en
        assert "reinforcement learning" in en

    def test_extract_bilingual_empty_query(self):
        from arh.research.keyword_translator import extract_bilingual_keywords
        cn, en = extract_bilingual_keywords("transformer model")
        assert cn == ""
        assert en == ""

    def test_terms_dict_has_entries(self):
        from arh.research.keyword_translator import CHINESE_ENGLISH_TERMS
        assert len(CHINESE_ENGLISH_TERMS) >= 50
        assert "大语言模型" in CHINESE_ENGLISH_TERMS
        assert CHINESE_ENGLISH_TERMS["深度学习"] == "deep learning"


# ===========================================================================
# 2. SearchHit + SearchBackend
# ===========================================================================

class TestSearchHit:
    """SearchHit 数据类"""

    def test_search_hit_creation(self):
        from arh.research.search_backend import SearchHit
        hit = SearchHit(title="Test Paper", url="https://example.com")
        assert hit.title == "Test Paper"
        assert hit.citation_count == 0
        assert hit.authors == []
        assert hit.extra == {}

    def test_search_hit_to_dict(self):
        from arh.research.search_backend import SearchHit
        hit = SearchHit(
            title="Test", url="https://x.com", year=2024,
            doi="10.1234/test", citation_count=42, backend="s2",
        )
        d = hit.to_dict()
        assert d["title"] == "Test"
        assert d["doi"] == "10.1234/test"
        assert d["citation_count"] == 42
        assert d["backend"] == "s2"

    def test_search_hit_published_fallback_to_year(self):
        from arh.research.search_backend import SearchHit
        hit = SearchHit(title="T", url="u", year=2023)
        d = hit.to_dict()
        assert d["published"] == "2023"


class TestSearchBackendABC:
    """SearchBackend 基类"""

    def test_default_priority(self):
        from arh.research.search_backend import SearchBackend
        # Can't instantiate ABC directly, test via subclass
        class Dummy(SearchBackend):
            name = "dummy"
            async def search(self, query, limit=10, **filters):
                return []
        d = Dummy()
        assert d.priority == 100

    def test_default_supports_returns_false(self):
        from arh.research.search_backend import SearchBackend
        class Dummy(SearchBackend):
            name = "dummy"
            async def search(self, query, limit=10, **filters):
                return []
        d = Dummy()
        assert d.supports("citations") is False


class TestArxivSearchBackend:
    def test_name_and_priority(self):
        from arh.research.search_backend import ArxivSearchBackend
        b = ArxivSearchBackend()
        assert b.name == "arxiv"
        assert b.priority == 10
        assert b.supports("fulltext") is True
        assert b.supports("citations") is False


class TestS2SearchBackend:
    def test_name_and_priority(self):
        from arh.research.search_backend import S2SearchBackend
        b = S2SearchBackend()
        assert b.name == "semanticscholar"
        assert b.priority == 20
        assert b.supports("citations") is True
        assert b.supports("semantic") is True


class TestOpenAlexSearchBackend:
    def test_name_and_priority(self):
        from arh.research.search_backend import OpenAlexSearchBackend
        b = OpenAlexSearchBackend()
        assert b.name == "openalex"
        assert b.priority == 30
        assert b.supports("topics") is True


class TestDBLPSearchBackend:
    def test_name_and_priority(self):
        from arh.research.search_backend import DBLPSearchBackend
        b = DBLPSearchBackend()
        assert b.name == "dblp"
        assert b.priority == 40
        assert b.supports("proceedings") is True


class TestLocalDBSearchBackend:
    def test_name_and_priority(self):
        from arh.research.search_backend import LocalDBSearchBackend
        b = LocalDBSearchBackend()
        assert b.name == "local_db"
        assert b.priority == 0
        assert b.supports("citations") is False


# ===========================================================================
# 3. SearchOrchestrator
# ===========================================================================

class TestSearchOrchestrator:
    """搜索编排器"""

    def _make_backend(self, name, priority_val, hits):
        from arh.research.search_backend import SearchBackend, SearchHit
        class Fake(SearchBackend):
            name = "fake"
            async def search(self, query, limit=10, **filters):
                return hits
        instance = Fake()
        instance.name = name
        # Override the priority property with a fixed value
        type(instance).priority = property(lambda self: priority_val)
        instance.search = AsyncMock(return_value=hits)
        return instance

    def test_register_and_list_backends(self):
        from arh.research.search_orchestrator import SearchOrchestrator
        from arh.research.search_backend import SearchHit
        orch = SearchOrchestrator()
        b1 = self._make_backend("a", priority_val=20, hits=[])
        b2 = self._make_backend("b", priority_val=10, hits=[])
        orch.register(b1)
        orch.register(b2)
        # Listed by priority (lower first)
        assert orch.available_backends == ["b", "a"]

    def test_unregister(self):
        from arh.research.search_orchestrator import SearchOrchestrator
        orch = SearchOrchestrator()
        b = self._make_backend("x", priority_val=10, hits=[])
        orch.register(b)
        assert "x" in orch.available_backends
        orch.unregister("x")
        assert "x" not in orch.available_backends

    def test_deduplicate_by_title(self):
        from arh.research.search_orchestrator import SearchOrchestrator
        from arh.research.search_backend import SearchHit
        # Use titles that share first 60 chars prefix
        long_prefix = "A" * 55 + " X "  # 58 chars
        hits = [
            SearchHit(title=long_prefix + "variant one details here", url="u1"),
            SearchHit(title=long_prefix + "variant two details here", url="u2"),
            SearchHit(title="Completely different paper", url="u3"),
        ]
        result = SearchOrchestrator._deduplicate(hits)
        # First two have same 60-char prefix, should be deduped to 1 + the different one = 2
        assert len(result) == 2

    @pytest.mark.asyncio
    async def test_search_merge_strategy(self):
        from arh.research.search_orchestrator import SearchOrchestrator
        from arh.research.search_backend import SearchHit
        h1 = SearchHit(title="Paper A", url="u1", citation_count=10, backend="s2")
        h2 = SearchHit(title="Paper B", url="u2", citation_count=50, backend="oa")
        b1 = self._make_backend("s2", 20, [h1])
        b2 = self._make_backend("oa", 30, [h2])
        orch = SearchOrchestrator()
        orch.register(b1)
        orch.register(b2)
        results = await orch.search("test", strategy="merge")
        assert len(results) == 2
        # Merged results sorted by citation_count desc
        assert results[0].citation_count == 50

    @pytest.mark.asyncio
    async def test_search_fallback_strategy(self):
        from arh.research.search_orchestrator import SearchOrchestrator
        from arh.research.search_backend import SearchHit
        h1 = SearchHit(title="Paper A", url="u1", backend="b1")
        b1 = self._make_backend("b1", 10, [h1])
        orch = SearchOrchestrator()
        orch.register(b1)
        results = await orch.search("test", strategy="fallback", limit=5)
        assert len(results) == 1

    @pytest.mark.asyncio
    async def test_search_empty_backends(self):
        from arh.research.search_orchestrator import SearchOrchestrator
        orch = SearchOrchestrator()
        results = await orch.search("test")
        assert results == []

    @pytest.mark.asyncio
    async def test_init_search_orchestrator(self):
        from arh.research.search_orchestrator import init_search_orchestrator
        orch = init_search_orchestrator()
        assert orch is not None
        backends = orch.available_backends
        assert "local_db" in backends
        assert "arxiv" in backends
        assert "semanticscholar" in backends
        assert "openalex" in backends
        assert "dblp" in backends


# ===========================================================================
# 4. CitationGraph
# ===========================================================================

class TestCitationGraph:
    def test_citation_graph_singleton(self):
        from arh.research.citation_graph import citation_graph
        assert citation_graph is not None
        assert citation_graph._max_depth == 2
        assert citation_graph._max_per_hop == 10

    @pytest.mark.asyncio
    async def test_get_citation_chain_no_s2(self):
        from arh.research.citation_graph import CitationGraph
        cg = CitationGraph()
        with patch.dict("sys.modules", {"arh.research.s2_client": None}):
            # ImportError path
            results = await cg.get_citation_chain("nonexistent", direction="forward")
            assert results == []


# ===========================================================================
# 5. API Client Base
# ===========================================================================

class TestAcademicAPIClient:
    def test_rate_limiter_acquire(self):
        from arh.research.api_client import AsyncRateLimiter
        rl = AsyncRateLimiter(min_interval=0.01)
        # Should not block
        run_async(rl.acquire())

    def test_client_init(self):
        from arh.research.api_client import AcademicAPIClient
        client = AcademicAPIClient(rate_limit=0.5, cache_ttl=7200, timeout=60.0, max_retries=5)
        assert client._cache_ttl == 7200
        assert client._timeout == 60.0
        assert client._max_retries == 5

    def test_clear_cache(self):
        from arh.research.api_client import AcademicAPIClient
        client = AcademicAPIClient()
        client._cache["test_key"] = {"data": "test"}
        client.clear_cache()
        assert len(client._cache) == 0


# ===========================================================================
# 6. OpenAlex Client
# ===========================================================================

class TestOpenAlexClient:
    def test_extract_abstract_from_inverted_index(self):
        from arh.research.openalex_client import OpenAlexClient
        inverted = {
            "This": [0], "is": [1], "a": [2], "test": [3],
        }
        result = OpenAlexClient._extract_abstract(inverted)
        assert result == "This is a test"

    def test_extract_abstract_none(self):
        from arh.research.openalex_client import OpenAlexClient
        result = OpenAlexClient._extract_abstract(None)
        assert result == ""

    def test_normalize_author(self):
        from arh.research.openalex_client import OpenAlexClient
        raw = {"id": "https://openalex.org/A123", "display_name": "John Doe", "works_count": 10, "cited_by_count": 50, "last_known_institutions": []}
        result = OpenAlexClient._normalize_author(raw)
        assert result["name"] == "John Doe"
        assert result["openalex_id"] == "A123"

    def test_singleton(self):
        from arh.research.openalex_client import get_openalex_client
        c1 = get_openalex_client()
        c2 = get_openalex_client()
        assert c1 is c2


# ===========================================================================
# 7. Unpaywall Client
# ===========================================================================

class TestUnpaywallClient:
    def test_init(self):
        from arh.research.unpaywall_client import UnpaywallClient
        c = UnpaywallClient(email="test@example.com")
        assert c._email == "test@example.com"
        assert c.source_name == "unpaywall"

    def test_singleton(self):
        from arh.research.unpaywall_client import get_unpaywall_client
        c1 = get_unpaywall_client()
        c2 = get_unpaywall_client()
        assert c1 is c2


# ===========================================================================
# 8. Crossref Client
# ===========================================================================

class TestCrossrefClient:
    def test_init(self):
        from arh.research.crossref_client import CrossrefClient
        c = CrossrefClient(email="test@example.com")
        assert c._email == "test@example.com"
        assert c.source_name == "crossref"

    def test_normalize_work(self):
        from arh.research.crossref_client import CrossrefClient
        c = CrossrefClient()
        raw = {
            "DOI": "10.1234/test",
            "title": ["Test Paper"],
            "author": [{"given": "John", "family": "Doe"}],
            "published-print": {"date-parts": [[2024, 1, 15]]},
            "is-referenced-by-count": 10,
            "references-count": 20,
            "container-title": ["Journal of Testing"],
        }
        result = c._normalize_work(raw)
        assert result["doi"] == "10.1234/test"
        assert result["title"] == "Test Paper"
        assert result["citation_count"] == 10


# ===========================================================================
# 9. DBLP Client
# ===========================================================================

class TestDBLPClient:
    def test_init(self):
        from arh.research.dblp_client import DBLPClient
        c = DBLPClient()
        assert c.source_name == "dblp"

    def test_normalize_publication_info(self):
        from arh.research.dblp_client import DBLPClient
        c = DBLPClient()
        # DBLP _normalize_publication_info takes flat info dict
        raw = {
            "authors": {"author": [{"text": "John Doe"}]},
            "title": "A Paper",
            "year": "2024",
            "venue": "ICML",
            "type": "Conference and Workshop Papers",
            "url": "https://dblp.org/rec/conf/icml/paper",
        }
        result = c._normalize_publication_info(raw)
        assert result["title"] == "A Paper"
        assert result["venue"] == "ICML"
        assert result["type"] == "Conference"

    def test_singleton(self):
        from arh.research.dblp_client import get_dblp_client
        c1 = get_dblp_client()
        c2 = get_dblp_client()
        assert c1 is c2


# ===========================================================================
# 10. PapersWithCode Client
# ===========================================================================

class TestPapersWithCodeClient:
    def test_init(self):
        from arh.research.pwc_client import PapersWithCodeClient
        c = PapersWithCodeClient()
        assert c.source_name == "paperswithcode"

    def test_normalize_paper(self):
        from arh.research.pwc_client import PapersWithCodeClient
        c = PapersWithCodeClient()
        raw = {
            "id": "test-123",
            "title": "Test Paper",
            "url_abs": "https://paperswithcode.com/paper/test",
            "abstract": "An abstract.",
            "published": "2024-01-01",
            "authors": [{"name": "John"}],
            "area": "NLP",
            "tasks": [{"name": "Translation"}],
        }
        result = c._normalize_paper(raw)
        assert result["title"] == "Test Paper"
        assert result["paper_id"] == "test-123"

    def test_normalize_repository(self):
        from arh.research.pwc_client import PapersWithCodeClient
        c = PapersWithCodeClient()
        raw = {
            "url": "https://github.com/test/repo",
            "name": "test/repo",
            "stars": 100,
            "framework": "pytorch",
            "is_official": True,
        }
        result = c._normalize_repository(raw)
        assert result["name"] == "test/repo"
        assert result["stars"] == 100

    def test_singleton(self):
        from arh.research.pwc_client import get_pwc_client
        c1 = get_pwc_client()
        c2 = get_pwc_client()
        assert c1 is c2


# ===========================================================================
# 11. PaperEnricher
# ===========================================================================

class TestPaperEnricher:
    def test_singleton(self):
        from arh.research.enricher import paper_enricher
        assert paper_enricher is not None

    @pytest.mark.asyncio
    async def test_enrich_preserves_existing_data(self):
        from arh.research.enricher import PaperEnricher
        enricher = PaperEnricher()
        paper = {"title": "Existing Title", "doi": "10.1234/test"}
        # Mock all enrichment methods to return empty dicts
        with patch.object(enricher, "_resolve_doi", return_value=""):
            with patch.object(enricher, "_enrich_s2", return_value={}):
                with patch.object(enricher, "_enrich_openalex", return_value={}):
                    with patch.object(enricher, "_enrich_unpaywall", return_value={}):
                        with patch.object(enricher, "_enrich_crossref", return_value={}):
                            result = await enricher.enrich(paper)
                            # Existing data should be preserved
                            assert result["title"] == "Existing Title"
                            assert result["doi"] == "10.1234/test"


# ===========================================================================
# 12. GetOaPdfTool
# ===========================================================================

class TestGetOaPdfTool:
    def test_extract_doi(self):
        from arh.tools.get_oa_pdf import GetOaPdfTool
        assert GetOaPdfTool._extract_doi("10.1234/test-paper") == "10.1234/test-paper"
        assert GetOaPdfTool._extract_doi("doi:10.5678/example") == "10.5678/example"
        assert GetOaPdfTool._extract_doi("no doi here") == ""

    def test_extract_arxiv_id(self):
        from arh.tools.get_oa_pdf import GetOaPdfTool
        assert GetOaPdfTool._extract_arxiv_id("2106.14840") == "2106.14840"
        assert GetOaPdfTool._extract_arxiv_id("https://arxiv.org/abs/2301.01234v2") == "2301.01234v2"
        assert GetOaPdfTool._extract_arxiv_id("no arxiv id") == ""

    def test_tool_name(self):
        from arh.tools.get_oa_pdf import GetOaPdfTool
        tool = GetOaPdfTool()
        assert tool.name == "get_oa_pdf"

    def test_tool_read_only(self):
        from arh.tools.get_oa_pdf import GetOaPdfTool
        tool = GetOaPdfTool()
        assert tool.is_read_only() is True

    def test_input_schema(self):
        from arh.tools.get_oa_pdf import GetOaPdfTool
        tool = GetOaPdfTool()
        schema = tool.input_schema
        assert "paper_id" in schema["properties"]
        assert schema["required"] == ["paper_id"]

    @pytest.mark.asyncio
    async def test_execute_arxiv_pdf(self):
        from arh.tools.get_oa_pdf import GetOaPdfTool
        tool = GetOaPdfTool()
        # Arxiv ID should resolve to direct PDF URL
        with patch.object(tool, "_query_unpaywall", return_value=None):
            with patch.object(tool, "_query_s2", return_value=None):
                result = await tool.execute(paper_id="2106.14840")
                assert result.is_error is False
                assert result.data["oa_pdf_url"] == "https://arxiv.org/pdf/2106.14840"


# ===========================================================================
# 13. CheckDeadlinesTool
# ===========================================================================

class TestCheckDeadlinesTool:
    def test_tool_name(self):
        from arh.tools.check_deadlines import CheckDeadlinesTool
        tool = CheckDeadlinesTool()
        assert tool.name == "check_deadlines"

    def test_tool_read_only(self):
        from arh.tools.check_deadlines import CheckDeadlinesTool
        tool = CheckDeadlinesTool()
        assert tool.is_read_only() is True

    def test_parse_deadline(self):
        from arh.tools.check_deadlines import _parse_deadline
        dt = _parse_deadline("2025-05-15 23:59")
        assert dt is not None
        assert dt.year == 2025
        assert dt.month == 5

    def test_parse_deadline_iso(self):
        from arh.tools.check_deadlines import _parse_deadline
        dt = _parse_deadline("2025-05-15T23:59:59")
        assert dt is not None
        assert dt.hour == 23

    def test_parse_deadline_date_only(self):
        from arh.tools.check_deadlines import _parse_deadline
        dt = _parse_deadline("2025-05-15")
        assert dt is not None

    def test_parse_deadline_empty(self):
        from arh.tools.check_deadlines import _parse_deadline
        assert _parse_deadline("") is None

    def test_parse_deadline_invalid(self):
        from arh.tools.check_deadlines import _parse_deadline
        assert _parse_deadline("not-a-date") is None

    def test_field_aliases(self):
        from arh.tools.check_deadlines import _FIELD_ALIASES
        assert "ai" in _FIELD_ALIASES
        assert _FIELD_ALIASES["computer vision"] == ["cv"]
        assert _FIELD_ALIASES["nlp"] == ["nlp"]

    @pytest.mark.asyncio
    async def test_execute_network_error(self):
        from arh.tools.check_deadlines import CheckDeadlinesTool
        tool = CheckDeadlinesTool()
        with patch("httpx.AsyncClient.get", side_effect=Exception("Network error")):
            result = await tool.execute(ccf_rank="A")
            assert result.is_error is True
            assert result.error_category == "network"


# ===========================================================================
# 14. FindCodeTool
# ===========================================================================

class TestFindCodeTool:
    def test_tool_name(self):
        from arh.tools.find_code import FindCodeTool
        tool = FindCodeTool()
        assert tool.name == "find_code"

    def test_tool_read_only(self):
        from arh.tools.find_code import FindCodeTool
        tool = FindCodeTool()
        assert tool.is_read_only() is True

    def test_input_schema(self):
        from arh.tools.find_code import FindCodeTool
        tool = FindCodeTool()
        schema = tool.input_schema
        assert "paper_id" in schema["properties"]
        assert "type" in schema["properties"]
        assert schema["required"] == ["paper_id"]

    @pytest.mark.asyncio
    async def test_execute_no_pwc_client(self):
        from arh.tools.find_code import FindCodeTool
        tool = FindCodeTool()
        with patch("arh.research.pwc_client.get_pwc_client", side_effect=ImportError):
            result = await tool.execute(paper_id="test-paper")
            assert result.is_error is True
            assert result.error_category == "internal"


# ===========================================================================
# 15. Crawlers
# ===========================================================================

class TestOpenAlexCrawler:
    def test_crawler_name(self):
        from arh.crawler.openalex import OpenAlexCrawler
        c = OpenAlexCrawler(config={})
        assert c.source_name == "openalex"
        assert c.category == "paper"

    def test_default_queries(self):
        from arh.crawler.openalex import OpenAlexCrawler
        c = OpenAlexCrawler(config={})
        assert len(c.DEFAULT_QUERIES) >= 3


class TestDBLPCrawler:
    def test_crawler_name(self):
        from arh.crawler.dblp import DBLPCrawler
        c = DBLPCrawler(config={})
        assert c.source_name == "dblp"
        assert c.category == "paper"

    def test_ccf_ranking(self):
        from arh.crawler.dblp.crawler import _CCF_RANKING
        assert "iclr" in _CCF_RANKING
        assert _CCF_RANKING["iclr"] == "A"
        assert "neurips" in _CCF_RANKING


class TestCCFDeadlinesCrawler:
    def test_crawler_name(self):
        from arh.crawler.ccf_deadlines import CCFDeadlinesCrawler
        c = CCFDeadlinesCrawler(config={})
        assert c.source_name == "ccf_deadlines"
        assert c.category == "deadline"


# ===========================================================================
# 16. Recommender keyword integration
# ===========================================================================

class TestRecommenderKeywordIntegration:
    def test_extract_keywords_english(self):
        from arh.research.recommender import extract_keywords
        result = extract_keywords("search for transformer attention papers")
        assert "transformer" in result or "attention" in result

    def test_extract_keywords_chinese(self):
        from arh.research.recommender import extract_keywords
        result = extract_keywords("帮我搜索大语言模型的论文")
        assert "大语言模型" in result

    def test_extract_keywords_mixed(self):
        from arh.research.recommender import extract_keywords
        result = extract_keywords("search for RLHF papers on arxiv")
        assert "RLHF" in result

    @pytest.mark.asyncio
    async def test_recommend_papers_translates_chinese(self):
        from arh.research.recommender import Recommender
        r = Recommender()
        # Mock local_db to return empty, mock arxiv to return empty
        with patch.object(r, "_search_local_db", return_value=[]):
            with patch.object(r, "_search_arxiv_live", return_value=[]):
                result = await r.recommend_papers(query="大语言模型")
                # Should not crash; keyword translator runs before search
                assert isinstance(result, list)


# ===========================================================================
# 17. CrawlTool source enum
# ===========================================================================

class TestCrawlToolSourceEnum:
    def test_source_enum_includes_new_platforms(self):
        from arh.tools.crawl import CrawlTool
        tool = CrawlTool()
        schema = tool.input_schema
        source_enum = schema["properties"]["source"]["enum"]
        # Original 4
        assert "arxiv" in source_enum
        assert "github" in source_enum
        assert "huggingface" in source_enum
        assert "openreview" in source_enum
        # New 5
        assert "semanticscholar" in source_enum
        assert "openalex" in source_enum
        assert "pwc" in source_enum
        assert "dblp" in source_enum
        assert "ccf" in source_enum

    def test_source_name_map(self):
        from arh.tools.crawl import CrawlTool
        tool = CrawlTool()
        # Check the SOURCE_NAME_MAP includes new mappings
        from arh.tools.crawl import SOURCE_NAME_MAP
        assert "openalex" in SOURCE_NAME_MAP
        assert "dblp" in SOURCE_NAME_MAP
        assert "ccf" in SOURCE_NAME_MAP
        assert "pwc" in SOURCE_NAME_MAP


# ===========================================================================
# 18. Tool Registry auto-discover
# ===========================================================================

class TestToolRegistryAutoDiscover:
    def test_new_tools_discovered(self):
        from arh.tools.registry import ToolRegistry
        reg = ToolRegistry()
        reg.auto_discover()
        names = reg.list_tools()
        assert "get_oa_pdf" in names
        assert "check_deadlines" in names
        assert "find_code" in names

    def test_existing_tools_still_present(self):
        from arh.tools.registry import ToolRegistry
        reg = ToolRegistry()
        reg.auto_discover()
        names = reg.list_tools()
        assert "search_paper" in names
        assert "crawl" in names
