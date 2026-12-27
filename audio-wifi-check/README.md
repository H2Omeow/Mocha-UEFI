# Windows 10 Enterprise ARMNT 15035 音频与 WLAN 探针

本目录的控制台程序由来宾本机执行。它用 MMDevice 选取活动 render endpoint，用 WASAPI 向该端点提交音频帧，并用 WLAN API 枚举接口、扫描和连接一个明确指定的开放基础设施 BSS。运行证据写入 [check](../build/windows-avwifi-15035/check/)。

## 编译与投递

在工程根目录用系统 Python 3.12 执行。脚本使用工程已有的 Clang/LLD 18、wimlib、ARM32 15035 Enterprise 安装介质索引 1、mtools 和已有的 2 GiB Mocha SD 模型。首次构建会下载并核对固定 SHA-256 的 Ubuntu mingw-w64 头文件包。可以用 `--include /absolute/path/to/mingw-w64/include` 指定已有头文件。

~~~sh
/usr/bin/python3 -B audio-wifi-check/build.py
/usr/bin/python3 -B audio-wifi-check/offline.py
/usr/bin/python3 -Bu audio-wifi-check/guest.py --seconds 11200
~~~

只读基盘为本机已封存的 62,534,975,488 字节 Enterprise RAW。 [guest.py](guest.py) 检查普通文件、只读权限、容量、模型与固件哈希，以只读文件描述符打开基盘，通过 QMP 核查各块节点读写权限，再启动虚拟 CPU。每次运行单独创建一个小型 QCOW2 和一个 32 MiB 稀疏 FAT 文件。 [offline.py](offline.py) 读 GPT、NTFS 和注册表的文件视图，报告中注明各 hive 的重放状态。

终版四包验收也从工程根目录运行。该命令在新子盘内安装本机验过摘要的包，并在同一来宾运行探针。若已有一次本任务生成且已停止的单层子盘，可追加 `--resume-run build/windows-avwifi-15035/check/enterprise-实际目录`，将该层作为额外的只读 backing。

~~~sh
/usr/bin/python3 -Bu audio-wifi-check/guest.py \
  --seconds 11200 \
  --package build/windows-avwifi-15035/package/releases/avwifi-55d8bc6d-r1/Mocha-AVWiFi-15035-ARM32.zip \
  --package-sha256 821845ab4453146472564777de07a76e1a0b5b3cc816797cd54ef7e6eaedd646
~~~

[exercise.py](exercise.py) 把 EXE、批处理和随机会话标记复制进新 FAT 后逐文件读回。给定发行包时，脚本还核对包摘要、包内清单、证书指纹及复制后的每个成员。[stage.cmd](stage.cmd) 调用发行包自带的安装程序，并收集 PnPUtil、SC、WMI 和 netsh 原始输出。安装程序记录测试签名状态，经管理员权限核验后才导入证书与驱动。安装状态、设备管理器问题代码、真实 API 结果分别记录。虚拟屏幕输入只在本次来宾内进行。首次登录可能需要较长时间。

## Windows 来宾直接运行

将构建产物和 [avwrun.cmd](avwrun.cmd) 放到同一个可写目录。在装有所需测试驱动的本地 Windows 10 Enterprise ARM32 15035 桌面，用命令提示符运行。端点编号与 WLAN 接口编号均从 0 开始。若有多个接口，先根据枚举结果确认要测试的授权虚拟接口。

~~~bat
AvCheck.exe render 0
AvCheck.exe wlan enum
AvCheck.exe wlan scan 0
AvCheck.exe wlan join Mocha-AVW-Lab 02:15:03:50:00:01 0
~~~

批量复核可执行 `call avwrun.cmd`，然后在下一条命令中执行 `echo %errorlevel%`。脚本会执行三个服务的启动与查询，以及上述四项原生检查。可写目录中应使用新的一次会话，避免覆盖既有完成标记。基线命令指定的普通测试 AP 为开放的基础设施网络，SSID 为 `Mocha-AVW-Lab`，BSSID 为 `02:15:03:50:00:01`。移交到能发射模拟 802.11 信号的实验系统时，用同一模拟无线介质的 AP 端提供这两个值。也可以向 join 命令传入实际授权开放测试网络的 SSID 和 BSSID。

### 状态解释

| 退出码 | 证据含义 |
| --- | --- |
| 0 | 所选模式完成。枚举至少有一个接口；scan 收到所选接口的完成通知并成功读取 BSS 列表（列表可以为空）；join 还要求找到指定 SSID、BSSID 的开放 BSS、连接完成通知和当前关联一致。render 要求非静音帧提交、缓存排空、设备时钟前进和停止调用成功。 |
| 2 | Windows 枚举调用成功，活动 render 端点或 WLAN 接口数为零。 |
| 3 | 所需系统 API、类注册或服务不可用，保留失败调用名及原始 HRESULT 或 Win32 错误。 |
| 4 | 调用、缓冲区格式、等待、输出或关联验证失败。 |
| 5 | 完成了目标扫描，BSS 列表中未发现指定的开放 SSID/BSSID。 |
| 64 | 参数、接口或端点索引不适用于当前输入。 |

[avwrun.cmd](avwrun.cmd) 直接保存每一项的原生退出码。总退出码是失败位掩码，render 为 1、WLAN enum 为 2、scan 为 4、join 为 8，发包模式再加安装失败位 16。安装返回 3010 时会保留原始值并设置安装位，接收方可以识别 Windows 要求重启。宿主在未取得本次会话完整回执时返回 32。已取得的原始输出优先于推断。

[音频实现](audio.c) 明确调用 `EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE)` 和集合的 `Item(index)`，记录端点 ID，用 `IAudioClient` 共享模式和混音格式生成 440 Hz 的低电平 PCM/float 数据。 [无线实现](wlan.c) 通过系统目录加载提供者，用 `WlanEnumInterfaces`、ACM 通知、`WlanGetNetworkBssList`、带目标 BSSID 的 `WlanConnect`，以及 `WlanQueryInterface(current_connection)` 交叉检查。最后一项还核对 connected 状态、开放安全属性、SSID 和实际 BSSID。主机扬声器、板级编解码器、真实射频链路及 IP 连通性需要各自的观察证据。
