# 我的分红工具

GitHub Pages 托管 Part 1—6：自选股管理（默认页）、周 BOLL 股息网格、股息率价格网格、分红日历、公告预估、操作与策略。登录、私有读取与保存使用 Supabase Auth、RLS 和窄 RPC。Part 0 看板及其轮询已下线。

[Dashboard daily refresh](.github/workflows/daily-refresh.yml) 在 GitHub Actions 运行六阶段日更（公告、行情、技术指标、新闻、前瞻分红和推荐结果），无需本地配置文件或持久磁盘。工作日北京时间 16:17 对应 `17 8 * * 1-5` UTC，另支持手动运行。GitHub 可能延迟调度。

[月更目录](.github/workflows/update-catalog.yml)独立于日更：每月北京时间 2 日 04:15 更新 A 股模糊搜索目录 `data/stock-catalog.json`，有变化才提交。

旧 VPS 和 Mac 的 Dashboard 调度均已停用，不作为备用写入者。

## 首次配置（仅新部署）

 在仓库 Actions Secrets 设置 `DASHBOARD_USERNAME`、`DASHBOARD_PASSWORD`、`PART4_WRITER_SECRET`、`HITHINK_FINANCE_API_KEY`。可选 `SUPABASE_ANON_KEY`；缺省使用前端公开 anon key。不要把凭据写入仓库、Issue 或日志。

首次配置时保持定时开关关闭，在 `main` 手动运行日更；这会真实写入 Supabase。确认六阶段及读回后，再将仓库 Actions Variable `DASHBOARD_SCHEDULE_ENABLED` 设为 `true`。未启用时仅跳过定时作业。

- [当前交接与测试入口](STOCK-CURRENT-PUBLIC.md) · [维护入口](docs/MAINTENANCE-ENTRY.md)
- [历史策略置信度合同](supabase/contracts/personal-strategy-confidence-contract-v3-manual-runbook.md)：预期 14/14；历史 v2 分析不转换、不回填。

日更不提交交易、不调用 AI 策略生成；本次迁移不改线上 SQL。
