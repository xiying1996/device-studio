# Device Studio + Observation Engine 开发任务书 V0.1

## 1. 目标与范围

建设面向 NVR、IPC、DVR 和通用嵌入式 Linux 的统一设备控制、观察与验证基础设施。人和 Agent 共享同一能力接口。长期实现代码修改、构建、设备升级、测试、证据反馈与再次修复的闭环；本项目负责设备侧，不实现 Coding Agent、编译系统或跨网络调度。

原则：CLI First、API First、Observation First、Driver Based、Agent Agnostic、Event Driven、Evidence Based、Local First、Safety First。优先成熟库而非重复实现协议。

## 2. 平台与技术选型

Windows 10/11 为首要主机平台，兼顾后续 Linux。Python 3.11/3.12、Pydantic、asyncio、AsyncSSH、pySerial、Playwright、httpx、FFmpeg、OpenCV、Typer、SQLite、pytest/pytest-asyncio、Ruff、mypy。后续 FastAPI、SSE/WebSocket、FastMCP、Vue 3 + TypeScript、xterm.js；旧 Windows GUI 工具可选 pywinauto。参考 Labgrid 的资源/驱动抽象、LAVA 的任务模型及 Robot Framework 的测试实践，核实许可证。

## 3. 架构

CLI / REST / MCP / Web UI → Application Services → Core → Drivers + Observation Engine → Physical Devices。

Core 不依赖 FastAPI、前端、具体 Agent。Application 包含设备、观察、固件、测试和资源管理。设备协议与型号适配分离。CLI、API、UI 共享后端。默认监听 127.0.0.1。

核心模型：
- Device: id, name, device_type, resources, capabilities, metadata。
- Resource: id, type, config, status；SSH、Serial、Web、HTTP、RTSP、Power、VideoCapture。
- Driver: async connect/disconnect/health_check；实现特定能力。
- Capability: shell.execute、shell.interactive、serial.read/write、device.info/reboot、firmware.upgrade/rollback、web.navigate/screenshot、video.capture、logs.collect、metrics.collect。
- Session: session_id, device_id, driver_id, state, created_at, last_active_at, error。
- DeviceEvent: schema_version, event_id, run_id, device_id, source, event_type, timestamp, severity, payload, artifact_refs；记录采集时间、原始设备时间和顺序。
- ObservationRun、Artifact、TestRun、ResourceLock、Policy。

## 4. Drivers

### SSH (P0)
连接、断开、结构化命令结果（stdout/stderr/exit code）、超时、SFTP、持续日志、交互终端、异常处理、主机身份校验。不得默认关闭主机密钥校验。

### Serial (P0)
枚举 COM 端口、可配置波特率/校验位、原始字节读写、持续采集、时间戳、断开检测、资源独占。阻塞读不得阻塞事件循环；原始字节与解码文本均保留。

### Browser (P0)
Playwright 页面导航、登录、元素定位、输入、截图、DOM、Console、网络失败、JS 异常、Trace。通用驱动不得硬编码厂商选择器，使用设备 Profile。评估 ActiveX/IE 模式/专用插件兼容性；先用本地测试网页验证。

### Firmware (P1)
validate/upgrade/get_progress/verify_version/rollback 接口及状态机。优先正式 CLI/SDK，其次获准 HTTP API、Web 自动化、GUI 自动化。校验目标型号、完整性、权限和独占状态。中断后先核对实际设备状态，不得盲目重试。

### Video (P1)
RTSP、单帧、定时采样、录制、分辨率/帧率、信号异常。后续 HDMI/USB 采集。明确 RTSP、Web 实际渲染及 HDMI 输出是不同观察来源，不能互相替代。

## 5. Observation Engine（核心）

Observation Manager → Collector Registry → Event Normalizer → Event Bus → Detector Registry → Timeline → Evidence Store → Report Generator。

Collector 负责原始采集，提供 start/stop/status/error reporting；并行运行，故障隔离，取消时释放资源。来源：SSH 日志、串口、浏览器 Console/Network、视频、CPU/内存、设备和固件状态。Normalizer 保留原始证据引用，不丢弃原始数据。

Detector 插件：ProcessCrash、KernelPanic、Reboot、WebError、BlackScreen、Freeze、MemoryGrowth。输出 detector_id/version、event_type、confidence（若适用）、reason、threshold、evidence_refs。优先确定性规则，不依赖 LLM。黑屏/静止画面/内存增长是候选异常，需场景校准，不能直接等同缺陷。时间相关性不等同因果。

Timeline 支持按设备、来源、类型、严重度、时间范围过滤；关联原始日志、截图和视频。标记设备时钟误差及来源，采用单调时间测量持续时间。

Evidence Store 每次运行独立目录：
```
artifacts/<run-id>/
  manifest.json
  events.jsonl
  report.json
  report.md
  serial/raw.bin
  serial/serial.log
  ssh/system.log
  browser/console.jsonl
  browser/network.jsonl
  browser/trace.zip
  video/recording.mp4
  video/screenshots/
  metrics/metrics.jsonl
```
原始证据与分析分离。SHA256 校验、容量/时长限制、轮转、保留期、敏感信息处理、受控导出。写入失败或部分采集失败必须显式记录。

目标 API: observation_manager.observe(device_id, duration, sources) → report。报告包含 schema_version、observation_id、device_id、status、duration_seconds、coverage（每个来源的 AVAILABLE/UNAVAILABLE/PARTIAL 等状态）、summary、findings、artifacts。每条 finding 引用原始证据。明确区分未发现异常、发现异常、数据源不可用、数据不足。采集失败不得判为通过。

## 6. 配置与 CLI

