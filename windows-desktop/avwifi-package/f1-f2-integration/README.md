# Mocha R6：F1 / F2 签名驱动互通回放

同一 R6 更新 ZIP 中的两份 **NEW** ARMNT SYS 在用户态 Unicorn 中执行。5 个独立场景，21 个由 F1 指令构造和提交的内部 IRP；F2 注册的内部队列回调执行 21 次，F1 注册的上层完成例程执行 21 次。原生 Wi-Fi TX 经 F1、F2 到合成 SD FIFO；RX 从该 FIFO 返回 F1，产生两次逐字节匹配的 NDIS 指示。本结果不是 15035 真机、安装、启动或联网验证。

## 复现

从包含 `mocha-uefi` 的工作区根目录运行：

~~~sh
python3 -B mocha-uefi/windows-desktop/avwifi-package/f1-f2-integration/run.py --check
~~~

[入口](<run.py>) 每次都重新装载两份 SYS、探测 ABI、执行全部路径断言，然后逐字节比较[固化的 JSON 报告](<report.json>)。不指定参数等同于 `--check`；`--write-report` 才会重写本目录的报告。不要用 `-O`。一次生成、另一个进程用 `PYTHONHASHSEED=287` 复跑，均得到：

~~~text
PASS: 5 cases, 21 signed F1 internal IRPs; matched report.json SHA-256 b3639d70aeeda9dc888ed99d17e08a183344e873bc4efd06ca32c4d24f1a81fe
~~~

复现环境：Linux，Python 3.12.3，pefile 2023.2.7，Unicorn 2.1.4，已有的 Ubuntu Clang 18.1.3、WDK 10.0.17763.0 头文件以及 KMDF 1.21 头文件。头文件只用于计算 Thumb/Windows 数据布局和常量，不编译或替代驱动。运行不联网；需保留此工作区的相对结构和已有工具。临时文件在本目录下创建并自动清理。运行时版本、依赖源码散列、WDK 见证与具体 ABI 值写入报告；换版本的报告不保证与此版相同。

| 只读输入（相对 mocha-uefi） | 用途 |
|---|---|
| [Mocha-R6-AVWiFi-Update.zip](<../../../build/windows-avwifi-15035-r6-delta/r6-avwifi-8e2ed51f-r1/Mocha-R6-AVWiFi-Update.zip>) | 整包 SHA-256 `c301e89bcdd83d74a3930d90c8d9315dd1cd55b9ce45a1a7757cd5e79b8e4886`；读取 UPDATE、APPROVAL 以及两份下表指定的 SYS；不采用 rollback。 |
| [HOST-INPUTS.zip](<../../../build/windows-avwifi-15035-r6-delta/r6-avwifi-8e2ed51f-r1-evidence/HOST-INPUTS.zip>) | 仅读取 F1 链接 map 与构建回执；按更新包 APPROVAL 中对应 SHA-256 核验，不从此 ZIP 执行驱动。 |
| [原 F1 回放](<../../../wifi-ndis/model.py>)、[原 F2 Machine](<../f2-signed-replay/machine.py>)、[SD 模型](<../f2-signed-replay/sd_bus.py>)、[生命周期调用器](<../f2-signed-replay/caller.py>) | F1 复用装载、map、分配及 Thumb 调用；不安装旧版会替换 FullMAC 的内部 hook。F2 复用建机、注册/生命周期、WDK 和 SD 边界；不使用旧版构造输入的 `Caller.request/control`。 |

| 执行成员 | 完整 SYS SHA-256 |
|---|---|
| `drivers/f1/MochaWlan.sys` | `e4efb5abe16d4a541c57fd9212351f1e39dc884b4895e47ba57e49c35dd641c3` |
| `drivers/f2/MochaSdio.sys` | `d9b4b170ddf1778ae52db381bf1279eb6967327abd88be5a095f08ddd87a852e` |

两者均为 ARMNT Native PE32 / Thumb，清单版号 `03/01/2017,0.2.0.2`，目标 `Windows 10 Enterprise ARM32 15035`。这里的“签名驱动”指上述已固定散列的原包成员；未进行签名/验签、CAT/证书或系统信任操作。执行前将代码段与原包字节比较，关闭后再次核对各可执行段散列；只将导入、框架表等装载数据接入模型。

## 双方实际做了什么

