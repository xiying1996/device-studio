# ADR 0001：Phase 0 + Mock Observation 最小纵向闭环

- 日期：2026-12-30
- 状态：已采用
- 范围：Phase 0 与 Phase 1/2 的 Mock 路径

## 背景

需要在不依赖真实硬件的前提下打通
`YAML → Registry → Mock Driver → 多源 Collector → Event Bus → Detector → Timeline → Evidence Store → Report`
的完整链路，并让后续 Agent 可以依据文档和测试继续开发。

## 决策

1. **运行环境**：开发机为 WSL2 Ubuntu 26.04，可用 Python 3.14.4。项目声明
   `requires-python >= 3.11`，本次在 3.14.4 上验证；SPEC 目标的 3.11/3.12 与
   原生 Windows 尚未验证。项目使用独立 `.venv`，依赖通过 `pip install -e ".[dev]"` 安装。
2. **技术栈**：Pydantic v2 定义模型与序列化，PyYAML 解析设备配置，Typer 提供 CLI，
   asyncio 驱动并发采集；pytest / Ruff / mypy 作为质量门禁。暂不引入数据库、Web 框架。
3. **观察执行模型**：`ObservationManager` 在单进程内用 `asyncio.Task` 并行运行各 Collector，
   按截止时间停止；同一设备的观察用进程内 `asyncio.Lock` 串行化。外部取消时先取消并等待
   Collector，再写入 `status=cancelled` 的报告后向上抛出 `CancelledError`。
4. **事件与证据分离**：Collector 把原始输出追加写入 `artifacts/<run-id>/` 下的原始文件，
   同时向 `EventBus` 发布 `DeviceEvent`；事件进入 `events.jsonl`、Timeline 和 Detector。
   Finding 只引用原始证据路径与 event_id，不在报告内嵌入大段原始数据。
5. **完整性**：每次运行末尾生成 `manifest.json`，记录每个已写文件的 SHA256 与大小；
   采集器失败、事件订阅者异常、写盘失败与断连失败都显式记录在 Coverage 或 `manifest.errors`，
   不静默丢弃，也不把失败判为通过。
6. **检测器**：采用确定性文本/阈值规则（KernelPanic、ProcessCrash、Reboot、MemoryGrowth），
   每个 Detector 每次运行最多产出一条 Finding，避免同一异常刷屏。内存阈值仅作为
   需要场景校准的候选信号。不引入 LLM 推断根因。
7. **Mock Driver**：场景由设备配置的 `metadata.scenario` 决定（`normal`、`kernel-panic`、
   `process-crash`、`reboot`、`memory-leak`），输出全部为合成数据；SSH/串口/指标流在
   真实驱动实现前作为 Collector 的稳定接口面。

## 影响

- 真实 SSH/Serial/Browser/Video 驱动可以在不改变 Observation Engine 的前提下接入。
- 当前运行索引通过扫描 `artifacts/` 目录实现，尚未引入 SQLite；运行数量增大后再评估。
- `EventBus` 为进程内实现，不提供跨进程持久订阅。
- 串口原始字节在 `serial/raw.bin`，解码文本在 `serial/serial.log`；SSH 日志当前按行
  写入 `ssh/system.log`，未在原始文件中附加采集时间，时间与顺序由 `events.jsonl` 提供。
