# 小米平板 1 的 Windows 15035 内置 Wi‑Fi

**F1 0.2.0.5 候选（12 月 13 日，未签名、未上板）：** 在 0.2.0.4 之上，发包时 SDIO 写本身出错，也不再直接停掉无线。做法照上游 brcmfmac：先中止 F2、终止写帧；控制命令用同一个序号重写，最多共写 3 次；数据帧不重发，这一次发送报失败。连续 8 次写出错，或收拾本身出错，仍然停止，交给 0.2.0.3 的自动重启。F2 不变。[改法、回归与哈希](f1-0.2.0.5/README.md)

**F1 0.2.0.4 候选（12 月 13 日，未签名、未上板）：** 在 0.2.0.3 之上，收包时 SDIO 读本身出错，不再直接停掉无线。做法照上游 brcmfmac：先中止 F2、终止读帧；帧头、控制帧和事件帧请固件重发（NAK），等固件回报处理完再接着读；数据帧和聚合帧丢弃。连续 8 次出错，或 1 秒内等不到回报，仍然停止，交给 0.2.0.3 的自动重启。F2 不变。[改法、回归与哈希](f1-0.2.0.4/README.md)

**F1 0.2.0.3 候选（12 月 12 日，未签名、未上板）：** 在 0.2.0.2 之上改了两处。收包：帧头不可信时终止读帧后继续，整帧内容用不了时丢弃，扫描结果里不合规的单条 BSS 跳过，不再因为一帧出错就停掉整个无线。故障处理：后端停止后释放 F2、报无线关，2/4/8 秒后自动重新下载固件，最多 3 次。F2 不变。[改法、回归与哈希](f1-0.2.0.3/README.md)

**0.2.0.2 候选版：** [SDIO 启动修复、指定内核提交、独立构建命令及离线回归](SDIO-STARTUP.md)。新构建没有上板或进入 Windows；下文保留的是之前版本的背景材料、包路径和运行记录，不能作为新候选的实机结果。

Mocha 使用 Broadcom BCM4354 系列 SDIO，原厂站点固件自报 BCM4354a1。Windows 实现使用 SD 总线的 F1 和 F2 两个功能与原厂固件通信，上层由 Native 802.11 miniport 向 WLAN AutoConfig 注册站点。当前证据包含 ARM32 构建、实际 C 数据面的离线模型和原生 15035 客户端运行。物理平板上的卡枚举、射频扫描、关联、DHCP 和休眠恢复仍待验证。

## 身份与固件

| 项目 | 已核实的值 |
| --- | --- |
| 原厂内核 | MiCode mocha-kk-oss，提交 79b4898e25fe3b506ff902e182b47068598c838a。量产配置启用 BCMDHD、SDIO 和 BCM4354 |
| 原厂系统 | V9.2.4.0.KXFCNEK，Android 4.4.4，包内 metadata 的设备名为 mocha。399040856 字节，ZIP SHA-256 为 b79d2a2a6e4a514a03d3c7d1b57a2562196e7b2a5129260d11057094079cab0b |
| 站点固件 | fw_bcmdhd.bin，529913 字节，4354a1-roml/sdio，7.10.82.48，FWID 01-659c1d58。SHA-256 为 0e8f4f54977e993668f1011b89d1591f26d3c817b0a0f0028e31a83ff850d574 |
| 板级校准 | 3326 字节，SHA-256 为 9851e35538c8f96ca5d91a0d248310f46bfbd5c786c018e749d3733cc5083335。boardtype 0x06db，boardrev 0x1102，sromrev 11，ccode HK |
| 预期 SD 身份 | 公共 CIS MANFID 02d0:4354，F1 控制和背板，F2 FIFO。功能 CIS 可从公共 CIS 继承厂商标识；若自己给出标识则必须相符。这台平板的真实 CIS 待读 |

