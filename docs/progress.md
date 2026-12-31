# 开发进度

每次更新记录：日期、阶段、完成项、测试命令和结果、未完成项、阻塞、下一步。

## 2026-12-30 — Phase 1 双通道驱动与 Phase 2 证据校验

- 新增 composite 设备，可在同一运行中分别连接 SSH 和本地串口或 Telnet 控制台。
  资源锁按端点生效。任一通道握手慢、认证失败或断开时，其余通道继续采集。
- 记录各来源采集窗口和共同覆盖时长 overlap_seconds。两路各自采集成功但无重叠时报告 partial。
  SSH 和串口按行拼接，事件标出原始字节位置。相同检测器可引用两路证据。
- 时间线支持严重度和带时区的时间范围。新增 observation verify。
  导出按清单流式核验大小及 SHA256，校验失败保留上次导出。
  设计见 [ADR 0005](adr/0005-multi-source-observation.md)。
- macOS arm64，Python 3.11.8 与 3.12.3 分别运行
  `python -m pytest -q -W error`，均为 **120 passed, 1 skipped**。
  首轮严格检查暴露了测试子进程管道未关闭及模拟控制台清理问题，已修复并复测。
  两个环境的 uv pip check 和 mypy 均通过。Ruff 检查与格式检查通过，共 38 个 Python 文件。
  双通道示例通过 device validate，三个 Mock 场景通过 CLI 回读、证据及 ZIP 校验。
- 本轮只使用本机回环服务和伪终端，真实硬件测试关闭。原生 Windows、真实设备联调和交互终端待验证或实现。
  后续补充存储容量限制、日志轮转及导出脱敏。

## 2026-12-30 — Phase 1 AsyncSSH 与只读日志观察

### 完成项

- 新增 `device_type: ssh`、严格的 SSHConfig 与 SSHDriver。使用 AsyncSSH 2.25.0，
  主机密钥必须匹配本地 known_hosts。配置通过环境变量引用密钥文件路径，不在 YAML 中保存私钥。
  接入设备健康检查、白名单命令执行、命令日志流和只读 SFTP 追加采集。
- SSH 采集保存原始字节，事件包含原始文件偏移和长度。处理分片、非 UTF-8 输入、末尾无换行、
  意外断线和取消。未指定来源时默认采集设备已声明的受支持来源。连接失败现在保存 failed 报告。
- README 增加虚构 SSH 示例。依赖、权限与行为说明见 [ADR 0004](adr/0004-ssh-observation.md)。
  硬件串口测试只选择本地串口及 Telnet 控制台，不连接 SSH 设备。

### 实际验证

- macOS arm64，Python 3.11.8 和 3.12.3 两个临时环境分别执行
  `uv pip install --offline -e .`、`uv pip check`、`python -m pytest -q` 和
  `mypy --python-executable <环境中的 Python>`。两个环境均为 **94 passed, 1 skipped**，
  依赖检查通过，mypy 检查 20 个源文件通过。硬件测试保持关闭。
- `ruff check src tests`、`ruff format --check src tests` 通过，共 36 个 Python 文件。
  额外检查 SSH 测试文件时发现共享配置夹具的类型推断问题，补充类型注解后通过。
- `python -m pytest tests/integration/test_ssh.py -W error -q` 在 Python 3.12 上 26 项通过。
  使用本地回环服务和临时密钥，覆盖身份拒绝、握手超时、执行超时、白名单、退出码、日志断线、
  取消重连、SFTP 和 CLI 报告回读。测试服务只返回合成数据。
- 验证 README 两份 YAML 的 device validate，复跑三个 Mock 场景的 CLI、时间线、原始证据 SHA256 和 ZIP 校验，
  并在两个环境运行 `serial monitor mock-nvr`。执行 `git diff --check` 通过。

### 未验证与下一步

未连接真实 SSH、COM 或 Telnet 设备，未在原生 Windows 执行。后续优先验证 SSH 与串口在同一设备上的
联合采集和失败隔离，再补交互终端及 Windows 回归。当前 SFTP 只跟踪同一文件句柄，不处理轮转。

## 2026-12-30 — 观察结果修复与 Phase 1 本地串口

本轮环境为 macOS arm64，临时虚拟环境分别使用 Python 3.11.8、3.12.3。
检查起点为 `1fe21fd`。设计与依赖依据见 [ADR 0003](adr/0003-serial-and-evidence.md)。

### 复现与修复

- Mock 正常场景三源各有 10 条事件，原报告计数为 30、29、28。改为事件成功写盘后按来源计数，
  重新运行得到 10、10、10。取消报告保留已采集数量。
- 模拟事件文件写入失败，修复前仍显示 completed。现将失败归入对应来源，不让检测器引用未落盘事件。
  检测器或断开异常可使运行降级。空流、驱动超时与正常截止分开处理。全源失败返回报告和退出码 1。
- 清单在最后原子发布。清单未写完的目录不能作为完成报告读取。观察的两层锁共用等待时限，
  健康检查及 exec 同样获取设备文件锁。
- 新增 serial-console、serial list --local 与 serial monitor。使用 POSIX 伪终端进行二进制读写、
  端口独占、无数据、异常检测及取消后重连测试，使用模拟异常验证断线处理。没有向实体设备发送数据。
- 补充 README 原生 Windows PowerShell 步骤，待目标系统实际执行。

### 实际验证

- 两个 Python 环境均以 `uv pip install -e .` 安装，`uv pip check` 通过。
  初次安装开发依赖时 mypy 下载超时，改用已安装的 mypy 1.19.1，分别指定目标虚拟环境解释器。
