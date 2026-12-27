# Mocha 内置扬声器的 Windows 事件通道

12 月 5 日真机上，板载播放端点的公共状态和注册表 DWORD 都是 `0x00000004`（NOTPRESENT）。当时的读取器先检查固定日志文件，收到 Win32 错误 2 后结束。那次测试留下的问题是，Windows 能否按名称读取本次启动已保留的音频事件。[真机记录](<../2026-12-05-passive-state-origin-history.json>)

12 月 5 日 23:22 的合并镜像启动后，平板上已取得这次结果。EventLog 服务运行，通道已启用，日志文件在检查时缺失（错误 2）。随后对 `Microsoft-Windows-Audio/Operational` 的查询返回错误 50（`ERROR_NOT_SUPPORTED`），读取器在枚举第一条事件前结束。`event65=QUERY_FAILED scanned=0 matched=0 shown=0` 和退出码 21 一起说明历史不可读。板载端点两次核对都是 4，照片没有给出写入方或时间。本次会话已完成该项采集。[现场记录](<../2026-12-05-passive-cpu-mp-channel-history.json>)

## 在平板上读取

临时启动[通道诊断 RAM 镜像](<../../build/windows-triad-r7/ram-passive-audio-channel-1/mocha-triad-passive-audio-channel-1.img>)后，在主菜单选 **4 Details**，回车，再选 **8 Audio state origin**，回车。新读取器会打印 `source=LOCAL_CHANNEL Audio/Operational`。拍下服务状态、通道和文件结果、`event65=` 行及退出码。有 `record=` 行时也请保留。重复选择 4 → 8 会显示本次已核验的缓存报告。输出较长时可用主菜单 **7** 查看 RAM 日志。[成品菜单说明](<../audio-channel-field/README.md>)

| 一次读取的结果 | 现场含义 |
| --- | --- |
| `EVENTLOG_UNAVAILABLE`，退出 21 | 已尝试查询本机 EventLog 服务。屏幕会显示查询错误或服务状态。 |
| `channel_file=ABSENT win32=2` | 已逐级检查 RAM 路径，最后的文件在检查时缺失。后面的通道查询仍可返回记录、空结果或错误。 |
| `QUERY_FAILED`，退出 21 | 读取未完成。同一份报告里的错误行指出失败发生在通道配置、RAM 路径检查或 `EvtQuery`。 |
| `SCANNED`，退出 20 | 已读完筛选结果。若 `matched=0`，当时可读的结果里没有该板载播放端点的匹配记录。有匹配时，屏幕按从新到旧给出记录号、UTC FILETIME 和 NewState。 |
| 退出 22 或 23 | 保护条件或状态复核未通过，或等待超过 20 秒。用屏幕结尾的具体原因解释本次运行。 |

读取器在 Windows ARM32 15035 的 X 盘 RAM WinPE 中，先通过拓扑核对板载播放端点，再检查 EventLog 服务状态。服务运行时，它读取 Microsoft-Windows-Audio/Operational 的启用标志及日志路径，验证路径位于 RAM，随后按提供者、事件 65 和版本 0 查询。关闭的通道也可能保留历史记录。程序最多处理 128 条候选，显示至多 16 条精确匹配。遇到第 129 条会报告 `SCAN_LIMIT`。输出前还会复核端点 ID、公共状态和注册表读取结果。[通道代码](<channel.h>) · [筛选与计数](<../audio-state-origin/history.c>) · [端点复核](<../audio-state-origin/reader.c>)

事件 65 记录的是通知时的公共状态。可用记录取决于写入当时的事件启用条件和保留情况。即使观察到 `NewState=4`，状态写入者、先前状态以及构建返回码仍需其他证据。端点是否能激活、音频流能否启动和扬声器是否实际出声，都应以平板实测为准。[15035 状态写入和事件证据](<../audio-state-origin/README.md>)

## 成品与验证

本次镜像为 269,516,800 字节，SHA-256 为 `3f70ded2773031a9923041cc641bd80ff58c7744745c4a49dab2678694ef6cf1`。WIM 中更换了通道读取器和记录其摘要的菜单程序。镜像使用现场的 0.2.0.0 签名声卡驱动和单核固件。启动选项继承自 12 月 5 日的镜像。[成品校验记录](<../../build/windows-triad-r7/ram-passive-audio-channel-1/verification.json>) · [读取器构建记录](<build.json>)

以下命令在工程根目录运行，将当前成品与构建记录核对，并在主机上回放从成品提取的 ARM 程序。Windows 服务、设备拓扑和事件记录均由测试提供。回放覆盖服务停止、通道报告错误 2、读完零条、命中一条、第二次端点检查发现原始状态变化这五种完整流程。另有 96 个通道用例、14 个程序输出用例、14 个板载端点快照用例。对 19 份程序输出逐份核对了菜单接受正确退出码并拒绝错误退出码的行为。[成品回放结果](<packed.json>) · [完整回放脚本](<packed_check.py>) · [通道边界用例](<test_channel.py>)

```sh
/usr/bin/python3 -B triad-r7/audio-channel-source/build.py
/usr/bin/python3 -B triad-r7/audio-channel-source/packed_check.py --image-sha256 3f70ded2773031a9923041cc641bd80ff58c7744745c4a49dab2678694ef6cf1
```
