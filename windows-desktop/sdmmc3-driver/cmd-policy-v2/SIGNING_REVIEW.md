# Mocha SDMMC3 · Windows 10 ARM32 15035 · v2 签名复核说明

**未签名，仅供签名方或 OEM 复核。** 这不是可直接安装的驱动发布包，也不是 HLK 提交包。目标是 Tegra124 的外置 microSD 主机，精确匹配 `ACPI\MOCH0003`（MMIO `0x700B0400`，GSI 51）。以下相对链接按解包目录书写。

## v2 改了什么

[交付 INF](<driver/mochasd3.inf>) 的 DriverVer 为 `11/25/2026,0.2.0.0`。v2 在板级主机服务的 AddReg 中为 `Services\mochasd3\Parameters` 提供两张命令表。硬件 ID、StartType=3、服务根的 BootFlags=8 和[交付 SYS](<driver/mochasd3.sys>) 均未变。两份微软来源的 BootFlags 带 NOCLOBBER，板包 v1/v2 都不带；相同的是两张表的字节，不是整个安装段。

| 证据 | 已验证的事实 |
| --- | --- |
| [命令表来源](<review/policy-sources.json>) | 板包、15035 自带的 SD 主机 INF 和微软 1607 SDHC 样例中，SdCmdFlags（54 字节／27 对）、SdAppCmdFlags（32 字节／16 对）含顺序逐字节相同。另经只读核对，15035 安装镜像的 SYSTEM 活动 sdbus 服务这两个 REG_BINARY 值也与之相同。板包不添加表外命令，不合并 CMD 和 ACMD。 |
| [15035 原版端口加载与分类](<review/sdport-policy-15035.json>) | 从干净端口表出发，v1 缺键或空键均写入 0 项；普通 CMD17/18/24/25 全部返回 0xC0000022。v2 原版端口从交付 INF 所给的值写入 27+16 项。缓存写保护未置位时四条都能继续；置位时 CMD17/18 可继续，CMD24/25 返回 0xC00000A2。所有“继续”均停在 0x3184 第一条指令前，未发起传输。 |
| [写保护路径对照](<review/wp-replay-15035.json>) | 内存中重放固件实拍的 PRESENT_STATE=0x01F30000。卡自身未锁时，通用路径将未接的机械引脚读为写保护；板级回调不误报。卡的 CSD 临时或永久保护位置位时，两条路径均拒写。实拍是 Windows 启动前的观测，重放不是 NTFS 挂载或实机写入。 |
| [历史构建](<review/build-v1.json>)、[功能用例](<review/functional.json>)、[目标接口](<review/target-15035.json>) | 两版使用同一份 11,264 字节 ARMNT SYS。12 组板级回调、7 组原版端口联合用例、7 项 AML 模拟检查；历史构建报告的 inf_sha256 属于 **v1**，不是 v2 的 INF 哈希。原版代码在模拟 CPU 上执行；注册表 API、客户端对象和寄存器使用模型，没有验证目标 PnP、CI 或启动。 |

[目录记录](<review/catalog.json>) 分列文件和目录成员 SHA-256。INF 全文：`4a551070b619d19b06cd444947c2929a31eee198f91b926c1c51ec8e71b4f869`；SYS 原始：`b4c8918ad08acd1f3d0cc09a0b761007dce4ac3f44851d9703c0d0edbe2fb730`，SYS 的 PE Authenticode 成员：`c0d846b91ff369ac3acea432d767742db6350290638f256d8428db27f28a9f11`。[CAT](<driver/mochasd3.cat>) 由 WDK MakeCat 按[目录定义](<review/mochasd3.cdf>)生成，**SignerInfos 为空**。在解包目录运行 `sha256sum -c SHA256SUMS` 可核对[文件清单](<SHA256SUMS>)；清单不能代替签名或外部保存的 ZIP 摘要。包内没有 Windows 系统二进制、系统注册表、磁盘映像、证书或私钥。

## 需要签名方确认和返回什么

1. 请确认渠道能否覆盖 **Windows 10 ARM32 预览版 build 15035 的启动所需内核驱动**。ARM64、RT 8.1、普通应用签名或其他版本的宿主测试不能代替。如果提供原厂替代，请附原始来源、完整 INF/SYS/CAT 和板型、控制器、写保护支持说明；仅有兼容 ID 不够。
2. 若签署本候选，请返回最终 INF、SYS、CAT 和目标说明。回件允许重建 CAT 或为 SYS 添加嵌入签名；须对最终 INF 字节、SYS 的 PE 摘要、CAT 主签名及两个成员重新核验。不同 INF 或代码须作新版本审核。可在带 WDK 的 Windows 上对**回件**进行只读检查：

~~~bat
signtool verify /v /kp /c mochasd3.cat mochasd3.sys
signtool verify /v /kp /c mochasd3.cat mochasd3.inf
~~~

3. Linux 内容预检须显式指定 `--revision v2`。它不验证可信根、吊销、时间戳或目标 CI；通过内容预检也不是部署许可。先核对资格、链与目标正常策略，再在独立测试卡上验证实选驱动、可写 NTFS 挂载及重启读回。保留原卡和正常签名策略。

链接入 SYS 的 SDHC 帮助例程来自 [Microsoft Windows Driver Samples 的固定提交](https://github.com/microsoft/Windows-driver-samples/tree/96eb96dfb613e4c745db6bd1f53a92fe7e2290fc/sd/miniport/sdhc)，Copyright (c) 2002-2014 Microsoft Corporation，使用 [Microsoft Public License](<notices/Microsoft-Sample-LICENSE.txt>)。
