"""PanHunt 搜索服务：只取 115 结果，转换为统一资源记录。"""

import re
from typing import Any, Dict, List, Optional

from app.log import logger
from app.schemas.types import MediaType

from .client import PanHuntClient, PanHuntError
from ..magnet import clear_cache, media_titles, normalize_magnets, parse_size_str
from ..matching import extract_season, extract_year, resource_title_matches
from ..types import append_share_password, resource_type_from_url
from ...core.search import SearchQuery

_TITLE_SIZE_RE = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)\s*(PB|TB|GB|MB|KB|B|[PTGM])(?![A-Za-z])",
    re.I,
)


def _explicit_size_bytes(value: Any) -> int:
    """仅解析标题中带容量单位的数值，避免把年份或 4K 当成字节数。"""
    matched = _TITLE_SIZE_RE.search(str(value or ""))
    if not matched:
        return 0
    number, unit = matched.groups()
    normalized_unit = unit.upper()
    if len(normalized_unit) == 1:
        normalized_unit += "B"
    return parse_size_str(f"{number} {normalized_unit}")


class PanHuntSearchService:
    """按订阅片名搜索 PanHunt，仅保留 115 分享。"""

    # 限流自律：每个订阅最多试两个标题，避免全量轮次打满站点配额。
    MAX_KEYWORDS = 2

    def __init__(self, client: PanHuntClient, result_limit: int = 20):
        self._client = client
        self._result_limit = max(1, int(result_limit or 20))

    def search(self, query: SearchQuery) -> List[Dict[str, Any]]:
        mediainfo = query.mediainfo
        if not mediainfo:
            return []
        titles = media_titles(mediainfo)
        if not titles:
            return []
        expected_year = extract_year(getattr(mediainfo, "year", None))
        limit = query.result_limit or self._result_limit

        collected: List[Dict[str, Any]] = []
        seen_urls = set()
        for keyword in titles[: self.MAX_KEYWORDS]:
            try:
                entries = self._client.search(keyword)
            except PanHuntError as error:
                # 失败静默：不拖垮整轮搜索，其余渠道照常产出。
                logger.debug(f"PanHunt 搜索 [{keyword}] 失败，跳过：{error}")
                continue
            except Exception as error:
                logger.debug(f"PanHunt 搜索 [{keyword}] 异常，跳过：{error}")
                continue
            for item in entries:
                if item.get("type") != "115":
                    continue
                raw_url = str(item.get("url") or "").strip()
                if not raw_url or raw_url in seen_urls:
                    continue
                # 双保险：链接域名也必须是 115 系，防止上游类型标注错误。
                if resource_type_from_url(raw_url) != "115":
                    continue
                title = str(item.get("title") or "").strip()
                if not resource_title_matches(title, titles, expected_year):
                    continue
                candidate_season = extract_season(title)
                if query.media_type == MediaType.TV and query.season:
                    if candidate_season is not None and candidate_season != query.season:
                        continue
                elif query.media_type == MediaType.MOVIE and candidate_season is not None:
                    continue
                if query.media_type == MediaType.MOVIE and expected_year:
                    candidate_year = extract_year(title)
                    if candidate_year and candidate_year != expected_year:
                        continue
                seen_urls.add(raw_url)
                collected.append({
                    "resource_id": f"panhunt:{raw_url}",
                    "title": title,
                    "url": append_share_password("115", raw_url, item.get("password") or ""),
                    "resource_type": "115",
                    "size": _explicit_size_bytes(title),
                    "source": "panhunt",
                    "source_url": f"{self._client.base_url}/search?q={keyword}",
                    "identity_verified": True,
                    "target_season": query.season,
                    "update_time": item.get("time") or "",
                    "description": "PanHunt 聚合",
                })
            if len(collected) >= limit:
                break

        # 大文件优先；同尺寸时新分享优先（稳定排序两遍）。
        collected.sort(key=lambda item: str(item.get("update_time") or ""), reverse=True)
        collected.sort(key=lambda item: -int(item.get("size") or 0))
        return normalize_magnets(collected[:limit], "panhunt")

    def clear_cache(self) -> int:
        return clear_cache(self._client)
