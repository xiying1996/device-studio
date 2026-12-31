# 架构概览

CLI / REST / MCP / Web → Application Services → Core → Drivers & Observation Engine。

Core 包含 Device、Resource、Capability、Driver、Session、Event、Run、Artifact、ResourceLock；不依赖 UI 或 Agent。驱动负责连接与控制，Collector 负责采集，Detector 负责候选异常识别，Timeline 统一事件时间与证据引用。

建议目录：src/device_studio/{core,drivers,observation,profiles,testing,storage,security,cli,api,mcp}；tests/{unit,simulation,integration,hardware}；configs；docs/adr；frontend（后续）。

首个垂直切片采用 Mock Driver。单机、本地持久化，优先 JSONL 原始事件与文件证据，SQLite 用于需要查询的运行索引。进程退出后恢复状态时不得把未完成任务标为成功。

组合设备通过 DriverRegistry.for_resources 为所选来源创建独立驱动，单驱动设备复用原有连接模型。
ObservationManager 持有设备锁，每条通道独立持有端点锁、连接和清理，共享运行时钟、事件序号和证据目录。
报告按来源记录覆盖范围及错误，导出按清单校验原文。详见 [ADR 0005](adr/0005-multi-source-observation.md)。

详细接口与约束见 ../SPEC.md。
