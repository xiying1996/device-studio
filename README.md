# Device Studio

Agent-ready embedded device control, observation and automated verification infrastructure.

面向嵌入式设备的本地开发与测试工作台。统一 SSH、串口、Web 和视频观察能力，将设备现象转化为可追溯的结构化证据，供人类开发者和 Coding Agent 使用。

**当前进度**　Mock 多源观察已跑通。Phase 1 已接入 AsyncSSH、Telnet 串口控制台及 pySerial 本地串口。
本地串口在 macOS 虚拟端口验证，原生 Windows 和实体 COM 口待验证。
SSH 已通过本机临时服务验证。Browser、Video 和 Web UI 尚未接入。

## 快速开始

```bash
python3 -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

devicectl --config configs/devices.yaml device list
devicectl --config configs/devices.yaml observe mock-nvr-crash --duration 2 --sources ssh,serial,metrics --lock-timeout 30
devicectl --config configs/devices.yaml observation list
devicectl --config configs/devices.yaml observation report <observation-id>
devicectl --config configs/devices.yaml observation timeline <observation-id>
```

开发检查：

```bash
pytest
ruff check src tests
ruff format --check src tests
mypy
```

`configs/devices.yaml` 仅包含虚构设备，全部由本地 Mock Driver 驱动；真实设备配置不要提交到
Git（`.gitignore` 已忽略 `configs/devices.local.yaml`）。同一设备的观察通过文件锁跨进程独占，
`--lock-timeout` 控制等待时间。

真实设备测试默认关闭，需显式启用：

```bash
DEVICE_STUDIO_HARDWARE_TESTS=1 pytest -q -m hardware
```

## Windows 10/11 快速开始

下列 PowerShell 步骤待原生 Windows 验证。安装 Python 3.11 或 3.12 后，在仓库根目录执行。
若使用 3.11，将第一行的版本改为 `-3.11`。全程直接调用虚拟环境中的程序。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\devicectl.exe device list
.\.venv\Scripts\devicectl.exe serial monitor mock-nvr --duration 2 --json
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check src tests
.\.venv\Scripts\ruff.exe format --check src tests
.\.venv\Scripts\python.exe -m mypy
```

## SSH 观察

单独使用 SSH 时设置 `device_type: ssh`，联合观察使用下文的 `composite`。下方为虚构的只读 SFTP 示例，
请勿把真实主机、密钥、日志或实际命令提交到仓库。使用独立的 `configs/devices.local.yaml`。

```yaml
schema_version: "1.0"
devices:
  - id: example-ssh
    name: Example SSH
    device_type: ssh
    profile: local
    capabilities: [logs.collect]
    resources:
      - id: main
        type: ssh
        config:
          host: example.invalid
          port: 22
          username: example-reader
          known_hosts: /example/known_hosts
          credential_ref: env:DEVICE_STUDIO_SSH_KEY_EXAMPLE
          connect_timeout: 5
          command_timeout: 10
          sftp_log_path: /example/service.log
```

- 通过可信渠道确认主机密钥，填写本机 known_hosts 文件的绝对路径。Windows 使用本机盘符路径。
  不支持跳过主机密钥验证。
- 将环境变量 `DEVICE_STUDIO_SSH_KEY_EXAMPLE` 设置为获准的本地私钥文件绝对路径，文件须限制访问权限。
  变量中只填路径。当前不支持交互式解锁私钥。
- 默认示例只读 SFTP 文件，先读取已有内容，再跟踪追加。需要命令日志流时，将
  `sftp_log_path` 替换为明确获准的固定 `log_command`，两者只能选一个。
- 结构化命令另需声明 `shell.execute` 和配置 `allowed_commands` 字符串列表。
  `exec` 只接受与列表完全一致的命令。只允许信任的配置定义只读命令。
  超时并不能说明远端进程已经停止。

第一条仅校验配置。后两条会连接设备，请在获得授权且完成本地配置后使用。

```bash
devicectl -c configs/devices.local.yaml device validate example-ssh
devicectl -c configs/devices.local.yaml device health example-ssh --json
devicectl -c configs/devices.local.yaml observe example-ssh --duration 10 --sources ssh --json
```

不接触真实设备即可运行 `python -m pytest -q tests/integration/test_ssh.py`。
测试使用临时密钥和回环服务，模拟命令响应与 SFTP 文件追加。

## 本地串口

`devicectl serial list` 查看配置中的端口。`devicectl serial list --local --json` 枚举本机端口，
不会打开端口。以下为虚构的本地配置示例，真实配置仅保存在 `configs/devices.local.yaml`。

```yaml
schema_version: "1.0"
devices:
  - id: example-console
    name: Example console
    device_type: serial-console
    profile: local
    capabilities: [serial.read]
    resources:
      - id: console
        type: serial
        config: {port: EXAMPLE-PORT, baudrate: 115200, parity: N, bytesize: 8, stopbits: 1}
