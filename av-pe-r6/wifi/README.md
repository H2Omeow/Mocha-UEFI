# Mocha R6：ARM32 15035 PE 板载 Wi-Fi 现场验收

只交付无参数控制台 [WIFICHECK.EXE](WIFICHECK.EXE)。这是局域网收发验收，不是安装程序，也不测互联网、吞吐、休眠或重连。本轮没有访问平板、TF 卡、无线网络，没有启动 Windows 或 VM。**板上联网尚未验收。**

## 现场

1. 在自己的受控局域网开启测试 AP，提供 DHCP IPv4 和同网段默认网关，让网关能回应一次 ICMP Echo。不需外网；不要使用公共热点。关闭 USB 网络共享、VPN 和其他网络接口，勿禁用 SDMMC1。不要为了测试关闭防火墙全部功能；无法允许测试网关回应时换用合适的隔离实验网。
2. **先用板载 Wi-Fi 关联**。在支持 WLAN 的 PE 上用系统网络选择器选择已授权的测试热点，优先沿用已有配置；无需把口令交给检查程序。如果没有保存的配置，可由现场管理员准备独立、临时的开放测试 AP，仅在通过授权和隔离的情况下使用。具备原有 [AvCheck](../../audio-wifi-check/README.md) 的环境也可由管理员单独指定此开放热点的 SSID/BSSID 执行目标 join；不能选择其他接口代替。不要拿旧工具的成功退出码当传包。PE 没有连接入口或没有 WLAN 栈时，记录未测，不输入密码、不改策略、不换桌面测了算 PE。
3. 在 PE 工具窗口点 Wi-Fi 检测，或从命令提示符直接运行下表命令。两条命令分行执行；父界面只需读子进程退出码和 stdout 最后一行。每次独立进程，只发**一次**源地址绑定的 32 字节随机 IPv4 Echo，不把 SSID、BSSID、MAC、IP、网关地址或 payload 写到 stdout/文件。

~~~bat
WIFICHECK.EXE
echo %errorlevel%
~~~

| 返回码 | 末行 | 现场含义 |
|---|---|---|
| 0 | `WIFI PASS: board AP scan + verified local gateway echo (TX/RX)` | 已在同一 F1 上重新扫见当前关联 AP，向本地网关发送并收到匹配的随机数据，F1 收发字节同时增加，结束时仍在同一 AP。只有**真机**这次的 0 才是 Wi-Fi 项通过；不是自动同意安装。 |
| 1 | `WIFI FAIL: …` | 例如板载主机/功能缺失或错绑、扫描失败、网关没有返回预期数据。检查运行设备/冻结版本或网关的回声设置，不把现象直接当硬件损坏。 |
| 2 | `WIFI UNTESTABLE: …` | 例如服务/API 不可用、未关联、没有惟一合适的 IPv4 路径、还有 USB/VPN，或收发计数不足。补齐测试前提再重测。 |

只有两项真机验收均通过才继续系统安装。未测与失败都不能放行。程序不安装驱动、不改 IP 配置、凭证、防火墙、签名或磁盘，不抓包。虽会发起一次常规 WLAN 扫描，但仅在已关联的目标板载接口上检查本次扫描是否见到同一 AP；不输出周围网络名单，不主动建立或解除关联。

## 板载身份及证据

- [板载身份](identity.c)：只找现有 ACPI 与 SD 枚举器下的精确硬件 ID。host `ACPI\MOCH0001` / `mochawifi`（SDHost）；F1 `SD\VID_02D0&PID_4354&FN_1` / `MochaWlan`（Net）；F2 `SD\VID_02D0&PID_4354&FN_2` / `MochaSdio`（System）。必须各自唯一、PnP 已启动且无问题码、关联的服务在运行；两个 SD 功能的在用驱动软件键都必须是 0.2.0.2，而不是仅 Driver Store 中有包；必须同一父节点且能上溯到该 host。只采纳该 F1 的 `NetCfgInstanceId`。
- [Native Wi-Fi](radio.c)：动态从 System32 加载 WLAN，使用上述 GUID 查询当前基础设施关联；订阅这个 GUID 的 ACM 通知，主动扫描后检查当前 SSID/BSSID 的记录及它的主机时间戳处于本次扫描时间窗，再核对回包后关联未改变。复用[旧检查程序](../../audio-wifi-check/wlan.c)的订阅/扫描思路，但不使用网卡枚举顺序，不调用 WlanConnect，不接受命令行中的网络或口令。
- [IPv4 数据](ip.c)：GUID → 接口 LUID/索引；确认硬件、原生 802.11、已连接；读取同一接口的 preferred IPv4 与本网段单播网关；排除自身、本机其他地址、环回、组播、广播和其他活动 IPv4 接口。用 GetBestInterfaceEx 确认实际出口，再用指定 F1 的 [GetBestRoute2](https://learn.microsoft.com/en-us/windows/win32/api/netioapi/nf-netioapi-getbestroute2) 核对源地址和直连路由。IcmpSendEcho2Ex 发一次指定源、目标和不可预测 payload 的请求；仅接纳来自目标的成功回包且长度、原位缓冲区边界与 32 字节内容完全匹配。收发计数仅作交叉证据，单凭计数、OID、IOCTL、接口存在、扫描或关联都不能通过。
- 冻结的 [F1 INF](../../wifi-ndis/MochaWlan.inf)、[NDIS 数据路径](../../wifi-ndis/station.c)、[F2 INF](../../wifi/MochaSdio.inf) 和既有 [host INF](../../wifi-board/mochawifi.inf) 表明这里不是单纯控制 IOCTL。已实现的 NDIS NBL/SDIO 收发仍须实板。软件不能认证一台完整仿真平台就是实物，模型数据不采信。

## 原版 PE 能力和复验

[镜像清点](pe-inventory.json)只来自原 WIM 和离线 SYSTEM。15035 安装介质 boot.wim 索引 1、2 不带 wlanapi.dll、wlansvc.dll、nwifi.sys，也没有 WlanSvc、NativeWifiP 服务；光载入三个冻结包不会生成整套 WLAN。15035 同版 winre.wim 索引 1 则有上述文件与注册（WlanSvc 自动，NativeWifiP 手动），并导出本程序使用的八个 WLAN 函数。这不证明最终 RAM PE 会启动服务；程序只查询，不自行移植或启动它们。如果板载设备本身也失败，会同时打印栈信息，末行优先报板载设备失败。

在工程根目录用既有工具链复验，不联网、不挂载 WIM，不动系统/介质：

~~~sh
/usr/bin/python3 -B av-pe-r6/wifi/build.py
/usr/bin/python3 -B av-pe-r6/wifi/test.py
/usr/bin/python3 -B av-pe-r6/wifi/pe_inventory.py
~~~

[构建脚本](build.py)复用工程已固定的 LLVM 18、Linux 缓存的 mingw-w64 11 头文件和[原版 PE 导出解析工具](../../cpu-gpu-check/build.py)。[构建回执](build.json)含源码哈希、导入及其转发终点、Thumb 入口与两次独立构建检查。产物 12,800 字节，SHA-256 `c3a80db65b635a0f7b637b3415d3e42f2249ba806f2c3ce2a41d531bf5d94239`。

[指令测试](test.py)执行该最终 EXE 的 ARMNT 指令，[结果](tests.json)含 18 个入口负例、12 个 IPv4 地址配对、15 个回包缓冲用例。没有模拟整机 PASS，不据此判断真机射频和网络。仅留现场末行及返回码；不分享私有网络资料。