- 两个环境执行 `python -m pytest -q` 均为 **68 passed, 1 skipped**，跳过 hardware。
  `mypy --python-executable <环境中的 Python>` 均通过，检查 19 个源文件。
- `ruff check src tests` 与 `ruff format --check src tests` 通过，共 34 个 Python 文件。
- 实际执行 device list、observe、observation list/report/timeline/export、serial monitor。
  正常、内核 panic、进程崩溃场景分别返回 completed、partial、completed。后两者各有一条对应 finding。
  逐项核对三次运行的来源计数、事件顺序、证据引用、每次 7 个文件的大小和 SHA256 以及 ZIP 完整性。
  仅请求未支持的 web 来源时验证返回 failed 和退出码 1。

### 剩余工作

原生 Windows、实体 COM 与真实拔插测试未执行。下一步优先通过本地测试服务实现 AsyncSSH 和主机身份校验，
继续复用现有观察与锁接口。真实设备配置、操作授权和凭据均不从 Mock 推断。

## 2026-12-30 — 跨进程设备独占、Coverage 语义与真实设备测试开关

### 完成项

- 跨进程设备独占：新增 `core/locks.py`，使用 `filelock`（4.7.0，MIT）在每个设备上持有
  `artifacts/.locks/<device>.lock`。`ObservationManager` 在获得进程内 `asyncio.Lock` 后
  再获取文件锁；CLI `observe` 新增 `--lock-timeout`（默认 30 秒），超时返回退出码 1，
  且不会留下半成品 run 目录。锁文件路径做字符清洗，避免路径穿越。
- Coverage 语义：Collector 流在观察截止时间之前结束时，有事件则标记 `PARTIAL`，
  无事件则 `UNAVAILABLE`，不再标为 `AVAILABLE`。mock 内核 panic 场景现在报告为 `partial`
  （ssh/serial 流在 panic 后提前结束），并给出“不得视为通过”的 summary。
- 真实设备测试开关：新增 `tests/hardware/test_real_consoles.py`，标记 `hardware`，默认跳过；
  设置 `DEVICE_STUDIO_HARDWARE_TESTS=1` 且 `configs/devices.local.yaml` 存在时，对其中每台
  设备做 2 秒只读串口观察。已实际运行并通过。
- 子节点控制台现已处于 `#` 提示符，可登录；三台控制台均已成功只读采集。

### 测试与质量门禁（实际执行）

```text
ruff check src tests              -> All checks passed!
ruff format --check src tests     -> 通过
mypy                              -> Success: no issues found in 18 source files
pytest -q                         -> 48 passed, 1 skipped（hardware 默认跳过）
DEVICE_STUDIO_HARDWARE_TESTS=1 pytest -q -m hardware -> 1 passed
```

### 未完成 / 阻塞

- 真实 SSH 与 pySerial 驱动仍未实现（当前真实设备只有 telnet 串口控制台）。
- 未在真实设备执行任何写入类命令。
- 硬件测试依赖本地 gitignored 配置，CI 环境默认跳过。

### 下一步

1. Phase 1：实现 SSH 驱动（AsyncSSH）或在有 SSH 能力设备上接入；串口独占已由跨进程锁覆盖。
2. Phase 2：检测器阈值用真实场景校准；评估 SQLite 运行索引。
3. 原生 Windows 与 Python 3.11/3.12 复现验证。

## 2026-12-30 — 真实 Telnet 串口控制台驱动（Phase 1 起步）

### 环境

- 实验室设备只开放串口服务器 telnet 控制台（SSH 22 不可达）；真实设备地址与配置仅写在
  被 gitignore 的 `configs/devices.local.yaml`，未进入仓库。
- 当前可访问的控制台：两台处于 root shell；另有一台停在密码提示，未继续连接，等待授权方处理。

### 完成项

- 新增真实驱动 `TelnetConsoleDriver`（`core/telnet_driver.py`）：TCP 连接串口服务器，
  过滤 telnet IAC 协商字节（跨分片、转义、子协商），支持连接超时、断连检测与资源清理；
  可选 `probe_newline` 仅发送回车以唤醒空闲 shell，不发送任何命令。
- DriverRegistry 注册 `telnet-console` 设备类型；可复用现有 Collector / Evidence Store。
- 真实只读观察：对两台可登录控制台执行 `observe --sources serial`，两次均
  `completed`、`serial: AVAILABLE`，证据目录含原始字节、解码文本与 manifest。
- 新增单元测试覆盖 IAC 过滤、分片、驱动流读取、probe 回车、异常与资源清理。

### 测试与质量门禁（实际执行）

```text
ruff check src tests            -> All checks passed!
ruff format --check src tests   -> 通过
mypy                            -> Success: no issues found in 17 source files
pytest -q                       -> 41 passed
```

### 未完成 / 阻塞

- 未对真实设备执行写入类命令（重启/升级/配置修改），只做了只读控制台采集。
- 一台设备控制台停在密码提示，未尝试登录。
- 采集只覆盖串口控制台；真实 SSH、指标与 Web 来源仍为 Mock 或未实现。
- telnet 服务器返回的 ANSI 颜色码在解码文本中保留，尚未做展示层清洗。

### 下一步

1. 在获得授权和凭据后接入其余控制台，并确认是否需要命令级探测。
2. 增加真实串口/SSH 集成测试（显式开关，默认关闭）。
3. 继续 Phase 1：资源独占改为跨进程；Phase 2：Coverage 语义与检测器校准。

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
