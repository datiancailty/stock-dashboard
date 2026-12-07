# Dashboard 公开交接 · v2026.12.07.6

Part 0 与其轮询已从前端移除，默认打开 Part 1。Part 1—6 与六阶段日更保留。GitHub Pages 只提供页面；[GitHub Actions](.github/workflows/daily-refresh.yml) 运行公告、行情、技术指标、新闻、前瞻分红和推荐结果，并通过已认证 RPC 发布与读回。公告与前瞻仍独立扫描。

## 首次启用

1. 在 Settings → Secrets and variables → Actions → Secrets 设置 `DASHBOARD_USERNAME`、`DASHBOARD_PASSWORD`、`PART4_WRITER_SECRET`、`HITHINK_FINANCE_API_KEY`。`SUPABASE_ANON_KEY` 可选，缺省读取页面公开配置；勿使用 service-role key。
2. 定时开关保持未设，避开旧日更时段，在 `main` 手动运行 **Dashboard daily refresh**。这是真实发布；关注六阶段与健康读回，不把源码发布视为实跑成功。前瞻整批保留仍不发布，单股降级的混合发布不算全量新鲜。
3. 首跑通过后先停旧 VPS 日更，再在 **Variables** 设置 `DASHBOARD_SCHEDULE_ENABLED=true`，启用工作日北京时间 16:00（08:00 UTC）的定时任务。GitHub 的并发组不能锁住旧 VPS，定时触发也可能延迟。此次未操作 VPS、未改或执行线上 SQL，也未接管交易或旧私有桥。

离线验证：从 `tests/` 运行 Python unittest、两个 `verify_*.py` 和剩余 Node 测试。浏览器测试仅用合成数据；私有凭据、运行文件和日志不作为构建产物上传。上一版源码回滚点为 `v2026.12.07.5`。
