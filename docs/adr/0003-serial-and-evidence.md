# ADR 0003 本地串口与观察报告可信度

2026-12-30，已采用。补充 ADR 0001 和 0002。

## 本地串口

为让同一观察流程支持 Windows COM 与 POSIX 端口，采用 [pySerial 3.5](https://pypi.org/project/pyserial/)
（BSD）及开发依赖 [types-pyserial](https://pypi.org/project/types-pyserial/)（Apache-2.0）。
使用 [Serial API](https://pyserial.readthedocs.io/en/latest/pyserial_api.html)
和 [list_ports.comports](https://pyserial.readthedocs.io/en/latest/tools.html#serial.tools.list_ports.comports)。
无需额外服务或常驻线程池。

- 显式配置 `serial-console` 才打开本地端口。示例设备仍为 Mock，TCP 串口服务器继续使用
  `telnet-console`。串口配置由 SerialConfig 校验，不接受网络协议字段。
- 端口打开、关闭、读写通过 asyncio.to_thread 执行。读超时 50 ms，单次最多 4096 字节，
  写超时 1 秒。取消时等待当前操作结束再关闭句柄，避免后台线程继续使用已释放的端口。
  操作系统打开端口的耗时仍取决于驱动。读取空字节可表示本轮超时，I/O 异常才关闭连接。
- 观察、健康检查和命令执行共享设备锁目录。观察的进程内排队和文件锁共用一个等待时限。
  本地端口在 POSIX 使用 exclusive=True，Windows 依赖 pySerial 的系统独占打开方式。
  POSIX 独占依赖其他访问者遵守锁。不同设备 ID 指向同一端口时，第二次打开可能直接失败。
- 观察路径不写串口。驱动 API 需声明 serial.write 并取得实际操作授权才能用于写入。
  不增加写入 CLI。打开端口可能改变 RTS/DTR 电平，接入实物前须确认不会触发复位。

## 证据与报告

先写原始证据及 events.jsonl，再按来源累计并向订阅者发布。写入失败会中止该来源，
不产生引用未落盘事件的 finding。其他来源继续工作。检测器或断开失败写入 manifest，
完整采集也降级为 partial。观察期间完全无事件的来源记为 UNAVAILABLE，表示证据不足。

最终通过同目录临时文件替换发布 manifest.json。查询、列表和导出只接受已发布清单的目录，
避免中断写入后展示成功。清单存在仅表示写入流程已结束，读取时尚不自动复核每项哈希。
CLI 保留 partial 返回 0 的已有约定，failed 返回 1。调用方须检查 status、coverage 和 findings。
