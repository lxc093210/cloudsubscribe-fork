# 补丁 0024：网盘资源页非流行趋势页签不显示已入库（1.7.17.3）

## 现象
流行趋势（tmdb_trending）卡片显示「已入库」绿标；正在热映/热门电影/热门剧集（豆瓣）、每日放送（Bangumi）、本季新番（AniList）全是评分、无绿标（2026-12-28 用户截图）。

## 根因
`api_vue_resource_recommend`（core/api/page.py）的身份补全受 `resolve_identity` 参数控制，默认 False，前端 dist 从不传该参数。TMDB 榜单条目自带 tmdb_id，按 TMDB 查库命中；豆瓣/Bangumi/AniList 条目只有来源原生 ID，而 Emby 库内条目以 TMDB 身份入库，`lookup_media_library_by_douban/bangumi` 按 media_source='douban'/'bangumi' 直查永远匹配不上，in_library 恒 False。

## 修复（后端，page.py 两处）
1. 非 TMDB 源默认 `resolve_identity=True`（在 cache_key 计算之前，缓存键随之区分）。
2. 身份补全循环跳过已有 tmdb_id 的条目，省识别调用。
补全走现有 recognize_media(cache=True)，结果进榜单 5 分钟 TTL 缓存；首次加载某页签会慢一些（逐条识别），之后命中缓存。

## 验证
- py_compile 通过。
- 未部署 NAS、未推 GitHub（待用户批准）。部署后验证：打开正在热映，已入库影片（如泥面人）应显示绿标；接口 /resource/recommend?source=douban_movie_showing 条目 in_library 应有 True。

## 续（1.7.17.4，部署实测后补）
1.7.17.3 部署后接口实测：正在热映 20 条 tmdb_id 仍全空、in_library 0 命中——按豆瓣原生 ID recognize 只回豆瓣身份、不交叉 TMDB。补标题+年份二次识别（与订阅链 _recognize 同款兜底）后升 1.7.17.4。
