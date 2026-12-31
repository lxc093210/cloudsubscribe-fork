"""需求驱动的候选预筛、排序与懒解锁门控（补丁 0028）。

设计原则：
- 先算需求（当前缺集/缺整部），候选必须能满足需求才值得解锁；
- 标题/预览能明确解析出集数时，不含缺集的候选直接跳过、零积分；
- 解析不出集数时不猜测，靠排序（已知覆盖优先）+ 连续无收益
  熔断兜底，避免挨个解锁未知候选烧积分；
- 排序纯按质量（画质关键词与体积），积分不参与排序、只管预算上限；
  解锁目标是质量最好的候选，失败才解锁次优；完全同分时免解锁在前。
"""

import datetime
import math
import re
from typing import Any, Dict, Iterable, Optional, Set, Tuple

# 画质关键词权重（标题/标签命中加分，同一组只计最高档）
QUALITY_WEIGHTS = (
    # (正则, 分数, 说明)
    (r"2160p?|4k|uhd", 100, "4K"),
    (r"1080p?", 40, "1080p"),
    (r"720p?", 10, "720p"),
    (r"remux", 60, "REMUX"),
    (r"\biso\b|bdmv|原盘", 50, "ISO原盘"),
    (r"blu-?ray|bdrip|brrip", 30, "BluRay"),
    (r"web-?dl", 20, "WEB-DL"),
    (r"webrip|hdrip", 8, "WEBRip"),
    (r"dolby\s*vision|\bdv\b|杜比视界", 25, "DV"),
    (r"hdr10\+?|\bhdr\b|\bedr\b", 15, "HDR"),
    (r"truehd|atmos|dts-?hd|杜比全景声", 15, "无损音频"),
    (r"ddp|dd\+|eac3|\bdts\b", 5, "DDP音频"),
    (r"简中|简繁|中字|内封|字幕|chs|cht", 10, "中字"),
)
_RESOLUTION_GROUP = (r"2160p?|4k|uhd", r"1080p?", r"720p?")
_AUDIO_GROUP = (r"truehd|atmos|dts-?hd|杜比全景声", r"ddp|dd\+|eac3|\bdts\b")
_SOURCE_GROUP = (r"remux", r"\biso\b|bdmv|原盘",
                 r"blu-?ray|bdrip|brrip", r"web-?dl", r"webrip|hdrip")
_ISO_PATTERN = r"\biso\b|bdmv|原盘"
# 假原盘体积门槛：已知体积低于门槛的 ISO 只按 BluRay 计分
ISO_MIN_SIZE_4K = 30e9
ISO_MIN_SIZE_1080P = 15e9
ISO_DOWNGRADE_SCORE = 30

# 枪版/低质来源：明确命中即跳过解锁（免费候选也降权垫底）
CAM_PATTERN = re.compile(
    r"\b(?:cam|ts|tc|hdcam|hdts|telesync|telecine)\b|枪版|抢先版|影院版",
    re.IGNORECASE,
)

# 未知集数候选的排序惩罚（已知覆盖缺集者优先）
UNKNOWN_EPISODES_PENALTY = 30
# 连续付费解锁无收益熔断阈值（本轮停止继续付费解锁）
MAX_CONSECUTIVE_PAID_NO_GAIN = 2


def _candidate_text(resource: Dict[str, Any]) -> str:
    parts = [
        resource.get("title"), resource.get("name"), resource.get("description"),
        resource.get("resolution"), resource.get("source_type"),
        resource.get("hdr_type"), resource.get("audio_codec"),
        resource.get("subtitle"),
    ]
    tags = resource.get("tags") or []
    if isinstance(tags, (list, tuple)):
        parts.extend(tags)
    file_list = resource.get("file_list") or []
    if isinstance(file_list, (list, tuple)) and file_list:
        parts.append(str(file_list[0]))
    return " ".join(str(p or "") for p in parts)


def is_cam_quality(resource: Dict[str, Any]) -> bool:
    return bool(CAM_PATTERN.search(_candidate_text(resource)))