YAML 设备配置：schema_version、id、name、type、profile、resources（SSH host/port/credential_ref；Serial port/baudrate；Web url/credential_ref；Video stream_ref）、capabilities、标签、超时及重试。凭据通过系统凭据存储或获准机制管理，不写入 Git。提供仅包含虚构设备的 example 配置。

目标 CLI（尚未实现）：
```
devicectl device list
devicectl device info mock-nvr
devicectl device health mock-nvr
devicectl device validate mock-nvr
devicectl ssh mock-nvr
devicectl exec mock-nvr "uname -a" --json
devicectl serial list
devicectl serial monitor mock-nvr
devicectl web open mock-nvr
devicectl web screenshot mock-nvr
devicectl web console mock-nvr
devicectl observe mock-nvr --duration 10 --sources ssh,serial
devicectl observation list
devicectl observation report <id> --json
devicectl observation timeline <id>
devicectl observation export <id>
devicectl firmware validate <device> <artifact>
devicectl firmware upgrade <device> <artifact>
devicectl firmware version <device>
devicectl test list
devicectl test run <device> live-preview
devicectl test result <id> --json
```
机器调用支持 JSON；stdout 结果、stderr 诊断；退出码明确。早期 CLI 可直接调用 Core，后续持久连接由 daemon 独占管理。

## 7. Test Engine

Python + pytest，暂不设计 DSL。支持 setup/execute/observe/assert/teardown/timeout/artifact collection。结果 PASS/FAIL/ERROR/TIMEOUT/INCONCLUSIVE/SKIPPED。数据不足返回 INCONCLUSIVE。测试过程自动开启 Observation，结果可追溯。设备资源独占，升级异常必须标记设备状态未知，禁止默认自动重试。硬件测试默认关闭。

## 8. REST 与 MCP（后续）

REST: GET /api/v1/devices、GET /api/v1/devices/{id}；POST /api/v1/observations；GET /api/v1/observations/{id}、/events、/report；POST /api/v1/test-runs；GET /api/v1/test-runs/{id}；POST /api/v1/test-runs/{id}/cancel；GET /api/v1/artifacts/{id}。耗时任务返回 Run ID，持久化状态并提供取消。重启后核对状态。

MCP 首批：list_devices、get_device_info、get_device_health、start_observation、get_observation_status/report/timeline、get_device_logs、list_test_cases、run_test_case、get_test_result。后续 capture_screenshot、get_device_metrics、validate_firmware、request_firmware_upgrade、request_device_reboot。所有工具有输入输出 Schema；默认不开放任意 Shell；高风险操作需策略与确认。

## 9. Web UI（后续）

Web UI + Windows Local Daemon。页面：Device Overview、SSH Terminal、Serial Terminal、Browser、Video、Firmware、Observation、Timeline、Test Runs、Artifacts。优先时间线和证据浏览；不重复实现核心能力。后续可用 Tauri/Electron 封装。Windows GUI 自动化需在获准的交互式用户会话运行，不假设系统服务可直接操作桌面。

## 10. 实施与验收

Phase 0：Python 项目骨架、依赖、类型模型、Mock Driver、CLI、测试、Windows 安装说明；无需硬件可运行。

Phase 1：Device/Resource/Driver/Capability Registry、SSH、Serial、资源锁、CLI；连接/超时/断开/多设备隔离和串口独占测试通过。

Phase 2：多源 Observation、Collector、Normalizer、Event Bus、Detector、Timeline、Evidence、JSON/Markdown 报告；支持部分失败、取消、资源释放。首个关键里程碑。

Phase 3：Browser Driver、截图、Console、Network、JS 异常、Trace、Profile；本地测试网页端到端验证。

Phase 4：Video Driver、RTSP、录制、截图、黑屏/卡顿/信号异常；合成测试视频验证阈值和证据。

Phase 5：Firmware、测试引擎、状态机、Mock 升级流程、设备独占、异常恢复；未经授权不升级真实设备。

Phase 6：REST、异步任务、MCP、权限、审计、状态查询和取消。

Phase 7：Web UI、Timeline、Artifact Viewer、终端、测试与升级管理；共享后端。

正式 MVP 仅 Phase 0–3。暂不实现完整 Web UI、分布式调度、多用户、Kubernetes、Redis/Kafka、自动跨网络互通、通用低代码编辑器、厂商特定升级协议、LLM 自动诊断。

## 11. 测试与安全

Unit/Simulation/Integration/Hardware 四层测试。覆盖连接超时、断开、编码错误、写盘失败、取消、并行采集、Collector/Detector 异常、重启、资源冲突、磁盘满、来源缺失、重复提交、进程退出。真实硬件测试显式启用；默认测试不得升级或重启设备。

本地监听、主机身份验证、凭据隔离、访问白名单、资源独占、超时、取消、路径校验、固件型号与完整性检查、审计、存储限额。日志/网页内容是不可信数据，不得作为执行指令。未经授权不向外部模型发送设备数据。不得规避组织网络及进程管理策略。跨隔离环境仅使用经批准的数据交换机制，任务包为校验后的结构化描述，不默认执行任意代码。

## 12. 首次开发任务

仅完成 Phase 0 + Phase 1/2 的 Mock 纵向闭环：
YAML → Registry → Mock SSH + Serial → Parallel Collectors → Event Bus → Detector → Timeline → Evidence Store → JSON/Markdown report。

必须实际运行 device list、observe、observation list/report/timeline。测试模拟 Kernel Panic、事件顺序、证据保存、单 Collector 失败隔离、取消及资源释放。不要开发 Web UI，不虚构真实设备测试结果。交付可运行代码、测试结果、安装/运行说明、进度及下一阶段计划。

最终成功标准：一次标准化调用能够对真实嵌入式设备执行获准操作，采集多源现象，识别候选异常，返回可追溯证据，并支持下一步工程决策。

