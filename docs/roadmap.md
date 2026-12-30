# Roadmap

- [ ] Phase 0：工程基础、Mock Driver、CLI。
  - [x] 工程骨架、依赖、Pydantic 模型、Mock Driver、CLI、pytest/Ruff/mypy（WSL2 + Python 3.14 验证）
  - [ ] 原生 Windows 10/11 安装说明与实际验证（SPEC 目标平台）
- [ ] Phase 1：Device Core、SSH、Serial、资源锁。
  - [x] Mock SSH/Serial 路径、进程内设备独占锁
  - [x] 真实 telnet 串口控制台驱动与只读观察（实验室设备验证）
  - [x] 跨进程文件锁设备独占、`--lock-timeout`、真实设备只读集成测试开关
  - [ ] 真实 AsyncSSH / pySerial 驱动、SSH 主机身份校验、串口独占与断线检测
- [ ] Phase 2：Observation Engine、事件、检测器、时间线、证据与报告。
  - [x] 多源并行 Collector、EventBus、Detector、Timeline、Evidence Store、JSON/Markdown 报告
  - [x] 部分失败隔离、取消、资源释放、manifest SHA256
  - [x] Coverage 语义：流提前结束 → PARTIAL / UNAVAILABLE
  - [ ] 检测器阈值真实场景校准、SQLite 运行索引（按需）
- [ ] Phase 3：Browser Observation 与本地测试页面。
- [ ] Phase 4：Video Observation。
- [ ] Phase 5：Firmware 与 Test Engine。
- [ ] Phase 6：REST/MCP。
- [ ] Phase 7：Web UI。

当前任务：Phase 0 + Phase 1/2 Mock 最小纵向闭环已完成（WSL2 验证）；
正式 MVP 为 Phase 0–3。每阶段验收标准见 SPEC.md。
