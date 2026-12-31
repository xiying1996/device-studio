# Roadmap

正式 MVP 包含 Phase 0–3。验收标准见 [SPEC](../SPEC.md)。当前已实现 Mock 纵向闭环，正在推进 Phase 1 与 Phase 2。

- [ ] Phase 0 工程基础与 CLI
  - [x] 项目骨架、模型、Mock Driver、CLI、测试和静态检查
  - [x] Windows PowerShell 安装说明，macOS Python 3.11/3.12 和 WSL2 Python 3.14 分别有验证记录
  - [ ] 原生 Windows 10/11 安装、路径、编码及回归验证
- [ ] Phase 1 设备与驱动
  - [x] YAML 设备注册表、驱动注册、进程内与跨进程设备锁、锁等待超时、多设备隔离
  - [x] Telnet 串口控制台只读采集、硬件测试开关
  - [x] pySerial 本地串口枚举、配置、读写接口、限时采集、虚拟端口独占与释放测试
  - [ ] Windows COM、真实拔插与串口参数验证，经授权后执行
  - [x] AsyncSSH 连接、主机身份校验、外部凭据引用、命令白名单、超时、日志流与只读 SFTP（回环验证）
  - [x] 同设备 AsyncSSH 与 pySerial / Telnet 联合采集、端点独占、按来源选择连接及健康检查（本机模拟验证）
  - [ ] SSH 交互终端、获准实体设备联合观察及原生 Windows 验证
- [ ] Phase 2 Observation Engine
  - [x] 三源并行采集、标准化、事件总线、四类检测器、时间线、SHA256 证据清单、报告和导出
  - [x] 各来源独立计数、提前结束及空流降级、取消清理、写入异常与订阅者失败处理
  - [x] 通道独立连接与故障隔离、覆盖时间、串口分片拼接、跨来源证据引用、时间线筛选及导出校验
  - [ ] 校准检测阈值、设备时钟偏差、容量与保留策略、导出脱敏，按需评估 SQLite 索引
- [ ] Phase 3 Browser Observation 与本地测试页面
- [ ] Phase 4 Video Observation
- [ ] Phase 5 Firmware 与 Test Engine
- [ ] Phase 6 REST/MCP
- [ ] Phase 7 Web UI
