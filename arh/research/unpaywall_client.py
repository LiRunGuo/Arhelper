"""
Unpaywall API 客户端

查询论文的开放获取（OA）状态和免费 PDF URL。
仅需 email 参数，10 req/s 免费。

参考: https://unpaywall.org/products/api
"""

from typing import Any, Dict, Optional

from arh.research.api_client import AcademicAPIClient
from arh.core.logger import get_logger

logger = get_logger(__name__)


class UnpaywallClient(AcademicAPIClient):
    """Unpaywall OA PDF 查询客户端"""

    source_name = "unpaywall"
    base_url = "https://api.unpaywall.org/v2"

    def __init__(self, email: str = "", **kwargs):
        super().__init__(rate_limit=0.1, cache_ttl=86400, **kwargs)  # OA 状态变化慢，缓存 24h
        self._email = email

    async def get_oa_status(self, doi: str) -> Optional[Dict[str, Any]]:
        """查询论文的 OA 状态

        Args:
            doi: DOI 标识符 (e.g., "10.1038/nature12373")

        Returns:
            {
                "doi": str,
                "is_oa": bool,
                "oa_status": str,  # gold/green/bronze/hybrid/closed
                "oa_url": str,     # 最佳 OA PDF URL
                "best_oa_location": dict,
                "all_oa_locations": list,
            }
        """
        if not doi:
            return None

        url = f"{self.base_url}/{doi}"
        params = {"email": self._email}

        data = await self.get(url, params=params)
        if not data:
            return None

        # 提取最佳 OA 位置
        best_oa = data.get("best_oa_location") or {}
        oa_url = ""
        if best_oa:
            oa_url = best_oa.get("url_for_pdf") or best_oa.get("url_for_landing_page") or ""

        return {
            "doi": doi,
            "is_oa": data.get("is_oa", False),
            "oa_status": data.get("oa_status", "closed"),
            "oa_url": oa_url,
            "best_oa_location": best_oa,
            "all_oa_locations": data.get("oa_locations", []),
        }


# 全局单例
_unpaywall_client: Optional[UnpaywallClient] = None


def get_unpaywall_client() -> UnpaywallClient:
    """获取 Unpaywall 客户端单例"""
    global _unpaywall_client
    if _unpaywall_client is None:
        email = ""
        try:
            from arh.core.config import get_config
            config = get_config()
            email = config.crawler.unpaywall_email
        except Exception:
            pass
        if not email:
            import os
            email = os.environ.get("ARH_UNPAYWALL_EMAIL", "")
        if not email:
            email = os.environ.get("UNPAYWALL_EMAIL", "")
        _unpaywall_client = UnpaywallClient(email=email)
    return _unpaywall_client
