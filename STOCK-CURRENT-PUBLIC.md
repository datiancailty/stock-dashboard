# Dashboard 公开交接 · v2026.12.18.2

F10 查询完整返回后，若实施公告按 `INFO_CODE` 找不到对应行，仍发布原公告，在 `excludedImplementationNotices` 中记录 `f10_implementation_row_missing`，不生成该公告的登记日、除权除息日或派息日。其余公告继续处理。已匹配行的证券身份、公告日期、日期顺序和重复 ID 校验不变，缺失日期不推算。

公告扫描仅对窗口内的直接分红公告核验证券归属，主体不明仍阻止发布。盘后返回的次日记录参与分页、去重和排序校验，不计入当日公告数，也不提前生成日历事件。其他越界日期仍报错。覆盖或实施日期校验失败时，`stages.notices.rawCategory` 与 `[stage] notices` 行的 `raw=` 仅显示白名单内的原因，不输出公告内容。

前瞻分红每天仍取完整分红表、已实施分红表和 F10 派息记录。先从现有私有快照读取上次结果。单股快照不超过 23 天且证据有效时，只查含当天的最近 30 个自然日公告。没有新中报摘要、特别分红或未覆盖的更新报告时，复用原中报依据，与当日表格重新计算；已解析但缺少明确金额的中报也适用，未知金额仍为空。新报告、无有效快照或证据不足时，仅该股回到完整索引与正文核验。旧版只留下定量摘要、无法排除其他被覆盖摘要的快照，首次需补扫该股；使用原有证据字段保留核验结果，不新增数据库表。

已实施分红日更统一使用公开分红表与 F10 派息记录，不再默认额外采集单股实施公告。保留显式指定的全文核验入口；税前人民币金额、实际派息日和覆盖范围校验不变。

Part 0 与其轮询已从前端移除，默认打开 Part 1。Part 1—6 与六阶段日更保留。GitHub Pages 只提供页面；[GitHub Actions](.github/workflows/daily-refresh.yml) 运行公告、行情、技术指标、新闻、前瞻分红和推荐结果，并通过已认证 RPC 发布与读回。公告与前瞻仍独立扫描。 Supabase Auth 和 RLS 约束私有读写。

日更计划为工作日北京时间 16:17（周一至周五 08:17 UTC），实际启动可能延迟。旧 VPS 和 Mac 的 Dashboard 调度均已停用，不作为备用写入者。

[月更目录](.github/workflows/update-catalog.yml)独立于日更：每月北京时间 2 日 04:15 更新 A 股模糊搜索目录 `data/stock-catalog.json`，有变化才提交。

## 日更结果判读

前瞻分红发布、读回均成功且未跳过股票时，运行汇总的 `stages.forward.asOf` 显示全批快照时间（北京时间），不是工作流结束时间或原公告日期。混合发布不提供全批时间。`incrementalCount` 只统计本次按增量完成重算的股票，不含跳过或隔离；`skippedCount` 为本次跳过数，`usableCount` 包含可用的已实施分红或保留值。

前瞻分红的公告索引与选中正文分别以最多 3 个线程采集，结果按原顺序汇总。单股索引或正文的公告传输、响应错误在原有尝试用尽后仅跳过该股，保留已有前瞻快照；其余股票继续处理。整批保留旧值时，运行摘要与 `[stage] forward` 行显示可用的白名单步骤 `step` 与原始类别 `raw`，不转发子进程 stderr。每个日更阶段结束时向 stderr 输出阶段名、状态、错误类别和耗时。`stage_timeout` 表示触及阶段超时；`forward_rpc_result_unknown` 表示前瞻发布或读回结果不明，两者都不能证明数据库未写入。

## 首次配置（仅新部署）

1. 在 Settings → Secrets and variables → Actions → Secrets 设置 `DASHBOARD_USERNAME`、`DASHBOARD_PASSWORD`、`PART4_WRITER_SECRET`、`HITHINK_FINANCE_API_KEY`。`SUPABASE_ANON_KEY` 可选，缺省读取页面公开配置；勿使用 service-role key。
2. 定时开关保持未设，在 `main` 手动运行 **Dashboard daily refresh**。这是真实发布；关注六阶段与健康读回，不把源码发布视为实跑成功。前瞻整批保留仍不发布，单股降级的混合发布不算全量新鲜。
3. 首跑通过后，在 **Variables** 设置 `DASHBOARD_SCHEDULE_ENABLED=true`。上述步骤不用于重复切换现网，也不授权执行线上 SQL、交易任务或恢复旧私有桥。

离线验证：从 `tests/` 运行 Python unittest、`verify_part4_official_announcement_sync.py` 和 Node 测试。浏览器测试仅用合成数据；私有凭据、运行文件和日志不作为构建产物上传。上一版源码回滚点为 `v2026.12.18.1`。