原厂板文件从工厂分区读取每台设备的 Wi‑Fi MAC。恢复包模板中的 00:90:4c:16:70:01 不能直接用于多台设备。后端接受前端选择的有效单播地址，只覆盖板级校准中这一个值，并在启动时回读 cur_etheraddr。其他射频校准及监管参数保留原值。[小米内核配置](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/arch/arm/configs/mocha_user_defconfig) · [原厂板文件](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/arch/arm/mach-tegra/board-ardbeg-sdhci.c) · [官方恢复包](https://cdnorg.d.miui.com/V9.2.4.0.KXFCNEK/miui_MIPAD_V9.2.4.0.KXFCNEK_97354839c6_4.4.zip) · [本次提取记录](../build/windows-avwifi-15035/wifi/evidence/stock-rom.json)

## 适配器和主控制器的接口

- 板级驱动负责 SDMMC1 0x700b0000、4 位 SDIO、时钟、供电、复位和总线枚举。平台描述使用 PX7 低有效复位、PMIC 32 kHz 时钟、PU5 高有效 HOST_WAKE。主线描述给出了上电后 300 ms 及断电延时 300 µs；小米板文件直接上电等待 100 ms。ACPI 主机标识 MOCH0001 属于控制器。F1 与 F2 分别需要由 Windows sdbus 暴露的功能 PDO 和真实的共同父设备实例。[Mocha 设备树](https://github.com/torvalds/linux/blob/master/arch/arm/boot/dts/nvidia/tegra124-xiaomi-mocha.dts) · [Windows SD 设备标识](https://learn.microsoft.com/en-us/windows-hardware/drivers/install/identifiers-for-secure-digital--sd--devices)
- F2 System 服务匹配 **SD\VID_02D0&PID_4354&FN_2**。F1 Net 由独立的 Native Wi‑Fi miniport 绑定 **SD\VID_02D0&PID_4354&FN_1**。两个服务通过引用 F2 文件对象和内核内部 IRP 通信。F1 比较两个 PDO 的 DEVPKEY_Device_Parent，重复匹配时拒绝启动。F2 的 D0 在线状态、SD 请求、退出及释放共用等待锁。F2 尚未启动时，前端在工作线程等待到达或重试打开。[功能 INF](MochaSdio.inf) · [Windows 传输](sdbus_io.c) · [F2 helper](driver.c)
- 前端先分配清零的 MW_WIN_BUS 并打开 F1/F2，准备每实例校准，调用 mw_start，此后在单个 PASSIVE_LEVEL worker 定期调用 mw_service，串行提交扫描、关联、数据和密钥。目前 worker 主动读取 SDIO 中断状态和邮箱；D0 普通收发不以 PU5 中断送达为前提。PU5 可作为后续平台睡眠唤醒资源。移除时终止新请求、取消并等待工作项、调用 mw_stop，最后释放文件和总线引用。突然移除使用 surprise_removed。回调中的固件数据需在返回前复制。[前端契约](fullmac.h) · [Windows 打开和关闭](sdbus_io.h)
- 初始化检查公共 CIS、ALP、芯片型号和修订，枚举 CR4、D11、SDIO 及 TCM bank 大小。板级 NVRAM 经过 NUL 分隔和长度补码编码，随固件在 CR4 暂停时逐块写入并读回。释放复位后要求 SDPCM v4 ready，再配置 Windows 管理的单站点、事件掩码及实际 MAC。[芯片启动](chip.c) · [背板和 FIFO](wire.c) · [原厂材料编码](prepare_stock.py)
- 关联状态取自 SET_SSID、DEAUTH、DISASSOC 和 LINK 事件。扫描返回原始 IEs、BSSID、SSID、主信道、RSSI、capability 和 beacon interval；原厂 v109 没有 AP TSF，输出会标记未知。OEM wl_assoc_info_t 的 req_len 和 resp_len 均包含固定头，普通请求为 4 字节，重关联请求为 10 字节，应答为 6 字节。mw_assoc_frames 使用固件真实固定字段与配对的原始 IEs 返回帧体。Windows 负责 WPA2-PSK/CCMP 的四步握手，后端在受控端口开放前允许双向 EAPOL，并接收 pairwise/group CCMP 的 TK、RX PN、安装或删除操作。[原厂关联长度处理](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/drivers/net/wireless/bcmdhd/wl_cfg80211.c#L7511-L7565) · [OEM 固定头](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/drivers/net/wireless/bcmdhd/include/wlioctl.h#L799-L806) · [协议实现](fullmac.c)

- 启动后端时将 `allmulti` 设为 32 位小端整数 1，并回读验证。固件由此将多播上送；Windows miniport 依据 NDIS 包过滤器与当前多播地址表决定向上指示哪些帧。每次 WPA2 关联前，以一字节设置并回读 `wsec_restrict=1` 和 `rx_unencrypted_eapol=1`，允许建立密钥所需的 EAPOL 到达 Windows。开放网络清零这两个选项。设置被拒绝、回读过短或值不符，均在提交 SET_SSID 之前返回错误。模型验证主机收发命令和数据路径，真实 4354a1 固件对空口帧的处理仍待上板测量。[原厂组播配置](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/drivers/net/wireless/bcmdhd/dhd_linux.c#L1198-L1227) · [原厂 WPA2 明文与 EAPOL 设置](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/drivers/net/wireless/bcmdhd/wl_iw.c#L2687-L2693) · [原厂读回](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/drivers/net/wireless/bcmdhd/wl_iw.c#L2796-L2802)

## 扫描范围与模式

控制器向 Windows 注册 ERP（2.4 GHz）和 OFDM（5 GHz）。前端把每条扫描请求的 PHY 集合和扫描模式传给 `mw_scan_mode`。单带请求每次都用 `WLC_GET_VALID_CHANNELS`（217）读取卡在当前监管域内的合法信道，再对请求波段取交集并去重。交集为空、答复被截断或固件拒绝查询时，调用直接返回错误。ANY、未限定 PHY、ERP 与 OFDM 均被选中时，原厂总信道数 0 表示让实际卡选择其监管域的全域。前端对自定义每 PHY 扫描参数或显式信道列表返回 `NDIS_STATUS_NOT_SUPPORTED`。[原厂信道查询和 escan 列表编码](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/drivers/net/wireless/bcmdhd/wl_cfg80211.c#L1818-L1898) · [原厂 20 MHz 信道定义](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/drivers/net/wireless/bcmdhd/bcmwifi_channels.h#L82-L119) · [公共 ABI](fullmac.h)

单带请求用固件实际报告的 IOCTL 版本生成小端 20 MHz chanspec。版本 2 的 2.4 GHz 和 5 GHz 基值分别为 `0x1000` 和 `0xd000`，版本 1 的基值为 `0x2b00` 和 `0x1b00`。信道数写入计数字段低 16 位；定向 SSID 按 4 字节边界接在信道表之后。接收端先匹配扫描同步 ID，再按本次实际下发的信道、BSS 主信道和定向 SSID 核对结果。波段或主信道字段相互冲突时，会丢弃这条 BSS 记录。单带扫描也会忽略没有同步 ID 的完成通知。[原厂扫描结构](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/drivers/net/wireless/bcmdhd/include/wlioctl.h#L361-L396) · [原厂 ABI 版本转换](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/drivers/net/wireless/bcmdhd/wl_cfg80211.c#L800-L886)

被动扫描先向 `WLC_SET_PASSIVE_SCAN`（49）提交小端整数 1，再在本次 escan 的 `scan_type` 设置 `WL_SCANFLAGS_PASSIVE`（0x01）。主动和自动扫描均先写 0，再使用标志 0；固件仍执行监管限制。设置失败时不发送 escan。回归在同一张离线模型卡上验证从 5 GHz 被动扫描切回 2.4 GHz 主动扫描，并保存实际请求字节。一次 ERP 扫描只下发 1、6、11，固件模型回送的 5180 MHz 结果被丢弃，只向上层报告信道 6。独立板上的调谐和射频收发仍待测量。[原厂扫描模式命令](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/drivers/net/wireless/bcmdhd/wl_cfg80211.c#L2147-L2155) · [被动扫描标志](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/drivers/net/wireless/bcmdhd/include/devctrl_if/wlioctl_defs.h#L195-L198) · [回放请求和观测结果](../build/windows-avwifi-15035/wifi/evidence/model.json)

## Windows 构建和桌面使用

从工程根目录运行以下命令。构建使用项目现有 LLVM/WDK、ARM32 KMDF 1.21 和 EWDK 17763 的 ARM 静态 SD 总线库。每个 PE 的实际导入与原版 15035 Enterprise 索引 1 的同架构提供方核对。

```sh
python3 wifi/build.py
python3 wifi/model.py
env PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 wifi/guest.py
```

F1 miniport 链接 [MochaFullmac.lib](../build/windows-avwifi-15035/wifi/backend/MochaFullmac.lib) 和 [官方 SDBUS 静态库](../build/windows-avwifi-15035/wifi/references/sdbus.lib)。F2 原始构建以 [MochaSdio.inf](../build/windows-avwifi-15035/wifi/driver/MochaSdio.inf) 与 [MochaSdio.sys](../build/windows-avwifi-15035/wifi/driver/MochaSdio.sys) 交给统一签包阶段。原始构建的 PE 证书目录大小为 0。目标 ARM32 已验证驱动导入、KMDF 入口和本机 NDIS/WLAN 组件，微软 EWDK 源地址和两个库的哈希保存在 [EWDK 记录](../build/windows-avwifi-15035/wifi/evidence/kit-libraries.json)。

完整桌面且 WLAN AutoConfig 已运行时，可无参数打开 [MochaWiFi.exe](../build/windows-avwifi-15035/wifi/desktop/MochaWiFi.exe)，扫描后选择网络；也可列出接口、扫描指定适配器或使用 Windows 保存的配置文件。交互 WPA2 密钥在控制台隐藏输入，临时配置文件只交给 Windows WLAN API。程序等待扫描或连接通知，随后查询当前连接来核对适配器及目标网络。诊断命令 probe 返回 F2 的实际 CCCR/CIS/块长度或 Windows 错误码。

```bat
MochaWiFi.exe interfaces
MochaWiFi.exe scan 1
MochaWiFi.exe connect "Home WiFi" 1
MochaWiFi.exe probe
```

## 可复核结果

| 验证 | 观察 |
| --- | --- |
| 兼容原包 | 15035 Enterprise FileRepository 的 324 个包中未发现该芯片 WLAN 原包。Surface RT 8.0 的 Marvell SD8797 包是 ARMNT 并附有微软硬件兼容发布者签章，其 INF 仅匹配 02df:9129。微软目录精确查询 FN_1 返回 0；FN_2 的 31 项为 21 个 AMD64 和 10 个 x86。此次核验未取得适配 Mocha 的微软签名 ARM32 Wi‑Fi 功能包 |
| 构建 | F2 原始 SYS 共 15360 字节。ARM32 客户端共 12800 字节。两者的指定导入全部可由目标 15035 WIM 的真实二进制提供。F1 后端静态库内含已校验固件与板级模板 |
| 协议模型 | 直接编译和调用产品 C 模块，读写官方 529913 字节固件及 2748 字节每实例 NVRAM，验证启动、错误 CIS 和固件回读、escan、真实布局的正常/拒绝/重关联、双向 EAPOL、CCMP、聚合接收、流控、超时和移除。组播测试覆盖 IPv6 邻居请求与 mDNS 使用的以太网目标地址，普通 WPA2 明文丢弃及 EAPOL 例外由模型模拟。数据及固件回复由离线卡模型产生 |
| 原生 Windows | 私有 15035 ARM32 WinPE、单独临时 FAT、QEMU 无网络。目标客户端实际退出码为 probe 1168（无 F2 接口）、interfaces/scan 1062（WLAN AutoConfig 未运行）。PE 使用来自同版 Enterprise 的 WLAN API。物理 BSSID、无线关联及 IP 地址都尚未测量 |

[Surface 原包 INF、CAT 和 SYS 记录](../build/windows-avwifi-15035/wifi/evidence/surface-rt.json) · [微软目录记录](../build/windows-avwifi-15035/wifi/evidence/ms-catalog.json) · [驱动构建记录](../build/windows-avwifi-15035/wifi/evidence/driver-build.json) · [桌面构建记录](../build/windows-avwifi-15035/wifi/evidence/desktop-build.json) · [实际 C 模型记录](../build/windows-avwifi-15035/wifi/evidence/model.json) · [原生 15035 客户端运行记录](../build/windows-avwifi-15035/wifi/evidence/desktop-guest.json)
