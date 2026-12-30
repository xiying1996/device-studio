# 开发进度

每次更新记录：日期、阶段、完成项、测试命令和结果、未完成项、阻塞、下一步。

## 2026-12-30 — Phase 0 + Mock Observation 最小纵向闭环

### 环境检查

- 主机：Windows 上的 WSL2（Ubuntu 26.04 LTS，内核 6.18），不是原生 Windows 进程环境。
- Python：系统仅有 Python 3.14.4，`ensurepip` 缺失；已安装 `python3-venv` / `python3-pip`
  并创建项目 `.venv`。SPEC 目标的 Python 3.11/3.12 与原生 Windows 未验证。
- 工具：git 2.53.0；项目内安装 pytest、pytest-asyncio、ruff、mypy；无真实设备/串口。
- 互联网可访问 PyPI；GitHub 连接偶发超时后成功。

### 完成项

- 工程骨架：`pyproject.toml`、`src/device_studio/`、`tests/{unit,integration}`、示例配置
  `configs/devices.yaml`（全部为虚构 mock 设备）、`.gitignore`。
- 核心模型：Device / Resource / DeviceEvent / Coverage / Finding / ObservationReport /
  DeviceConfig，Pydantic v2，带 schema_version。
- Device Registry：YAML 加载、重复 ID 检测、字段/能力校验、未知设备错误。
- Mock Driver：SSH 日志、串口字节、指标三条流，按 `metadata.scenario` 合成；命令执行与拒绝
  破坏性命令（`reboot`/`poweroff`）。
- Observation Engine：并行 Collector（ssh / serial / metrics）、EventBus（订阅者故障隔离）、
  确定性 Detector（kernel-panic、process-crash、reboot、memory-growth）、Timeline（来源/
  类型/严重度/时间过滤）、Evidence Store（原始文件、events.jsonl、report.json/md、
  manifest.json + SHA256，显式错误记录）。
- CLI（`devicectl`，亦支持 `python -m device_studio`）：device list/info/validate/health、
  exec、serial list、observe、observation list/report/timeline/export。
- 实际运行一次完整观察（示例配置，mock-nvr-crash，2s，三源）：
  - 状态 `completed`，45 条事件，1 条 `kernel_panic` Finding（critical，证据
    `serial/serial.log`、`serial/raw.bin`），报告目录 `artifacts/<run-id>/` 含 manifest。
  - 另已实际运行 device list、device health、exec、observation list/report/timeline。
- 文档：本进度、known_issues、roadmap、README 与 ADR 0001。

### 测试与质量门禁（实际执行）

```text
.venv/bin/ruff check src tests          -> All checks passed!
.venv/bin/ruff format --check src tests -> 26 files already formatted
.venv/bin/mypy                          -> Success: no issues found in 16 source files
.venv/bin/pytest -q                     -> 34 passed in 2.82s
```

测试覆盖：配置校验与重复 ID、模型/资源校验、检测器正反例与单次去重、时间线过滤、
证据写入/manifest 哈希/写失败显式报错、正常/内核 panic 端到端、未知来源、全源不可用、
单 Collector 失败隔离、取消与资源释放、同一设备观察串行化、CLI 各子命令、zip 导出。
真实硬件测试未执行（默认关闭，符合任务书）。

### 未完成 / 阻塞

- 原生 Windows 安装说明与实际验证未做（当前仅在 WSL2 + Python 3.14 上验证）。
- 真实 SSH、Serial 驱动与资源锁跨进程管理未实现（Mock 替代）。
- Browser/Video/Firmware/Test Engine、REST/MCP、Web UI 未实现（按要求未提前开发）。
- SQLite 运行索引未引入，当前通过扫描 `artifacts/` 目录列出观察。

### 下一步

1. 在 Windows 10/11 + Python 3.11/3.12 上复现安装与测试，补充 Windows 安装说明。
2. Phase 1：接入 AsyncSSH / pySerial 真实驱动，实现主机身份校验、串口独占和断线检测。
3. Phase 2：补齐 Collector 覆盖状态语义与更多确定性 Detector；评估 SQLite 索引。
