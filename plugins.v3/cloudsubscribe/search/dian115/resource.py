"""Dian115 资源详情缓存与分享解锁协议。"""

import threading
import time
from typing import Any, Dict, Optional

from app.log import logger

from .client import Dian115Client, Dian115Error
from .security import share_path
from ...utils.cache import (
    cached_resource_call,
    create_platform_ttl_cache,
    normalize_platform_cache_key,
)


class Dian115ResourceService:
    """负责资源接口及缓存，复用唯一的 Dian115 认证客户端。"""

    _DETAIL_CACHE_TTL = 10 * 60
    _DETAIL_CACHE_LIMIT = 512
    # MADREEL 新站（m.dian115.com）资源 key 改为服务端签发的不透明令牌，
    # 旧 XOR 合成 key 被 resource-detail 以 bad_request 拒绝（fork 补丁 0031）。
    # key 只能从 tmdb/search 返回的 detail_url 取得，按媒体缓存复用。
    _KEY_CACHE_TTL = 6 * 60 * 60

    def __init__(self, client: Dian115Client):
        self._client = client
        self._detail_cache = create_platform_ttl_cache(
            "dian115:resource_details",
            getattr(client, "_email", id(client)),
            maxsize=self._DETAIL_CACHE_LIMIT,
            ttl=self._DETAIL_CACHE_TTL,
        )
        self._detail_locks = tuple(threading.Lock() for _ in range(32))
        self._lock = threading.RLock()
        self._key_cache: Dict[Any, Any] = {}

    def matches_client(self, client: Dian115Client) -> bool:
        return self._client is client

    def clear_cache(self) -> int:
        with self._lock:
            count = len(list(self._detail_cache.items()))
            self._detail_cache.clear()
            self._key_cache.clear()
            return count

    def _request_detail(self, key: str) -> Dict[str, Any]:
        return self._client.request_json(
            "GET",
            "/api/portal/resource-detail",
            f"/r/{key}",
            params={"key": key},
        )

    @staticmethod
    def _key_from_detail_url(value: Any) -> str:
        url = str(value or "").strip()
        if url.startswith("/r/") and len(url) > 3:
            return url[3:].split("?", 1)[0].split("/", 1)[0]
        return ""

    def _resolve_resource_key(
            self,
            tmdb_id: int,
            media_type: str,
            force_refresh: bool = False,
    ) -> str:
        """向服务端获取资源 key（新站 key 不可本地合成，见补丁 0031）。"""
        cache_id = (int(tmdb_id), str(media_type or ""))
        with self._lock:
            cached = self._key_cache.get(cache_id)
            if cached and not force_refresh and cached[1] > time.time():
                return cached[0]
        detail_payload = self._client.request_json(
            "GET",
            "/api/portal/tmdb/detail",
            "/discover",
            params={"tmdb_id": int(tmdb_id), "media_type": media_type},
        )
        detail = detail_payload.get("detail") or {}
        titles = []
        for field in ("title", "original_title"):
            title = str(detail.get(field) or "").strip()
            if title and title not in titles:
                titles.append(title)
        key = ""
        for title in titles:
            for page in (1, 2):
                payload = self._client.request_json(
                    "GET",
                    "/api/portal/tmdb/search",
                    "/discover",
                    params={"q": title, "page": page},
                )
                items = payload.get("items") or []
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    if (
                            int(item.get("tmdb_id") or 0) == int(tmdb_id)
                            and str(item.get("media_type") or "") == media_type
                    ):
                        key = self._key_from_detail_url(item.get("detail_url"))
                        if key:
                            break
                if key or not items:
                    break
            if key:
                break
        if not key:
            # 兜底：resources 关键词列表里按 tmdb_id 匹配 detail_url。
            for title in titles:
                payload = self._client.request_json(
                    "GET",
                    "/api/portal/resources",
                    "/discover",
                    params={"q": title},
                )
                for item in payload.get("items") or []:
                    resource = (item or {}).get("resource") or {}
                    if (
                            int(resource.get("tmdb_id") or 0) == int(tmdb_id)
                            and str(resource.get("media_type") or "") == media_type
                    ):
                        key = self._key_from_detail_url(
                            resource.get("detail_url")
                        )
                        if key:
                            break
                if key:
                    break
        if not key:
            raise Dian115Error(
                f"Dian115 未找到资源地址：tmdb={int(tmdb_id)}，"
                f"type={media_type}",
                code="resource_key_not_found",
            )
        with self._lock:
            self._key_cache[cache_id] = (key, time.time() + self._KEY_CACHE_TTL)
        return key

    def resource_detail(
            self,
            tmdb_id: int,
            media_type: str,
            season: int = 0,
            force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """按 TMDB 媒体标识读取资源及分享列表。"""
        normalized_id = int(tmdb_id)
        normalized_type = str(media_type or "").strip().lower()
        normalized_season = int(season or 0)
        cache_key = normalize_platform_cache_key(
            (normalized_id, normalized_type, normalized_season)
        )

        def load_detail() -> Dict[str, Any]:
            key = self._resolve_resource_key(normalized_id, normalized_type)
            try:
                payload = self._request_detail(key)
            except Dian115Error as error:
                if error.code != "bad_request":
                    raise
                # 缓存 key 可能已被站点轮换：失效后重新向服务端取一次。
                logger.debug(
                    f"Dian115 资源 key 失效，重新获取：tmdb={normalized_id}，"
                    f"type={normalized_type}"
                )
                key = self._resolve_resource_key(
                    normalized_id, normalized_type, force_refresh=True
                )
                payload = self._request_detail(key)
            payload["resource_key"] = key
            payload["resource_path"] = f"/r/{key}"
            return payload

        def log_cache_hit(waited: bool = False) -> None:
            # 仅"等待后命中"值得记录：普通命中属实现细节，避免每条详情刷一行。
            if not waited:
                return
            logger.debug(
                f"Dian115 详情等待后命中缓存：tmdb={normalized_id}，"
                f"type={normalized_type}，season={normalized_season}"
            )

        return cached_resource_call(
            self._detail_cache,
            cache_key,
            load_detail,
            locks=self._detail_locks,
            access_lock=self._lock,
            force_refresh=force_refresh,
            on_hit=lambda _: log_cache_hit(),
            on_wait_hit=lambda _: log_cache_hit(waited=True),
        )

    def client_daily_limit_reached(self) -> bool:
        """站点每日解锁上限今日是否已触发（自维护 fork 补丁 0002）。"""
        return bool(self._client.unlock_daily_limit_reached())

    def unlock_share(
            self,
            share_id: int,
            resource_id: int = 0,
            max_unlock_points: Optional[int] = None,
            tmdb_id: int = 0,
            media_type: str = "",
            season: int = 0,
    ) -> Dict[str, Any]:
        """解锁分享；调用方预算已确认后直接提交解锁请求。"""
        normalized_share_id = int(share_id or 0)
        if normalized_share_id <= 0:
            raise Dian115Error("Dian115 分享 ID 无效")
        if self._client.unlock_daily_limit_reached():
            raise Dian115Error(
                "Dian115 今日解锁额度已用完（站点每日上限），今日内不再尝试解锁",
                code="unlock_daily_limit",
            )
        started = time.monotonic()
        logger.debug(
            f"Dian115 准备获取分享：share_id={normalized_share_id}，"
            f"resource_id={int(resource_id or 0)}，"
            f"预算={max_unlock_points if max_unlock_points is not None else '未限制'}"
        )
        current_path = share_path(normalized_share_id)
        body = {"share_id": normalized_share_id}
        if int(resource_id or 0):
            body["resource_id"] = int(resource_id)
        with self._client._lock:
            self._client._check_cooldown()
            try:
                payload = self._client._unlock_gate.run(lambda: self._client._request_json(
                    "POST", "/api/portal/unlock", current_path, json=body
                ))
            except Dian115Error as error:
                if error.code == "unlock_daily_limit":
                    self._client.note_unlock_daily_limit()
                raise
        unlock = payload.get("unlock") or {}
        already = bool(
            payload.get("already") or payload.get("owner")
            or unlock.get("already") or unlock.get("is_unlocked")
        )
        try:
            # 已解锁响应仍可能携带历史扣费记录，本次读取不再计费。
            actual_points = 0 if already else max(0, int(unlock.get("cost_points") or 0))
        except (TypeError, ValueError):
            actual_points = 0
        if max_unlock_points is not None and actual_points > int(max_unlock_points):
            logger.error(
                "Dian115 实际扣费超过调用方预算："
                f"share_id={normalized_share_id}，实际={actual_points}，"
                f"预算={int(max_unlock_points)}"
            )
        payload["actual_points"] = actual_points
        logger.debug(
            f"Dian115 分享获取完成：share_id={normalized_share_id}，"
            f"actual_points={actual_points}，"
            f"already={already}，"
            f"耗时={time.monotonic() - started:.2f}s"
        )
        with self._lock:
            normalized_type = str(media_type or "").strip().lower()
            if int(tmdb_id or 0) > 0 and normalized_type in {"movie", "tv"}:
                self._detail_cache.delete(
                    normalize_platform_cache_key(
                        (int(tmdb_id), normalized_type, int(season or 0))
                    )
                )
            else:
                self._detail_cache.clear()
        return payload
