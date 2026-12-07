# 当前维护入口

- **活动源码：** `assets/`、`index.html` 为 Part 1—6；`scripts/` 为采集和发布运行代码。
- **构建输入：** Pages 使用 `main` 根目录；日更入口是 `.github/workflows/daily-refresh.yml`，不再打包 VPS 清单。
- **活动旧依赖：** 原日更服务在本次发布中未被停止。Actions 单次实测完成前不切换定时写入者。
- **冻结归档：** 旧 tag、Release、SQL 和历史运维文档用于追溯，不是重新部署或执行迁移的授权。
- **暂停：** AI 自动分析和交易任务不在本工作流内。
- **待观察：** 见[当前公开交接](../STOCK-CURRENT-PUBLIC.md)中的 Secrets、手动实测和定时切换顺序。仅凭发布源码不能确认 GitHub Runner 已写入或读回成功。