1. F2 从 PE 入口执行并注册 Add；Add 创建并注册真实接口 GUID 和默认顺序队列，在 `WDF_IO_QUEUE_CONFIG.EvtIoInternalDeviceControl` 写入 Thumb 回调 RVA `0x15a1`。框架模型从配置捕获该指针，不从测试 map 指定它；执行真实 Prepare / D0。F1 从 `mw_win_open` 执行父节点查询、枚举、打开接口、IDENTIFY 配对、F1 SD 初始化及传输函数安装。
2. 两个 PE 的首选基址相同，分别在两个 CPU 上映射代码；F1 堆和当前栈由两 CPU 映射 **同一块** 8 MiB 主机内存。F1 的 `call` 分配 IRP、填下一个栈位置（内部 IOCTL `0x222017`、输入 540 字节、零输出、Type3 指针、FileObject、完成例程）。`IofCallDriver` 的 LR 为 F1 RVA `0x848f`。边界推进该 IRP 的当前栈位置，传给模型框架；未重建请求或拷贝 F1/F2 之间的负载。
3. F2 从刚注册的入口执行；记录入口处 5 个实际参数、`WdfRequestWdmGetIrp` 交还的同一个 F1 IRP、请求返回字段及写入这些字段的 F2 指令。对 FIFO 路径，F2 构造真正的 SD 总线包、bounce、MDL 和下层 IRP。模型仅处理其描述的命令、按 fixture 供给 FIFO/状态；F2 自己的 SDK 完成例程（Thumb RVA `0x2e71`）完成后，F2 代码验证 Information/R5、按需复制 RX 并写请求结果，再完成 WDF 请求。
4. I/O 管理器模型把 WDF 状态写到原 IRP，并在原 F1 栈上调用已注册的 F1 完成例程（Thumb RVA `0x8541`）。是它调用 `KeSetEvent` 并返回 `STATUS_MORE_PROCESSING_REQUIRED`；模型随后返回 `STATUS_PENDING`，F1 自己等待事件、读取状态和释放原 IRP。另有独立的 F1 本地 SD 完成例程（Thumb RVA `0xa951`）。
5. TX 入口是 F1 `StaTransmit`：它解析 NBL、组装 Ethernet/BDC/SDPCM，命中真实 F1 窗口选择与 F2 FIFO；比较 SD MDL 所有字节。RX 入口是 F1 `mw_service`：F1 读并 W1C 应答合成 IRQ，读首段/续段、解码，经 `StaCallbacks` 注册的真实 `StaReceive` 转换为 native Wi-Fi 帧，模型在 NDIS 指示时读取仍有效的 MDL 并比较全部字节。

## 测到的结果

| 场景 | F1 发出的内部 IRP | 可复核结果 |
|---|---:|---|
| `normal_bidirectional` | 9 | 正常配对、使能、TX、RX、禁用并关闭。TX：80 字节 CMD53 byte mode、1024 字节 CMD53 两个 512 字节块，序号 7→8→9。RX：64、64、1024、64 字节（末次为空 FIFO），2 帧逐字节匹配。F1 计数 TX 2/775 Ethernet 字节、RX 2/747 字节。 |
| `tx_short_information` | 4 | 总线收到完整 1024 字节，但报告 Information=1020；外层 WDF 成功，F2/F1 FullMAC 返回 `MW_IO=-1`，F1 NDIS 返回 `0xc0000001`，TX 失败计数加一，序号不动，不计成功字节。 |
| `rx_device_removed` | 4 | 下层报告 `STATUS_DEVICE_REMOVED`、Information=0；外层 WDF 成功，F2/F1 返回 `MW_OFFLINE=-9`。F2 未写 F1 的 RX 负载，哨兵不变，无 NDIS 指示。最终 D0Exit/Release 后，F1 再请求禁用得到 `STATUS_DEVICE_NOT_READY`、无 SD 命令。 |
| `tx_f2_released` | 3 | F1 仍持有同伴文件，F2 已 D0Exit/Release；F1 仍发出真实 TX IRP。F2 返回 `0xc00000a3`，不访问 SD；F1 FullMAC 返回 `-9`，NDIS 返回 `0xc0010011`，序号不动。 |
| `different_parent` | 1 | F2 实际完成 IDENTIFY 并写入 512 字节 parent 字段；F1 发现父节点不同，拒绝打开并归还文件。无 ENABLE、无 FIFO、无 F1 SD 引用。 |

被追踪的文件/设备/SD 引用、池、MDL、IRP、RX NBL、事件等在 5 个场景结束均归零。可正常禁用的路径恢复模型 IOEx/READY=`0x42`；释放后的两条路径仍是 `0x46`，**不能把引用已归还解释为卡已被禁用**。上述计数不包括模型自行拥有的句柄和模拟地址空间。

报告索引：`summary` 是计数；`cases.*.checks` 是各步状态和独立预期散列；`f2_queue_registration`、`requests[]`、`signed_f1_returns`、`text_unchanged` 分别可复核回调注册、逐 IRP 交接、F1 真实函数返回、原可执行段。每个 `requests[]` 中 `f1_changed_fields_previous_instruction_rva` 是只读快照检测的值变化及前一条指令（零到零不推断）；`stores_from_f2_text` 是 F2 实际写了哪些字段/多少个不同字节，相对于其 PE 的写入指令位置。回调指针/返回地址含 Thumb 位，指令位置不含。

## 模型边界与未测项

- 仅在成功发现同伴、获得真实传输回调后预置已关联/已授权的站点与 FullMAC 状态、信用窗口、合成 MAC/BSSID/信道和 SD 核地址。未运行原固件或引导、扫描、认证、密钥协商；这些 fixture 不是硬件观测。
- 模型提供公开的 Windows I/O 管理、KMDF、NDIS 和 SD 总线接口，以及 F1 的窗口/IRQ 寄存器、F2 的 CCCR/CIS/FIFO、内存/事件。未替换双方的请求生成、dispatch、驱动间复制、SD SDK 完成、F1 处理及返回。
- 未测真实 Windows PnP/NDIS、F1 DriverEntry/miniport 注册和发送工作队列/完成通知、物理 IRQ、乱序和并发取消/超时、资源耗尽、多同伴、睡眠唤醒及长期运行；未访问真机、VM、真实卡、独立固件或全局文档。不是安装验证、物理禁用验证或漏洞分析。
