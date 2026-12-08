# 当前项目与发布入口

先读 [当前公开交接](STOCK-CURRENT-PUBLIC.md) 和[维护入口](docs/MAINTENANCE-ENTRY.md)，并核对最新 tag。当前由 Pages 提供 Part 1–6，Supabase 管理登录和私有数据，Actions 负责工作日北京时间 16:17 六阶段日更及独立的 A 股搜索目录月更。旧 VPS 和 Mac 的 Dashboard 调度均已停用，不作为备用写入者。

完整运维交接仅位于用户授权的私有维护归档。历史运维文档、迁移文件和历史失败日志不是当前待办；已经停用的AI/公共数据工作流、策略timer与ARM不得自行恢复。

每次改动同步当前MD；每个Release保留同tag脱敏MD，并核对私有完整交接的hash/证据截止/状态分类。未完成发布后tag与附件读回不得宣称归档成功。私有内容不进入本仓库。使用独立worktree，只stage精确审核路径；不得reset/clean/force push/broad-stage。
