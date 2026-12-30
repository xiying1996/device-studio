# ADR 0002：跨进程设备独占与 Coverage 语义

- 日期：2026-12-30
- 状态：已采用

## 背景

Phase 0 的设备独占只有进程内 `asyncio.Lock`，两个 `devicectl observe` 进程仍可能同时访问同一
串口控制台。另一方面，Collector 在流于截止时间前结束时仍把来源标为 `AVAILABLE`，与实际覆盖
情况不符。

## 决策

1. 使用 `filelock`（4.7.0，MIT）为每个设备在 `artifacts/.locks/<device>.lock` 建锁文件。
   `ObservationManager.observe` 先获取进程内 `asyncio.Lock`，再获取文件锁；获取采用异步轮询，
   不阻塞事件循环。CLI 提供 `--lock-timeout`（默认 30 秒），超时抛出 `DeviceBusyError`，
   退出码 1，且锁失败时不创建 run 目录。
2. 文件锁只做独占，不记录持锁者语义；锁文件名对设备 ID 做字符清洗以防止路径穿越。
3. Collector 流提前结束（有事件）标记 `PARTIAL`，无事件标记 `UNAVAILABLE`；只有持续到截止时间
   才标记 `AVAILABLE`。语义变化会影响 Mock 内核 panic 场景（报告状态变为 `partial`）。
4. 真实设备集成测试放在 `tests/hardware/`，以 `DEVICE_STUDIO_HARDWARE_TESTS=1` 显式启用，
   默认跳过；配置只从 gitignored 的 `configs/devices.local.yaml` 读取。

## 影响

- 同一设备跨进程观察会串行等待，超时可配置；失败时不产生半成品证据目录。
- 报告中的 `partial` 不再等同于“无异常”；summary 明确提示不得视为通过。
- `filelock` 成为运行时依赖；Windows/Linux 的文件锁语义均由该库处理。
- 硬件测试在无本地配置或未启用变量的环境中自动跳过，不改动默认测试行为。
