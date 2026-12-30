# Agent 开发规范

先阅读 SPEC.md、docs/architecture.md、docs/roadmap.md、docs/progress.md。

当前任务：Phase 0 + Mock Observation 最小纵向闭环。先检查 Windows/Python 环境、建立工程骨架与 ADR，再实现可运行端到端功能。不要一次性生成所有模块或提前开发 Web UI。

- 优先复用成熟库，核实依赖接口和许可证；新增基础设施需说明必要性。
- 类型注解、明确 Schema、异步取消与资源清理、可追溯原始证据。
- 不假设真实设备协议、凭据、型号、升级流程；缺信息用 Mock。
- 不伪造测试结果；真实硬件测试默认关闭，升级/重启需明确授权。
- 不提交实际组织的源码、网络配置、固件、设备日志、凭据或敏感数据。
- 每阶段实际执行 pytest、Ruff、mypy（如环境可用），报告失败与未执行项。
- 更新 docs/progress.md、docs/known_issues.md、docs/roadmap.md；重要决策写 ADR。
- 保证其他 Agent 可依据文档恢复开发；提交前核查 diff。

