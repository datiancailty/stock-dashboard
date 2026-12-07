# Dashboard 公开交接 · v2026.12.07.5

`scripts/` 保留运行脚本与运行所需的 schema；公共 HTTP 请求统一由 `dashboard_http.py` 提供。公告仍扫描 34 天，前瞻分红仍独立扫描 2 年。运行包清单已更新；本次仅发布源码，未改 SQL、未部署 VPS。启用混合发布仍需先应用[写入函数迁移](supabase/staged/20261207010000_personal_forward_basis_retention.sql)。

**离线测试入口：** 进入 `tests/` 后运行 `python3 -m unittest discover -p 'test_*.py'`。两个 `verify_*.py` 是可单独运行的离线合同检查。Node 用例为 `test_*.cjs`；浏览器用例需要 Playwright、Chromium 和仓库外的 `DASHBOARD_TEST_OUTPUT`，SQL 用例使用本地 PGlite。VPS 修复用例按[回执](docs/snapshot-delete-where-repair.md)和[白名单](docs/whitelist-sync-repair.md)说明传入对应迁移验证，不连接线上。

## 运行边界（北京时间）

- GitHub Pages 仅托管前端。登录且页面可见时每 15 分钟读取授权 RPC，不执行后台采集。
- VPS 工作日 16:00 执行公告、行情、技术指标、新闻、前瞻分红和推荐结果六阶段日更。各阶段经校验后通过私有 RPC 发布并读回；只有全量新鲜且成功才推进完整成功日期。
- Part0 在工作日 09:40、11:30、15:10 独立同步既有快照，不查询券商或下单。Part3 镜像独立验收；镜像成功不代表分红更新成功，也不构成交易授权。

## 12 月 4 日故障及源码修复

线上旧版因一页公告正文为空，未发布整批前瞻值；其余五个阶段和 Part3 镜像通过。新版对身份匹配但正文为空的页面再取一次；仍无法取得正文时，只跳过该股。其余股票正常更新；跳过的股票保留原前瞻值及原时间，无旧值时标为 `missing`，供页面回退至已确认分红。混合批次发布并读回，不算全量新鲜。
