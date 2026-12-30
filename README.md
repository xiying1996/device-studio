# Device Studio

Agent-ready embedded device control, observation and automated verification infrastructure.

面向嵌入式设备的本地开发与测试工作台。统一 SSH、串口、Web 和视频观察能力，将设备现象转化为可追溯的结构化证据，供人类开发者和 Coding Agent 使用。

**状态：设计阶段，尚未实现。**

## 开始开发

先阅读 [SPEC.md](SPEC.md) 和 [AGENTS.md](AGENTS.md)，按照 [路线图](docs/roadmap.md) 实现 Mock Device 的端到端观察闭环。

目标平台：Windows 10/11；Python 3.11/3.12。默认本地运行，不依赖云服务。

架构：CLI First → Device Core → Observation Engine → Test Engine → REST/MCP → Web UI。

本仓库仅包含通用设计，不包含任何实际组织的内部代码、设备配置、固件、日志或网络拓扑。真实设备操作须经授权。
