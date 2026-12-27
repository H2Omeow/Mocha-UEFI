# Mocha R6：前级是否交给了可查询的次核服务？

**在已验收的两份 R6 成品中可验证标准 UEFI 图形输出协议（GOP）的安装路径；未找到 PI MP Services 的实现，也未找到与同一前级、同一 R6 启动会话直接匹配的次核 handoff 合同或记录。** 这回答的是“现有证据是否给 R6 提供了入口”，不是“这块 Tegra124 能否多核”。没有运行固件、枚举设备、发 SMC/PSCI、启动 VM 或改动镜像。已有停车模型不是本次证据。

## 1. 用 R6 成品而不是通用 U-Boot 推断

| 原件 | 实测字节 | 整文件 SHA-256 |
|---|---:|---|
| [R6 原 TF 桌面固件](../../build/windows-touch-15035-0.2.1.0-r6/desktop/mocha-tf-r6.img) | 1,320,960 | `c56fa2f65b9c1478d840f90a4bb10f1b0240c88857c381c0bfdfe4e0a8d9947c` |
| [R6 RAM WinPE 固件](../../build/windows-touch-15035-0.2.1.0-r6/board/mocha-pe-r6.img) | 269,516,800 | `b89e6d015c1087e8614abe8317c105366a0b28f9cad2b7dca8bdb24157bb62fa` |
| [桌面 ELF 导出的 nm](../../build/windows-touch-15035-0.2.1.0-r6/desktop/firmware.nm) | | `a03de8430e772dd4134a69377b3d338a5d13c06abc5de809035f2de8ea4ddb18` |
| [PE ELF 导出的 nm](../../build/windows-touch-15035-0.2.1.0-r6/board/firmware.nm) | | `62eda96d9d07f7796ad3c0926a3d0a999f7da256f895db0a276652222f0eadca` |

