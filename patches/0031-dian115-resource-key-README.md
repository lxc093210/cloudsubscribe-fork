# 补丁 0031：Dian115 资源 key 服务端签发适配（1.7.19.5）

## 根因（2027-01-01 实查）

MADREEL 从 madow.tv 迁移到 m.dian115.com 后，资源 key 改为服务端签发的
35 字节不透明令牌（detail_url `/r/<key>`）。插件旧逻辑用 XOR mask 本地
合成 `1|tmdb|movie|<id>|<season>` key，新站 `/api/portal/resource-detail`
一律回 `[bad_request] 资源地址无效`，Dian115 渠道整轮零产出。
登录、积分接口正常；真实 key 调 resource-detail 正常返回 shares。
resource-detail 不接受 tmdb_id/media_type/season 直传参数。

## 修复

- `search/dian115/resource.py`：load_detail 先向服务端取 key——
  `tmdb/detail` 取标题/原名 → `tmdb/search` 按 tmdb_id+media_type 精确
  匹配 detail_url 取 key；未命中兜底 `resources?q=标题` 列表匹配。
  key 按 (tmdb_id, media_type) 缓存 6 小时（TV 一 key 含全部季 shares）；
  resource-detail 回 bad_request 时失效缓存重取一次。
- `dian115_base_url` 配置此前从未传给 Dian115Client（改配置不生效），
  definition.configure_owner/create_client、service 建 client、
  client.matches_config 一并接通。

## 验证

- patches/0031-dian115-resource-key-test.py：mock 客户端回归
  （取 key、缓存、bad_request 重取、未找到报错）。
- 部署后容器内实测 TMDB 438631《沙丘》resource_detail 返回 shares。
