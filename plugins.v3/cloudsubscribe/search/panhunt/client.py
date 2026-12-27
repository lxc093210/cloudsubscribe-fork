"""PanHunt 聚合搜索客户端。

接口为站点自有 JSON API：GET /api/pansou/search?q=<关键词>，
返回 {ok, q, total, counts, items:[{type,title,url,password,time}]}。
免登录；站点限流一分钟 20 次、关键词不超过 40 字，本客户端以
请求间隔与窗口上限双重自律（默认间隔 3.5 秒、每分钟最多 15 次）。
"""

import html
import threading
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from ...utils.cache import create_platform_ttl_cache
from ...utils.http_client import (
    RequestGate,
    gated_request,
    normalize_proxies,
    normalize_proxy_address,
    requests,
)


class PanHuntError(RuntimeError):
    """PanHunt 请求或解析失败。"""


class PanHuntClient:
    """通过 panhunt.com 聚合接口搜索网盘分享链接。"""

    DEFAULT_BASE_URL = "https://panhunt.com"
    MIN_REQUEST_INTERVAL = 3.5
    MAX_REQUESTS_PER_MINUTE = 15
    MAX_KEYWORD_LENGTH = 40
    _HEADERS = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json",
    }

    def __init__(
            self,
            base_url: str = DEFAULT_BASE_URL,
            proxy: Optional[str] = None,
            timeout: int = 30,
            request_interval: float = MIN_REQUEST_INTERVAL,
    ) -> None:
        self.base_url = str(base_url or self.DEFAULT_BASE_URL).strip().rstrip("/") \
            or self.DEFAULT_BASE_URL
        self._proxy = normalize_proxy_address(proxy)
        self.timeout = max(5, min(int(timeout or 30), 120))
        self.request_interval = max(
            self.MIN_REQUEST_INTERVAL, float(request_interval or self.MIN_REQUEST_INTERVAL)
        )
        self._gate = RequestGate.shared(
            "PanHunt",
            f"{self.base_url}|{self._proxy}",
            request_interval=self.request_interval,
            minimum_interval=self.MIN_REQUEST_INTERVAL,
            serial_requests=True,
            max_requests_per_window=self.MAX_REQUESTS_PER_MINUTE,
            request_window_seconds=60.0,
        )
        # 站点自身缓存 5 分钟，本地缓存 15 分钟减少重复请求。
        self._cache = create_platform_ttl_cache(
            "panhunt_search", self.base_url, ttl=15 * 60, maxsize=512
        )
        self._cache_lock = threading.Lock()

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url)

    @staticmethod
    def parse_items(payload: Any) -> List[Dict[str, str]]:
        """解析接口 JSON，仅保留结构完整的条目。"""
        if not isinstance(payload, dict) or not payload.get("ok"):
            raise PanHuntError("PanHunt 接口返回异常")
        items = payload.get("items")
        if not isinstance(items, list):
            raise PanHuntError("PanHunt 接口缺少 items")
        results = []
        for entry in items:
            if not isinstance(entry, dict):
                continue
            url = str(entry.get("url") or "").strip()
            title = html.unescape(str(entry.get("title") or "").strip())
            if not url or not title:
                continue
            results.append({
                "type": str(entry.get("type") or "").strip().casefold(),
                "title": title,
                "url": url,
                "password": str(entry.get("password") or "").strip(),
                "time": str(entry.get("time") or "").strip(),
            })
        return results

    def search(self, keyword: str) -> List[Dict[str, str]]:
        """按关键词搜索，返回全部网盘类型的原始条目。"""
        keyword = str(keyword or "").strip()[: self.MAX_KEYWORD_LENGTH]
        if not keyword:
            return []
        cache_key = keyword.casefold()
        with self._cache_lock:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return [dict(item) for item in cached]

        url = f"{self.base_url}/api/pansou/search?q={quote(keyword)}"
        proxies = normalize_proxies(self._proxy)

        def _requester() -> Any:
            return requests.get(
                url,
                headers=self._HEADERS,
                proxies=proxies,
                timeout=self.timeout,
            )

        try:
            response = gated_request(self._gate, _requester, max_retries=1, initial_delay=2.0)
            if response.status_code != 200:
                raise PanHuntError(f"HTTP {response.status_code}")
            results = self.parse_items(response.json())
        except PanHuntError:
            raise
        except Exception as error:
            raise PanHuntError(f"PanHunt 请求失败: {error}") from error

        with self._cache_lock:
            self._cache[cache_key] = results
        return [dict(item) for item in results]

    def clear_cache(self) -> int:
        with self._cache_lock:
            count = len(self._cache)
            self._cache.clear()
            return count
