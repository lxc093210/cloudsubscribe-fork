# 0023 栖影 HDHaven 安全会话绑定适配（2026-12-28 上线 1.7.17.2）
- 站点 2026-12-26 18:00 起启用 WebCrypto 安全会话绑定，模拟登录每轮报「当前浏览器不支持安全会话绑定，请使用现代浏览器并通过 HTTPS 访问后重试」，整轮零候选（12-26 晚 60 次、12-27 145 次、12-28 早 69 次）。
- 协议（据站点前端 chunk 逆向）：浏览器生成 ECDSA P-256 设备密钥对存 IndexedDB；登录类接口（/api/auth/login 等 6 个）带 X-HDH-Device-Key=base64url(SPKI 公钥)；其余 /api/ 接口（豁免集外）带 X-HDH-Proof=ts.nonce.sig，sig 为私钥对 "METHOD\nPATH\nTS\nNONCE" 的 ECDSA-SHA256 原始 r||s 签名 base64url；409 SESSION_PROOF_CLOCK 带 server_time 时校时重试一次。
- 修复 search/hdhaven/web/client.py：设备密钥生成/持久化（随 hdhaven_auth_session 存 device_key_pem，重置会话保留密钥）、登录与请求自动带签名头、时钟偏移重试；旧持久化会话无设备密钥时迫使重新登录绑定。Turnstile 过盾（外部求解服务优先）不变。
- 背景：栖影 OpenAPI 需永久会员，用户决定不走 API、改回模拟登录；已预填的 client_id/redirect_uri 已删键回退，hdhaven_query_mode=web。