def quality_score(resource: Dict[str, Any]) -> float:
    """画质分：分辨率/片源各取最高档，其余关键词叠加，体积对数加分。"""
    text = _candidate_text(resource).lower()
    weights = {pattern: score for pattern, score, _ in QUALITY_WEIGHTS}
    size = resource.get("size") or 0
    try:
        size_bytes = float(size)
    except (TypeError, ValueError):
        size_bytes = 0.0
    if size_bytes <= 0:
        # 部分渠道 size 字段为空但标题带体积（[124.54GB] 等）
        match = re.search(r"(\d+(?:\.\d+)?)\s*(tb|gb|mb)\b", text)
        if match:
            factor = {"tb": 1e12, "gb": 1e9, "mb": 1e6}[match.group(2)]
            size_bytes = float(match.group(1)) * factor
    score = 0.0
    for group in (_RESOLUTION_GROUP, _SOURCE_GROUP, _AUDIO_GROUP):
        for pattern in group:
            if re.search(pattern, text, re.IGNORECASE):
                points = weights[pattern]
                if pattern == _ISO_PATTERN and size_bytes > 0:
                    # 假原盘降档：体积明显不够的 ISO 只按 BluRay 计
                    threshold = ISO_MIN_SIZE_4K if re.search(
                        _RESOLUTION_GROUP[0], text, re.IGNORECASE
                    ) else ISO_MIN_SIZE_1080P
                    if size_bytes < threshold:
                        points = ISO_DOWNGRADE_SCORE
                score += points
                break
    grouped = set(_RESOLUTION_GROUP) | set(_SOURCE_GROUP) | set(_AUDIO_GROUP)
    no_sub = bool(re.search(r"no-?sub|无字幕", text, re.IGNORECASE))
    for pattern, points, label in QUALITY_WEIGHTS:
        if pattern in grouped:
            continue
        if label == "中字" and no_sub:
            continue
        if re.search(pattern, text, re.IGNORECASE):
            score += points
    if size_bytes > 0:
        # 1GB≈0 分，每翻倍 +4 分，封顶约 64GB
        score += max(0.0, min(24.0, (math.log2(size_bytes / 1e9)) * 4.0)) \
            if size_bytes >= 1e9 else 0.0
    if is_cam_quality(resource):
        score -= 200
    return score


def unlock_points(resource: Dict[str, Any]) -> int:
    if resource.get("is_unlocked") or str(resource.get("url") or "").strip():
        return 0
    try:
        return max(0, int(resource.get("unlock_points") or 0))
    except (TypeError, ValueError):
        return 0


def needs_paid_unlock(resource: Dict[str, Any]) -> bool:
    return bool(resource.get("need_unlock")) and unlock_points(resource) > 0


_TITLE_EPISODE_PATTERNS = (
    re.compile(r"[Ss](\d{1,2})[Ee]\s*0*(\d{1,4})"
               r"(?:\s*[-~～–—至到]\s*[Ee]?\s*0*(\d{1,4}))?"),
    re.compile(r"(?<!\d)第\s*0*(\d{1,4})"
               r"(?:\s*[-~～–—至到]\s*0*(\d{1,4}))?\s*集"),
    re.compile(r"更新至\s*0*(\d{1,4})\s*集"),
    re.compile(r"(?<![A-Za-z0-9])[Ee][Pp]?\s*0*(\d{1,4})"
               r"(?:\s*[-~～–—至到]\s*[EePp]?\s*0*(\d{1,4}))?(?!\d)"),
)


