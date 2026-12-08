# Dashboard 公开交接 · v2026.12.08.3

Part 1 自选股改为两行卡片：上方为名称、代码和草稿操作，下方为最新价与当前股息率。只在缺行情或分红时提示「待采集」，不再重复 Part 2、Part 3 的状态和日期。两页网格及分红计算未改。

周 BOLL 网格默认 12 列：现价与股息率合列，三轨合并为位置图；默认四买四卖适配桌面，多档位仅表格内横滚。登录且私有历史就绪后收起两条提示，其他状态保持可见。本次未改分红计算或后台日更。

本版仅调整正式前端展示：六页共用紧凑导航，可展开查看日更六阶段；自选股使用多列卡片，周 BOLL 与股息率网格精简重复口径。操作复盘分为「操作与指令」「全部股票建议」「策略复盘与历史研究」。分红选值、价格计算以及后台日更均沿用上一版。

前瞻分红的公告索引与选中正文分别以最多 3 个线程采集，结果按原顺序汇总。单股索引发生公告传输或响应错误时，仅跳过该股；其余股票继续处理。整批降级时，采集端向 stderr 写入脱敏的原始与映射类别；Actions 父进程不转发子进程 stderr，请在运行摘要查看同一行诊断。每个日更阶段结束时向 stderr 输出阶段名、状态、错误类别和耗时。`stage_timeout` 表示触及阶段超时；`forward_rpc_result_unknown` 表示前瞻发布或读回结果不明，两者都不能证明数据库未写入。

Part 0 与其轮询已从前端移除，默认打开 Part 1。Part 1—6 与六阶段日更保留。GitHub Pages 只提供页面；[GitHub Actions](.github/workflows/daily-refresh.yml) 运行公告、行情、技术指标、新闻、前瞻分红和推荐结果，并通过已认证 RPC 发布与读回。公告与前瞻仍独立扫描。

## 首次启用

1. 在 Settings → Secrets and variables → Actions → Secrets 设置 `DASHBOARD_USERNAME`、`DASHBOARD_PASSWORD`、`PART4_WRITER_SECRET`、`HITHINK_FINANCE_API_KEY`。`SUPABASE_ANON_KEY` 可选，缺省读取页面公开配置；勿使用 service-role key。
2. 定时开关保持未设，避开旧日更时段，在 `main` 手动运行 **Dashboard daily refresh**。这是真实发布；关注六阶段与健康读回，不把源码发布视为实跑成功。前瞻整批保留仍不发布，单股降级的混合发布不算全量新鲜。
3. 首跑通过后先停旧 VPS 日更，再在 **Variables** 设置 `DASHBOARD_SCHEDULE_ENABLED=true`，启用工作日北京时间 16:00（08:00 UTC）的定时任务。GitHub 的并发组不能锁住旧 VPS，定时触发也可能延迟。此次未操作 VPS、未改或执行线上 SQL，也未接管交易或旧私有桥。

离线验证：从 `tests/` 运行 Python unittest、两个 `verify_*.py` 和剩余 Node 测试。浏览器测试仅用合成数据；私有凭据、运行文件和日志不作为构建产物上传。上一版源码回滚点为 `v2026.12.08.2`。