两份镜像的版本符号都是 `U-Boot 2025.10 (Oct 24 2025 - 00:00:00 +0000) Mocha UEFI PoC`；不是同目录其他 U-Boot 版本。[打包器](../../windows-desktop/touch-board/build_firmware.py#L50)从板级链接列表重链，为对应 ELF 单独导出已定义符号和映像起点。[发布布局](../../build/windows-touch-15035-0.2.1.0-r6/image-bounds.json#L14)和[实机验收记录](../../build/windows-touch-15035-0.2.1.0-r6/physical-acceptance.json#L4)均绑定这两份整图哈希。下列地址是**链接地址**，不是设备读数。只检查这些公开发布的 R6 代码、表和数据，不分析私有前级指令。

**GOP 正对照。** 两版的 `EFI_BOOT_SERVICES` 表均有 `BOOTSERV`、revision `0x0002006e`、HeaderSize 200；AArch32 的 `LocateProtocol` 槽（偏移 `0xac`）实际指向 `efi_locate_protocol = 0x80a5f270`。两版都从 `efi_init_obj_list+0x128` 调到 `efi_gop_register`；三项方法字面量分别对应 QueryMode、SetMode、Blt。在第二个 `efi_add_protocol` 调用前，实参确为 GOP GUID（桌面 `0x80a8a588` / PE `0x80a8993c`）和该对象的 ops。桌面还能从 `start_windows+0x34` 回溯到上述初始化。不是根据一个 GUID 字符串推断安装。[已和 R6 收据对上的初始化源码](../../build/touch-pe-native-r6-0ly23cfw/stage-r6/src/lib/efi_loader/efi_setup.c#L359)、[方法赋值与注册](../../build/u-boot-src/lib/efi_loader/efi_gop.c#L553)、[EFI 表初始化](../../build/u-boot-src/lib/efi_loader/efi_boottime.c#L4091)可对读。视频设备不存在或模式不支持时[可以不安装](../../build/u-boot-src/lib/efi_loader/efi_gop.c#L485)。这是成品**具备**注册路径，不是这两次启动的实时 GOP 枚举。

**MP 负结果有明确范围。** 以 [EDK II 固定版 PI 定义](https://github.com/tianocore/edk2/blob/edk2-stable202411/MdePkg/Include/Protocol/MpService.h)的 GUID `3fdda605-a76e-4f46-ad29-12f4531b3d08` 为键，EFI 字节序为 `05a6dd3f6ea7464fad2912f4531b3d08`。桌面扫描文件半开区间 `[2048,1291528)`，PE 扫描 `[2048,968704)` 和 `[269404160,269486272)`；剔除 Android 头、PE 内嵌的 256 MiB GPT、追加 DTB 和外层填充，避免把 OS 消费方误当固件提供方。GOP GUID 在两个扫描里分别有 3 / 2 处，均含被安装的具名常量；MP GUID 两版皆 0。两组 nm、2025.10 原始和板级源码的 EFI / 平台相关目录（1,901 / 1,902 个源文件）以及收据对应的 EFI 初始化源中，也未命中 MP 专有名或注册线索。源码基线及扫描规则见[证据 JSON](evidence.json#L184)与[复核脚本](verify.py)。保留的[板级基础配置](../../build/mocha/.config#L336)启用 EFI、视频，未启用通用 CONFIG_MP；后者本身并不是 PI 协议开关。这里**没有**声称真机返回 EFI_NOT_FOUND，也未排除运行时额外驱动、不同前级或其他固件版本。即便取得 PI MP，它也是 Boot Services 阶段的服务，不等于 Windows 接管后的 AP 停车/启动；[R6 的 Boot Services 指针会在 EBS 被清除](../../build/u-boot-src/lib/efi_loader/efi_boottime.c#L2305)。

## 2. 原厂资料和真实记录究竟说明什么

| 来源 | 能证实的事实 | 不足以证明 |
|---|---|---|
| [两份成品内相同的 R6 DTB](../../build/windows-touch-15035-0.2.1.0-r6/pe-firmware/board-touch.dtb) | 28,861 B，SHA-256 `319a56983e1e3a3f7d1847f199becb19c38a8e78bbfda9d8d620032c69949063`。机型 Xiaomi Mi Pad A0101；四个 CPU 节点的 reg 依次为 0–3。树中无 enable-method、cpu-release-addr、arm,psci 兼容节点或 /firmware。 | 拓扑不是 AP 状态、启动邮箱或已有 EFI 提供者。 |
| [MIUI V9.2.4.0.KXFCNEK 保留的 DTB](../../build/windows-avwifi-15035/wifi-board/miui-cn-board.dtb)及[小米包提取收据](../../build/windows-avwifi-15035/wifi-board/oem-board.json#L2) | DTB 实测 84,648 B，SHA-256 `4a274221594e83fee7a721a69e3178f5a8c1474302eb948165f2166e78661f54`。root 兼容 nvidia,mocha / nvidia,tegra124，板号 1780:1100:3:A:7、1845:1000:0:A:7。无 /cpus、/firmware、PSCI 兼容节点或 release/enable 属性；/chosen 只有 bootargs 和 initrd 两界。 | 这是出厂包中的树，不是厂引导器运行时可能修补后的树，更不是 R6 的树。收据所记 [MIUI 官方 ZIP](https://cdnorg.d.miui.com/V9.2.4.0.KXFCNEK/miui_MIPAD_V9.2.4.0.KXFCNEK_97354839c6_4.4.zip) 内 boot.img 为 8,921,088 B、SHA-256 `3f6c561e9c8dcbab9bb717adadbabd2d92841665eb7f51eba9f112f4b432d49f`，DT 偏移 8,835,072；父镜像未在本轮重新下载或重哈希。 |
| [小米 MiCode 固定提交 79b4898e](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/79b4898e25fe3b506ff902e182b47068598c838a) | 本地[原厂 defconfig](../../build/windows-avwifi-15035/wifi-board/xiaomi-mocha_user_defconfig#L483)为 SMP=y、NR_CPUS=4、ARM_PSCI 未启用、TEGRA_USE_SECURE_KERNEL=y。原厂 [board-ardbeg.c](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/arch/arm/mach-tegra/board-ardbeg.c#L1592) 的 MOCHA 机器定义选择 tegra_smp_ops；[platsmp.c](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/arch/arm/mach-tegra/platsmp.c#L452)绑定 Linux 自己的 prepare、secondary_init、boot_secondary；[reset.c](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/arch/arm/mach-tegra/reset.c#L39)的相关分支处理 Linux 自己的复位入口。四份本地字节均匹配该提交相应的 Git blob，[清单含各 SHA-256](evidence.json#L208)。 | 这是可引用的**板型匹配 Linux 客户端**，不是该前级对 R6 的接口说明、调用授权或成功记录。社区树另有 board-mocha.c，不能冒充该官方提交的机器定义。 |
| [U-Boot 2025.10 的 Mocha chainload 文档](../../build/u-boot-src/doc/board/xiaomi/mocha.rst#L98)及[既有 A0101 实机记录](../../README.md#L55) | 前者说明无 SPL 的接力构建、跳过低级初始化及如何交给厂引导器，没有给出 AP 协议。后者记录 product=Mocha、bootloader=tegra-19r15.1-android-4.4-98-gbf89846；一次较早的 784,384 B 临时启动记录到 GOP 1536×2048，旧[探针](../../mocha_probe.c#L163)确实调用 LocateProtocol(GOP)。 | 老记录不是这两份 R6 的 MP 枚举，也未给出私有前级哈希。不能据版本串断定不同启动会话的次核初态相同。 |
| [R6 既有验收](../../build/windows-touch-15035-0.2.1.0-r6/physical-acceptance.json#L5)与名为 [board-handoff 的收据](../../build/windows-touch-15035-0.2.1.0-r6/pe-firmware/board-handoff.json#L105) | 前者记载 RAM PE 与原 TF 桌面上真实触控成功，非 AP 观测。后者描述 ACPI、触控映射、EBS/SVAM 的离线检查，明确标注 GOP、探测结果与 I/O 使用模型。 | 两者都没有逐 AP 状态、接口枚举或所有权记录。 |

## 3. 哪些既有证据能改变结论

1. 针对**同一 Mocha 原厂前级版本/制品与同一链式启动方式**、由提供方公开的 AP 交接合同：谁拥有入口、调用阶段、AP 身份/返回状态，以及传给 R6 的有效期。仅有 ATAG/Android 镜像装载字段或 Linux 客户端调用点不够。
2. 已有、经授权且能绑定两份 R6 散列之一的 **EBS 前**协议记录：GOP 作正对照，MP 的 LocateProtocol 返回值；若成功，保留 GetNumberOfProcessors / GetProcessorInfo 的逐处理器 ID 与 enabled / BSP 状态。它至多证明当时能查询，不单独证明 Windows 能启动 AP。
3. 已有同一前级与 R6 会话的**逐 AP 交接见证**：每核自身身份，实际入口/停车页的归属及与消费方确认的对应关系。只有 CPU0 报数、DT 有四个名字或亮屏，都不够。在这些资料出现前，不增加 ACPI 核数，不把模型用于上板背书。

[启动前只读查询器及复验](<../efi-mp-query/README.md>)可记录第 2 项所需的公开协议状态。已在合成 EFI 服务下执行开发版的机器码；没有取得当次前级或 R6 映像身份，也没有真实协议记录。它不调用 AP 启动方法，不是提供给原卡的启动更新。

## 离线复核

从本目录执行（Python ≥3.8、标准库，只读本工作区的冻结输入，无需网络；明确不运行嵌入映像代码）：

```sh
set -o pipefail
python3 -B verify.py | cmp - evidence.json
```

[机器可读结果](evidence.json)内路径相对 Mocha 工程根，列出原件哈希、搜索区间、符号检查和两棵 DT 的实际内容；不是实机日志。包含多份拷贝的源码树中，仅使用 **R6 收据哈希匹配**的暂存初始化源作精确源码证据，不使用临时目录里的模拟链接镜像。