def title_episodes(title: str, season: Optional[int] = None) -> Set[int]:
    """从标题解析明确集数；解析不出返回空集（不猜测）。"""
    text = str(title or "")
    episodes: Set[int] = set()
    season_pattern = _TITLE_EPISODE_PATTERNS[0]
    for match in season_pattern.finditer(text):
        if season is not None and int(match.group(1)) != int(season):
            continue
        start, end = int(match.group(2)), int(match.group(3) or match.group(2))
        if start <= end and end - start <= 999:
            episodes.update(range(start, end + 1))
    rest = season_pattern.sub(lambda m: " " * len(m.group(0)), text)
    for pattern in _TITLE_EPISODE_PATTERNS[1:]:
        for match in pattern.finditer(rest):
            if pattern is _TITLE_EPISODE_PATTERNS[2]:
                episodes.update(range(1, int(match.group(1)) + 1))
                continue
            start = int(match.group(1))
            end = int(match.group(2) or start)
            if start <= end and end - start <= 999:
                episodes.update(range(start, end + 1))
    for match in re.finditer(r"全\s*0*(\d{1,3})\s*[话話集]", rest):
        total = int(match.group(1))
        if 0 < total <= 200:
            episodes.update(range(1, total + 1))
    return {ep for ep in episodes if ep > 0}


def known_episodes(resource: Dict[str, Any],
                   season: Optional[int] = None) -> Set[int]:
    """候选已知集数：预览集数 ∪ 标题集数 ∪ 文件列表集数。"""
    episodes: Set[int] = set()
    preview = resource.get("preview_episodes") or {}
    if isinstance(preview, dict):
        if season is not None:
            values = preview.get(str(season), preview.get(season, []))
            iterable = [values]
        else:
            iterable = list(preview.values())
        for values in iterable:
            for value in values or []:
                try:
                    episodes.add(int(value))
                except (TypeError, ValueError):
                    continue
    episodes |= title_episodes(
        " ".join(str(resource.get(k) or "") for k in
                 ("title", "name", "description", "episode_range")),
        season,
    )
    file_list = resource.get("file_list") or []
    if isinstance(file_list, (list, tuple)):
        for name in file_list[:200]:
            episodes |= title_episodes(str(name), season)
    return {ep for ep in episodes if ep > 0}


_COMPLETE_TITLE_RE = re.compile(
    r"[Ee]\s*0*\d{1,4}\s*[-~～–—至到]\s*[Ee]?\s*0*\d{1,4}"
    r"|更新至\s*0*\d{1,4}\s*集|全\s*0*\d{1,3}\s*[话話集]"
    r"|第\s*0*\d{1,4}\s*[-~～–—至到]\s*0*\d{1,4}\s*集"
)


def episodes_knowledge(resource: Dict[str, Any],
                       season: Optional[int] = None):
    """返回 (已知集数, 是否完整)。

    预览集数（渠道文件列表/元数据）视为完整；标题显式范围/更新至/
    全N集视为完整；标题只有单个集号视为不完整（可能是合集包）。
    """
    known = known_episodes(resource, season)
    preview = resource.get("preview_episodes") or {}
    has_preview = isinstance(preview, dict) and any(
        preview.get(str(season), preview.get(season, []))
        if season is not None else preview.values()
    )
    title = " ".join(str(resource.get(k) or "") for k in
                     ("title", "name", "description", "episode_range"))
    complete = bool(has_preview or _COMPLETE_TITLE_RE.search(title))
    return known, complete


def candidate_score(resource: Dict[str, Any],
                    missing: Optional[Iterable[int]] = None,
                    season: Optional[int] = None) -> float:
    """综合分：纯质量分 - 未知集数惩罚 + 缺集覆盖加分。

    积分不参与排序（只管预算上限）：解锁目标是质量最好的候选。
    """
    score = quality_score(resource)
    if missing is not None:
        missing_set = {int(ep) for ep in missing}
        known = known_episodes(resource, season)
        if known:
            covered = known & missing_set
            score += min(30, len(covered) * 5)
        else:
            score -= UNKNOWN_EPISODES_PENALTY
    return score


def sort_candidates(resources, missing=None, season=None):
    """按质量分降序；完全同分时免解锁在前，其余保持原序。"""
    indexed = list(enumerate(resources or []))
    indexed.sort(key=lambda pair: (
        -candidate_score(pair[1], missing, season),
        1 if needs_paid_unlock(pair[1]) else 0,
        pair[0]))
    return [resource for _, resource in indexed]