```

将端口及通讯参数替换为已确认的值。打开串口可能改变 RTS/DTR 并触发部分设备复位，
须先确认设备接线和授权。以下第一条命令仅校验配置，第二条会打开端口，限时采集后输出报告。

```bash
devicectl -c configs/devices.local.yaml device validate example-console
devicectl -c configs/devices.local.yaml serial monitor example-console --duration 10 --json
```

`serial monitor` 等价于 `observe <设备ID> --sources serial`。本地串口观察不发送字节。
配置 `nvr`、`ipc`、`dvr` 或 `linux` 时仍使用 MockDriver。
`completed` 表示采集完整，可能仍有异常。自动化调用须检查 `status`、`coverage` 和 `findings`。
`partial` 保持退出码 0，`failed` 返回 1。无清单的未完成目录不进入查询或导出。

## 同一设备的 SSH 和串口联合观察

[双通道示例](configs/composite.example.yaml) 使用虚构端点。先在本机验证示例或运行回环测试。
Windows 请先把示例中的 known_hosts 改为带盘符的绝对路径。

```bash
devicectl -c configs/composite.example.yaml device validate example-dual
python -m pytest -q tests/integration/test_composite.py
```

在 `configs/devices.local.yaml` 中填写已授权的参数。示例的串口为本机 pySerial。
若使用 Telnet 串口服务器，将串口资源替换为以下结构，用已确认的主机和端口替换占位值。

```yaml
- id: console
  type: serial
  driver: telnet-console
  config: {host: console.example.invalid, port: 12345, connect_timeout: 5, probe_newline: false}
```

确认允许连接后，执行以下命令。只指定 `--sources ssh` 时不会打开串口，指定 `--sources serial`
时不会加载 SSH 密钥。`device health` 会尝试两个通道，`exec` 仅使用已授权的 SSH 命令。

```bash
devicectl -c configs/devices.local.yaml device health example-dual --json
devicectl -c configs/devices.local.yaml observe example-dual --sources ssh,serial --duration 10 --json
```

各通道独立连接，就绪后分别计时。总时长可能超过 10 秒。报告中的 `start_offset_seconds` 和
`duration_seconds` 可用于核对实际重叠时段。多源报告的 `overlap_seconds` 给出共同采集时长。两路采集都成功但没有重叠时，状态为 `partial`。
一路中断时，另一路继续采集。相同端点在同一证据根目录
下共享资源锁。更多边界见 [ADR 0005](docs/adr/0005-multi-source-observation.md)。

## 时间线与证据复核

将 `<id>` 替换为报告中的 observation_id。时间范围包含两个端点，需指定时区。
`--source`、`--event-type`、`--severity`、`--start` 与 `--end` 可组合使用。

```bash
devicectl observation timeline <id> --severity critical --json
devicectl observation verify <id> --json
devicectl observation export <id>
```

`verify` 检查文件清单、大小和 SHA256。校验失败返回 1。校验成功仍须检查采集状态和异常项。
清单未签名。导出会同步校验，失败时保留之前的 ZIP。压缩包包含原始证据，尚未自动脱敏。

## 目标平台与结构

- 目标平台：Windows 10/11；Python 3.11/3.12。默认本地运行，不依赖云服务。
- 目录：`src/device_studio/{core,observation,cli.py}`、`tests/{unit,integration}`、`configs/`、
  `docs/`、`docs/adr/`；`artifacts/` 为运行产物，不入库。
- 架构：CLI First → Device Core → Observation Engine → Test Engine → REST/MCP → Web UI。

## 观察输出

省略 `--sources` 时按设备已配置的资源选择来源。一次 `observe` 会在 `artifacts/<run-id>/` 生成：

```text
manifest.json          # 每个文件的 SHA256 与大小，以及采集错误
events.jsonl           # 归一化事件
report.json / report.md
ssh/system.log
serial/raw.bin / serial/serial.log
metrics/metrics.jsonl
```

Phase 0 已实现内核 panic、进程崩溃、重启、内存增长四类确定性候选异常检测。设备原始输出均
被视为不可信数据，不会作为指令执行。

## 阅读顺序

先阅读 [SPEC.md](SPEC.md) 和 [AGENTS.md](AGENTS.md)，再看 [架构](docs/architecture.md)、
[路线图](docs/roadmap.md)、[进度](docs/progress.md) 与 [ADR](docs/adr/0001-mock-vertical-slice.md)。

本仓库仅包含通用设计，不包含任何实际组织的内部代码、设备配置、固件、日志或网络拓扑。真实设备操作须经授权。
