# 0022 合并官方 1.7.16+1.7.17（2026-12-28 上线 1.7.17.1）
- 上游 delta 5bb55c9(1.7.15)..7892dbc(1.7.17)，plugins.v2->v3 路径重映射后 git apply --3way；仅 __init__.py 版本号冲突，手动定为 1.7.17.1，plugin_name 保持「网盘订阅助手（自维护）」。
- 内容：聚影 OpenAPI/WebAPI 双模式（默认 web，api 需个人 API Key）、栖影 HDHaven OAuth/OpenAPI 双模式（默认 api，需应用凭证 hda_+Client ID+OAuth 长期 Token hdt_；web 账号密码可手动切换）、无头过盾优化、MoviePilot Lite 兼容、旧签到模式回落、qrcode>=7.4 新依赖。渠道目录重组为 web/ + open/。
- 新增配置项 8 个：juying_query_mode/juying_api_key、hdhaven_query_mode/hdhaven_api_key/hdhaven_client_id/hdhaven_redirect_uri/hdhaven_oauth/hdhaven_access_token；无删除项。注意 hdhaven 默认 api 且无凭证时渠道不可用，部署时把 hdhaven_query_mode 显式设为 web 保持现有账号密码路径，等用户配好 OpenAPI 再切。
- 前端 dist 按上游 frontend 源码 npm build 重打包（39 文件，含 OAuth 授权界面）。
- 保留：PanHunt(0019)、观影 guanying、全源死链检测(0020)、0008/0009/0010/0013/0014/0015-0018；无补丁被上游等效吸收。compileall 过；上游单测 52/54（2 个因本机缺 p115client）；fork 补丁测试 0016-0020 全过。
