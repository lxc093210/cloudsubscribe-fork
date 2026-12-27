"""分享失效登记表：转存阶段确认失效的分享在 TTL 内跳过解锁与重试。

与具体网盘解耦：键为规范化后的分享链接，任何驱动只需在确认失效时调用
``mark_share_expired``，转存/解锁链路统一用 ``is_share_expired`` 判断。
"""

from hashlib import sha256
from threading import RLock
from typing import Any, Optional
from urllib.parse import parse_qs, urlsplit

from app.log import logger

from .cache import create_platform_ttl_cache

_SHARE_TTL = 24 * 60 * 60
_EXPIRED_CODE_115 = 4100018
# 115 share_snap 实测判定信号（2026-12-14 免登录探针验证）：
#   0 有效；4100010 分享已取消；4100018 分享已过期（转存阶段确认）；
#   4100008 访问码错误；4100012 请输入访问码；990002 参数错误（分享码不存在/格式错）。
# 4100021 为分享审核中（转存成功后出现），不是失效信号，禁止归入失效。
_DEAD_CODES_115 = frozenset({4100010, _EXPIRED_CODE_115})
_ACCESS_CODE_CODES_115 = frozenset({4100008, 4100012})
_INVALID_CODES_115 = frozenset({990002})
_ACCESS_CODE_MARKERS = ("访问码", "提取码", "receive code", "access code")
_PASSWORD_PARAMS = ("password", "receive_code", "pwd", "code")
# 同一分享的常见域名写法归一到同一键，避免换域名后重新解锁
_HOST_ALIASES = {
    "115cdn.com": "115.com",
    "anxia.com": "115.com",
}
_EXPIRED_MARKERS = (
    "过期",
    "失效",
    "取消",
    "删除",
    "不存在",
    "expired",
    "invalid",
    "not found",
    "not exist",
    "cancel",
    "deleted",
)
_SHARE_CONTEXT = ("分享", "链接", "share", "link")

_registry_lock = RLock()
_registry = None


def _registry_cache():
    global _registry
    with _registry_lock:
        if _registry is None:
            _registry = create_platform_ttl_cache(
                "share_expiry",
                maxsize=4096,
                ttl=_SHARE_TTL,
            )
        return _registry


def normalize_share_url(share_url: Any) -> str:
    """把分享链接规范化为不含查询参数/片段的稳定键。"""
    text = str(share_url or "").strip()
    if not text:
        return ""
    try:
        parsed = urlsplit(text)
    except ValueError:
        return text.lower()
    if not parsed.scheme or not parsed.netloc:
        return text.lower()
    host = parsed.netloc.lower()
    host = _HOST_ALIASES.get(host, host)
    path = (parsed.path or "/").rstrip("/") or "/"
    return f"{parsed.scheme.lower()}://{host}{path}".lower()


def mark_share_expired(
        share_url: Any,
        reason: str = "",
        error_code: Optional[Any] = None,
) -> bool:
    """登记已确认失效的分享，返回是否成功写入。"""
    key = normalize_share_url(share_url)
    if not key:
        return False
    cache = _registry_cache()
    if key in cache:
        return True
    cache[key] = {
        "reason": str(reason or ""),
        "error_code": error_code,
    }
    logger.info(
        f"🚫 分享已加入失效黑名单（24小时）：{key}，原因：{reason or error_code or '未知'}"
    )
    return True


def _unusable_key(share_url: Any) -> str:
    """不可用登记键：规范化链接 + 访问码指纹。

    访问码错误只说明「这条链接带的密码不对」，同一分享换正确密码仍可用，
    因此按链接+密码登记，不误伤其他来源给出的正确链接。
    """
    key = normalize_share_url(share_url)
    if not key:
        return ""
    password = ""
    try:
        query = parse_qs(urlsplit(str(share_url or "")).query)
    except ValueError:
        query = {}
    for name in _PASSWORD_PARAMS:
        values = query.get(name) or []
        if values and str(values[0]).strip():
            password = str(values[0]).strip()
            break
    fingerprint = (
        sha256(password.encode("utf-8")).hexdigest()[:12] if password else "nopwd"
    )
    return f"{key}#pwd={fingerprint}"


def mark_share_unusable(
        share_url: Any,
        reason: str = "",
        error_code: Optional[Any] = None,
) -> bool:
    """登记「链接本身不可用」（访问码错误/格式错误），24 小时内跳过。"""
    key = _unusable_key(share_url)
    if not key:
        return False
    cache = _registry_cache()
    if key in cache:
        return True
    cache[key] = {
        "reason": str(reason or ""),
        "error_code": error_code,
        "unusable": True,
    }
    logger.info(
        f"🚫 分享链接已加入不可用黑名单（24小时）：{normalize_share_url(share_url)}，"
        f"原因：{reason or error_code or '未知'}"
    )
    return True


def is_share_unusable(share_url: Any) -> bool:
    """判断链接是否被登记为不可用（访问码/格式问题）。"""
    key = _unusable_key(share_url)
    return bool(key and key in _registry_cache())


def is_share_expired(share_url: Any) -> bool:
    """判断分享是否在有效期内被登记为失效或不可用。"""
    key = normalize_share_url(share_url)
    if not key:
        return False
    cache = _registry_cache()
    return bool(key in cache or _unusable_key(share_url) in cache)


def classify_share_error(error_code: Any = None, message: Any = "") -> str:
    """把分享校验错误归类：dead / access_code / invalid / unknown。

    dead=分享本身已取消/过期/删除；access_code=访问码错误或缺失；
    invalid=分享码不存在/格式错误；unknown=无法判定（调用方应放行或复核）。
    """
    try:
        code = int(error_code or 0)
    except (TypeError, ValueError):
        code = 0
    if code in _DEAD_CODES_115:
        return "dead"
    if code in _ACCESS_CODE_CODES_115:
        return "access_code"
    if code in _INVALID_CODES_115:
        return "invalid"
    text = str(message or "").strip()
    if not text:
        return "unknown"
    lowered = text.lower()
    if any(marker in lowered for marker in _ACCESS_CODE_MARKERS):
        return "access_code"
    if is_expired_share_error(code, text):
        return "dead"
    return "unknown"


def clear_expired_shares() -> None:
    """测试/热重载：清空失效登记。"""
    _registry_cache().clear()


def is_expired_share_error(error_code: Any = None, message: Any = "") -> bool:
    """识别各网盘“分享已过期/失效/取消/删除”类错误。"""
    try:
        if int(error_code or 0) == _EXPIRED_CODE_115:
            return True
    except (TypeError, ValueError):
        pass
    text = str(message or "").strip()
    if not text:
        return False
    lowered = text.lower()
    if not any(marker in lowered for marker in _SHARE_CONTEXT):
        return False
    return any(marker in lowered for marker in _EXPIRED_MARKERS)


def share_error_text(error: Any) -> str:
    """从异常/响应中提取可判定的错误文本。"""
    if error is None:
        return ""
    if isinstance(error, bytes):
        try:
            return error.decode("utf-8", errors="ignore")
        except Exception:
            return ""
    return str(error)


__all__ = [
    "normalize_share_url",
    "mark_share_expired",
    "mark_share_unusable",
    "is_share_unusable",
    "is_share_expired",
    "classify_share_error",
    "clear_expired_shares",
    "is_expired_share_error",
    "share_error_text",
]
