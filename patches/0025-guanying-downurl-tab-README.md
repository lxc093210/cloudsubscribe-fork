# 补丁 0025：观影资源接口拆 tab（1.7.17.5）

## 现象
2026-12-28 18:00 全量轮观影搜索失败 16 次、熔断 3 次、零候选，
报错「观影资源获取失败: 资源接口返回异常」；同日 08:00 轮正常。
登录与搜索页均正常，只有取资源环节全灭。

## 根因（实证）
站点当日把详情资源接口拆成 tab 形式：前端 content JS 调用
`/res/downurl/{dir}/{id}?tab=pan`（返回 `{code:200, panlist}`）与
`?tab=bt`（返回 `{code:200, downlist}`），另有 `tab=play`（playlist）。
旧调用不带 tab 只返回裸 `0`（非 JSON 对象），client 判定 code 不在
(0,200) 且无 msg，抛出默认文案「资源接口返回异常」。
最小探测实证（沙丘 mv/EW4G）：不带 tab 返回 `0`；
tab=pan 返回 code 200、parse_panlist 203 条；tab=bt 返回 code 200、
parse_magnets 213 条，与详情页 wp_count/bt_count 一致。

## 修复
`search/guanying/client.py` 的 `get_resources` 分别取 tab=pan 与
tab=bt，合并 panlist/downlist 成旧的整体 payload，下游 parser 不变。
单 tab 失败只记 warning、用另一 tab 结果；两 tab 都失败才抛错，
错误信息带真实 code/msg（不再是无信息量的默认文案）。

## 版本说明
基于 NAS 现行 1.7.17.2 升 1.7.17.5，跳过已回滚的 1.7.17.3/1.7.17.4
（补丁 0024 绿色标签，资源页加载 6–12 秒太卡，用户令回滚）。
本次只同步 guanying/client.py 与 __init__.py 版本号到 NAS，
未带回 0024 的 core/api/page.py 改动；推 GitHub 时 page.py 一并
回退到 NAS 基线，使仓库与 NAS 现行一致（0024 补丁文件保留，可再议）。

## 验证
- 单测 `patches/0025-guanying-tab-test.py` 全过（合并/单 tab 裸 0/
  双失败带 code/参数校验）。
- NAS 部署后容器版本 1.7.17.5，reconcile 注册 cron hour='8,18'，
  无 Traceback；观影端到端搜索「沙丘 (2021)」出候选 10 条。
- 配置未动：juying_query_mode=api、hdhaven_query_mode=web、
  enabled=true、batch_enabled=false、cron 0 8,18。
- 备份：NAS local-plugin-repo/backups/cloudsubscribe-1.7.17.2-pre17175.tgz
  与 package.v3.json.bak-pre17175-20261228。

## 代价
每个详情多一次请求（pan+bt 两次串行，受 RequestGate 限速），
单详情耗时约翻倍；观影整轮时长相应增加，属站点接口变更的必然成本。
