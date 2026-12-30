# Device Studio

Agent-ready embedded device control, observation and automated verification infrastructure.

面向嵌入式设备的本地开发与测试工作台。统一 SSH、串口、Web 和视频观察能力，将设备现象转化为可追溯的结构化证据，供人类开发者和 Coding Agent 使用。

**状态：Phase 0 + Mock Observation 最小纵向闭环已实现（已在 WSL2 + Python 3.14 验证）；真实设备驱动、Browser/Video、Web UI 尚未实现。**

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

## 目标平台与结构

- 目标平台：Windows 10/11；Python 3.11/3.12。默认本地运行，不依赖云服务。
- 目录：`src/device_studio/{core,observation,cli.py}`、`tests/{unit,integration}`、`configs/`、
  `docs/`、`docs/adr/`；`artifacts/` 为运行产物，不入库。
- 架构：CLI First → Device Core → Observation Engine → Test Engine → REST/MCP → Web UI。

## 观察输出

一次 `observe` 会在 `artifacts/<run-id>/` 生成：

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