class UnlockGate:
    """懒解锁门控：需求复核 + 连续无收益熔断。

    每个候选解锁前调用 check()；候选处理完后调用 record() 告知
    是否付费解锁、需求是否有进展（缺集减少/电影转成）。
    """

    def __init__(self, max_consecutive_no_gain: int =
                 MAX_CONSECUTIVE_PAID_NO_GAIN):
        self.max_consecutive_no_gain = max(1, int(max_consecutive_no_gain))
        self.consecutive_no_gain = 0
        self.paid_unlocks = 0
        self.skipped = 0

    def check(self, resource: Dict[str, Any],
              missing: Optional[Iterable[int]] = None,
              season: Optional[int] = None) -> Tuple[bool, str]:
        """返回 (是否放行, 跳过原因)。免费/直链候选只做需求预筛。"""
        if is_cam_quality(resource):
            self.skipped += 1
            return False, "标题为枪版/低质来源"
        if missing is not None:
            missing_set = {int(ep) for ep in missing}
            if not missing_set:
                self.skipped += 1
                return False, "需求已满足"
            known, complete = episodes_knowledge(resource, season)
            # 付费解锁严格预筛：已知集数不含缺集就不花积分；
            # 免费候选只在集数知识完整时才跳，避免标题只写 E01 的
            # 合集包被误杀（跳过免费候选的代价是漏转存）。
            if known and not (known & missing_set) and \
                    (complete or needs_paid_unlock(resource)):
                self.skipped += 1
                return False, (
                    f"已知集数 {sorted(known)[:8]} 不含当前缺集"
                )
        if needs_paid_unlock(resource) and \
                self.consecutive_no_gain >= self.max_consecutive_no_gain:
            self.skipped += 1
            return False, (
                f"连续 {self.consecutive_no_gain} 次付费解锁无收益，"
                "本轮停止付费解锁"
            )
        return True, ""

    def record(self, resource: Dict[str, Any], gained: bool) -> None:
        if not needs_paid_unlock(resource):
            return
        if resource.pop("_unlock_verification_failed", False):
            # 验证类失败（补丁 0030）：求解器没拿到 token、解锁请求
            # 未发出、未花积分，不计入无收益熔断，也不算一次付费解锁。
            # 标记由渠道在解锁失败时写到候选 dict 上，结算时取走。
            return
        self.paid_unlocks += 1
        if gained:
            self.consecutive_no_gain = 0
        else:
            self.consecutive_no_gain += 1


def aired_episode_cap(mediainfo: Any, season: Optional[int],
                      today: Optional[datetime.date] = None) -> Optional[int]:
    """从 mediainfo 的逐集播出日期推断已播集数上限；无可靠数据返回 None。

    只认带 air_date 的逐集清单（season_info.episodes / episodes_detail），
    不用总集数猜测，避免把未播集算成缺集或把已播集误杀。
    """
    if mediainfo is None or season is None:
        return None
    today = today or datetime.date.today()
    candidates = []
    for item in getattr(mediainfo, "season_info", None) or []:
        number = item.get("season_number") if isinstance(item, dict) \
            else getattr(item, "season_number", None)
        if int(number or 0) != int(season):
            continue
        episodes = item.get("episodes") if isinstance(item, dict) \
            else getattr(item, "episodes", None)
        candidates.extend(episodes or [])
    candidates.extend(getattr(mediainfo, "episodes_detail", None) or [])
    aired = []
    seen_dates = False
    for episode in candidates:
        if isinstance(episode, dict):
            number = episode.get("episode_number")
            air_date = episode.get("air_date")
            ep_season = episode.get("season_number", season)
        else:
            number = getattr(episode, "episode_number", None)
            air_date = getattr(episode, "air_date", None)
            ep_season = getattr(episode, "season_number", season)
        if int(ep_season or season) != int(season):
            continue
        if not air_date:
            continue
        seen_dates = True
        try:
            parsed = datetime.date.fromisoformat(str(air_date)[:10])
            number = int(number)
        except (TypeError, ValueError):
            continue
        if parsed <= today and number > 0:
            aired.append(number)
    if not seen_dates:
        return None
    return max(aired) if aired else 0
