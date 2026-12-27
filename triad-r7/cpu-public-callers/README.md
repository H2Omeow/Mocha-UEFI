# 公开代码里的副核启动做法，与"Windows 只认到 1 个 CPU"

**状态：** 2026-12-18 整理；2026-12-19 离线审查后补了 §1.3、§5a，更正了 §1.1、§4。

- 只读本机已有源码和公开 GPL 源码。下载的文件放在 scratch 目录，没有拷进项目。
- 没有运行其中任何代码，没有碰平板，没有打包。
- 只看普通世界一侧的调用方写法，不分析前级固件内部。
- 证据等级：
  - 【真机】：板上实测；
  - 【离线】：本地静态检查；
  - 【公开源码】：别人公开的代码和提交说明；
  - 【推断】：由以上几类证据推出来的。

## 0. 结论

1. 【真机 + 离线】Windows 只认到 1 个 CPU，是因为 R6 交给它的 MADT 只有 CPU0 一条 GICC（见 `../../cpu-r6/firmware/README.md`）。
2. 【真机】只写一条，是因为 CPU1–3 从没启动过。我们在 U-Boot 里发的登记调用（SIP `0x82000001`）两次都没有返回 0（`../cpu-ap-smcpub/README.md` §11，P3）。所以固件按规矩不给副核上电。
3. 【公开源码】这次新找到的是 MiLux 内核（Mi Pad 1 的主线 Linux 7.3，见 §2）。它的提交说明写明：Mi Pad 1 上有两代前级固件（TOS）。
   - **2015 版：** 接受这个登记调用，没有可用的 PSCI。
   - **较新版：** 随 MIUI 最后一版 bootloader 套件发布，LineageOS 19.1 也附带这一版。它**拒绝**这个登记调用，所以主线 Linux 除 CPU0 外都起不来。它实现的是**标准 PSCI 0.2**，副核要用 `CPU_ON` 启动。
   - MiLux 的做法：先发登记调用；返回非 0、并且设备树里有 PSCI 时，改用 PSCI 启动副核。
4. 【推断】我们板上的现象与"较新版"一致。如果这台平板确实是较新版，那么我们一直在用的路线（登记 → PMC 上电）根本走不通，改什么参数都没用。正确的做法是由固件用标准 `CPU_ON` 启动副核。这一点还没有在板上证实，正反证据见 §4。
5. 【离线，12/19】平板 LNX 分区里的 Smoke 内核二进制支持 PSCI 0.2（§1.3），12/18 列的那条主要反证不成立了。已有的副核入口代码按 PSCI 0.2 规范逐条对照后，基本可以直接作为 `CPU_ON` 的入口（§5a）。

## 1. 本机已有的源码

### 1.1 上游 U-Boot 2025.10（`build/u-boot-src`）

| 文件 | SHA-256 |
|---|---|
| `arch/arm/mach-tegra/psci.S` | `6efae4d967fb6f4ad382d08c3dd75185de8854f5968ae82cfdedea7c2e7c3dda` |
| `arch/arm/mach-tegra/tegra124/psci.c` | `2143b1db2b5dee423a1f85b65a56245b17f793fb1e58ae2f19eaf0c32a0bd715` |
| `arch/arm/mach-tegra/ap.c` | `e1696586d7f0f2485e12777a421403e98fcec737c28645c1e447acb3d0e3b35d` |

- 【离线】U-Boot 里 Tegra124 唯一的副核启动代码是它自己实现的 PSCI（`CONFIG_ARMV7_PSCI` / `ARMV7_NONSEC`），面向 Jetson TK1 一类板子。
  - 前提是 U-Boot 自己在安全态运行：它自己写 `EVP_CPU_RESET_VECTOR`，自己置 `SB_CSR` 的锁定位。
  - Mocha 上 U-Boot 由原厂 bootloader 链式加载，前级固件已经占住了这些。所以这段代码**不能用**。
  - 12/19 复核：`build/mocha/.config` 里根本没有 `ARMV7_NONSEC`/`ARMV7_PSCI` 这两项（Tegra124 只给 Jetson TK1 等板子选了 `CPU_V7_HAS_NONSEC`）。R6 的 `desktop/firmware.nm` 里也没有任何 `psci` 符号。所以 R6 确实没编进这段代码。12/18 版写的"`mocha_defconfig` 没开它"依据不足，已更正。
- 【离线】可借鉴的一点：它的 `psci_arch_init` 把 CPU0 的 `CNTFRQ` 复制给 CPU1–3。这和 `../cpu-ap-cntfrq` 要检查的是同一件事。
- 【离线】`ap.c:155` 的 `get_odmdata()` 从 IRAM `0x40000000` 的 BIT 读 BCT 指针。所以 U-Boot 会读 IRAM 开头，但不写。

### 1.2 Smoke 系的 3.10 内核（`/var/tmp/kernel-mocha-src`，MiPadLinux `android_kernel_xiaomi_mocha` `8e2ed51f`）

| 文件 | SHA-256 |
|---|---|
| `arch/arm/mach-tegra/reset.c` | `9b466e65cf62c6a13817aa4073b0eca1e57989ee8b3821c1ba973752ac1a8fc1` |
| `arch/arm/mach-tegra/headsmp.S` | `e403ba95148957553404d379d2094e874bac4f756685ae06cd920986d1e0129c` |
| `arch/arm/mach-tegra/common.c` | `b74e27f001152fd75e956531aff875022377f439a454473daba28514c81128fd` |
| `arch/arm/kernel/psci.c` | `79b088babe25b824d6469fecb2844278caf44d39de5f1b087ff085951e973f37` |
| `arch/arm/boot/dts/tegra124-soc.dtsi` | `92d5188d9c2f0c50ebea325b09343c686c97deeb588942dfb9c0e99df2ebd330` |

- 【离线】`reset.c`：在 `early_initcall` 里把复位代码拷进 IRAM，然后发登记调用，**不看返回值**。
- 【离线】`headsmp.S`：IRAM 代码按 MPIDR 分流，从 IRAM 数据槽 3（`STARTUP_SECONDARY`）取副核的 DRAM 入口。
- 【离线】`psci.c` 只支持旧式 PSCI 0.1：函数号从设备树读，`cpu_on = 0x84000003`。启动副核走的仍是 Tegra 自己的 `platsmp`，**不用 PSCI**。
- 【离线，12/19】这份源码与平板上的 Smoke 内核二进制**不是同一份**，见 §1.3。
- 这棵树是 blobless 克隆。在里面跑 `git show`/`git log --stat` 会去联网取数据，不要在这里跑 git。

### 1.3 平板 LNX 分区里的 Smoke 内核二进制（12/19 补查）

- **来源：** 2026-12-14 另一个会话留下的 LNX 分区备份，路径 `~/.config/Claude/scratch-workspaces/1a8fb971-…/66fd2256-…/scratch-2026-12-14-924e9e/boot-LNX-original-backup.img`。
  - 这次只读，没有复制，也没有新做备份。
  - 解出来的内核放在本会话 scratch，没有放进项目。

| 项 | 值 |
|---|---|
| 备份镜像 SHA-256 | `a44204bceea13290efe801cc1e4da2f8e34fd6fcc715d7fcddcd75098f7e14a7`（20,971,520 B，Android boot 格式，页 2048） |
| zImage SHA-256 | `d1d1f67882753cf61da709c8415f0d30948634b5d7d374928cf0562da0c964b5`（6,237,184 B，LZMA 压缩，数据在 zImage 内 `0x2478` 处） |
| 解压后 Image SHA-256 | `c06557dd74b36e9b848f8394e44c653f61ed5f5c3d2d9894c299e0079c8e5c35`（17,563,612 B） |
| 版本串 | `Linux version 3.10.108_SmokeR24.1-V3.5.3 (…) #1 SMP PREEMPT Fri Apr 24 07:53:18 CST 2020` |
| boot.img 命令行 | `vpr_resize androidboot.selinux=permissive buildvariant=userdebug` |

- 【离线 + 真机】版本串与平板运行中的内核版本一致（`field-0.json`）。命令行开头的两项也与平板 `/proc/cmdline` 的开头一致。所以这份备份**很可能**就是平板当前的 LNX 内核。不过备份是另一个会话做的，"是哪台设备、什么时候"没有独立证明，这一点是【推断】。
- 【离线】Image 里有 PSCI 0.2 的全套字符串：
  - `psci: PSCIv%d.%d detected in firmware.`
  - `psci: Using standard PSCI v0.2 function IDs`
  - `arm,psci-0.2`
  - `psci: probing for conduit method from DT.`
  - 也保留了 0.1 路径（`Using PSCI v0.1 Function IDs from DT`）。
  - 本地 `/var/tmp/kernel-mocha-src` 的 `psci.c` 只有 0.1。所以**平板上的 Smoke 内核比那份源码新**，支持 PSCI 0.2。
- Smoke 运行时用的设备树来自 DTB 分区，不在这个镜像里（zImage 后面没有附加 DTB）。所以还不知道平板上 Smoke 有没有启用 `arm,psci-0.2` 节点、有没有用 PSCI 启动副核。

## 2. 公开源码：MiLux 内核

- 仓库 `wh1ter0z3/milux-kernel`，分支 `milux`。2026-12-18 读取时，头提交是 `d59ae5d71bf2f48586ee9d7b0e157071dba69682`（2026-12-17）。
- 启动链：原厂 bootloader（不动）→ LNX 分区里的上游 U-Boot → Linux。README 写明在开发者自己的平板上，4 核能启动。副核启动沿用 Pisces-Moze 的做法。

| 文件（scratch 下载，没有拷进项目） | SHA-256 |
|---|---|
| `README.md` | `4f09dcfd576e90eede24124b83fa613c6a56cd923737e2776d3efffb31735059` |
| `arch/arm/mach-tegra/reset.c` | `f7ba536c2afe0ce724f6b8a76074a30a0139b57d2e1a0016c2c0e1a9dd112d3d` |
| `arch/arm/mach-tegra/platsmp.c` | `18b6279690d1d7f98a169043a4105a235e2d107d136d14a99e038c2370ded047`（与主线、Pisces-Moze 相同） |
| `arch/arm/mach-tegra/tegra.c` | `cb1cd8e94b14e36190669b16817995f72a20c6b1ca63b157b178253a04a12def` |
| `arch/arm/boot/dts/nvidia/tegra124-xiaomi-mocha.dts` | `5b0993ece299daf9ee6a2da9ee25fb93fb29527dec880f9ad55b1ed4b9e5246d` |
| `reset.c` 的提交列表（GitHub API） | `0e19d985e3d253a90f92fcfb25d7213888d1caac95343b7b96a839913031c00c` |

相关提交，按时间先后：

| 提交 | 日期 | 内容（转述） |
|---|---|---|
| `55741aa0` | 2026-12-08 | 用登记调用启动副核，不用 PSCI。与 Pisces-Moze 相同 |
| `65ad5f55` | 2026-12-09 | 较新版固件拒绝登记调用，除 CPU0 外都起不来；它实现标准 PSCI 0.2，设备树加 `psci { compatible = "arm,psci-0.2"; method = "smc"; }`，副核走 `CPU_ON`。登记调用成功时（2015 版），就关掉 PSCI，保留 Tegra 自己的路径 |
| `a9a5e3b5` | 2026-12-09 | 较新版固件下的空闲省电，与启动副核无关 |
| `bb7fbc38` | 2026-12-12 | 较新版固件下的 LP1 休眠，与启动副核无关 |

`reset.c` 第 78–126 行的逻辑：
- 先发登记调用；
- 返回 0：用 Tegra SMP（PMC/流控）；
- 返回非 0 且有 PSCI：交给 PSCI；
- 返回非 0 且没有 PSCI：只用 CPU0，不再像 Pisces-Moze 那样直接停机。

## 3. 它和我们流程的对照

| 步骤 | MiLux（较新版固件） | 我们（R6 / smcpub） |
|---|---|---|
| 登记调用 | 发一次；非 0 时**不再依赖它** | 发；非 0 时停下，不上电（P3） |
| 启动副核 | 标准 PSCI `CPU_ON`（`0x84000003`，参数：目标 MPIDR、入口物理地址、上下文） | 没有这一步 |
| 副核第一段代码 | Linux 的 `secondary_startup` | 我们已离线做好的常驻停靠代码（`../cpu-handoff`），加上见证门控（`../cpu-witness-gate`、`../cpu-ap-cntfrq`） |
| 交给 OS | Linux 自己用 | 只把有见证的核写进 MADT，按停靠协议 v1 交给 Windows |

【推断】如果平板是较新版固件，我们只需把"登记 + PMC 上电"换成"`CPU_ON` 启动到停靠代码"。见证门控和 MADT 发布部分不用改。`CPU_ON` 进入时的 CPU 状态（模式、MMU/缓存关闭、r0 = 上下文）要按 PSCI 规范逐条核对常驻代码的入口前提，这一步还没做。

## 4. 判断平板是哪一代固件：正反证据

**支持"较新版"：**
- 【真机】板上登记调用两种写法都不返回 0。MiLux 把这种情况记为"被拒"。
- 【离线】本地 `~/下载/文件/BootBlobs-STOCK-mocha/tos.img`（SHA-256 `100c3377…`，文件日期 2017-09）的离线解码结果是这个调用返回 0（HANDOFF §14）。板上的结果与它不一致。所以平板 TOS 分区里的很可能**不是**这份 tos.img。§14 本来就把两者的对应关系标为【推断】。
- 【离线】这份 tos.img 里搜不到 `psci` 字样。MiLux 说较新版有 PSCI 实现。

- 【离线，12/19】平板上的 Smoke 内核二进制支持 PSCI 0.2（§1.3）。所以 Android 能开关副核，和"较新版固件"并不矛盾。

**不支持、或者说不清的：**
- ~~【真机】Android 能反复开关 CPU1–3，而本地 3.10 源码不用 PSCI 启动副核~~。12/19 已排除：本地源码不是平板上的那份内核，见 §1.3。
- 【公开源码】MiLux 说较新版的厂商内核会打印 `PSCIv0.2 detected in firmware`。Smoke 二进制里有这句的格式串，但我们以前的平板记录里没有抓过启动日志，不知道它在这台平板上实际打印了没有。
- 平板 TOS 分区的内容没有读过。"是较新版"仍然是【推断】。

## 5. 能分清两种情况的读数（都需要机主同意，按单次授权流程）

1. **最轻：** 在 Android 里用 adb 只读。
   - `dmesg | grep -i psci`；
   - 读 `/proc/device-tree/psci/compatible`；
   - 读 `/proc/device-tree/psci/status`（可能不存在）；
   - 读 `/sys/firmware/devicetree/base/psci`。
   不写任何东西、不装东西、不重启。
2. **上板只读查询：** 在被动诊断镜像里调用标准 `PSCI_VERSION`（`0x84000000`，无参数），把返回值原样显示出来。这只是查询，不启动任何核；按约定只记录。需要"授权打包"。

两项都得出"较新版、PSCI 0.2"时，再离线设计 `CPU_ON` 启动器：只启动到停靠代码，有见证门控，只发布有见证的核。设计好后单独写方案、离线检查，再征求上板同意。

## 5a. 离线审查：已有副核入口代码与 PSCI 0.2 规范的对照（12/19）

**规范：** ARM DEN 0022C（PSCI 0.2）。
- 取自 `documentation-service.arm.com/static/60feb9bf3d73a34b640e1b67`，SHA-256 `a866dc374394c4dac4ef79b12c756d596748977b061c1f3743332b1b4f12e6bd`，84 页。
- 只放在本会话的工具缓存里，没有拷进项目。
- 同一次还取到 DEN0022D.b（`15c3769c…`）和 DEN0022E（`f163b0e8…`），这次没有用。

**规范对 AArch32 非安全 PL1 调用方的要求（§5.1.4、§5.2.2、§6.4）：**

| 项 | 规范 |
|---|---|
| `CPU_ON` | `0x84000003`。r1 = 目标核 MPIDR 的亲和字段（Aff2:Aff1:Aff0，31:24 位为 0），r2 = 入口物理地址，r3 = context_id |
| 返回码 | 0 SUCCESS；−1 NOT_SUPPORTED；−2 INVALID_PARAMETERS；−3 DENIED；−4 ALREADY_ON；−5 ON_PENDING；−6 INTERNAL_FAILURE；−9 INVALID_ADDRESS。按约定只记录 |
| `PSCI_VERSION` | `0x84000000`，无参数；返回值高 16 位是主版本、低 16 位是次版本。只是查询 |
| 入口模式 | 进入"最高的非安全异常级"：前级没开 HVC（`SCR.HCE`）时是 **SVC**；开了的话是 **Hyp** |
| 中断屏蔽 | "通常" `CPSR.{A,I,F}` = 1,1,1 |
| MMU/缓存 | `SCTLR.{I,C,M}` 必须为 0；Z 位与平台复位值一致；分支预测关闭 |
| 端序、Thumb | 端序与调用方相同；入口地址第 0 位为 1 时以 Thumb 进入 |
| r0 | context_id |
| 其他寄存器 | 没有规定 |
| CNTFRQ | 由安全侧初始化 |
| 缓存一致性 | 从调用方看，入口处的内存必须已经干净、与主存一致 |

**和已有代码逐条对照：**
- 入口桩：`../cpu-ap-launch/ap-entry.S`，SHA-256 `24fba6fc…762e`。
- 后段检查：`../../cpu-r6/firmware/tegra124_late.S`，SHA-256 `3c6cd2c9…9c61`。

| 已有代码的做法 | 与 `CPU_ON` 入口是否相容 | 等级 |
|---|---|---|
| 不依赖 r0–r14，按 MPIDR 从 `mocha_ap_pages` 取本核的页 | 相容。r0 是 context_id 也不影响；三个核可以共用一个入口地址 | 【离线】 |
| 要求 `CPSR` 低 10 位 = `0x1d3`（A32 LE SVC，A/I/F 屏蔽） | 前级没开 HVC 时相容。开了 HVC 会以 Hyp 模式进入，入口桩会原地停住：不会出错，只是这个核不发布 | 【推断】 |
| 要求 `SCTLR` 的 M/C/I 为 0 | 相容（规范要求必须为 0） | 【离线】 |
| 后段检查 `SCTLR.Z` 等于描述符里的期望值 | 规范只说"与平台复位值一致"，需要确认 Tegra124 副核复位后 Z 的值，再填描述符 | 待定 |
| 自己置 `ACTLR.SMP`，写不进去就停住 | 要求前级给副核设了 `NSACR.NS_SMP`。CPU0 上读到 `NSACR` = `00060c00`（NS_SMP=1）、`ACTLR` = 0（`../cpu-board-facts`），副核没有读过。写不进去就停住，不会发布 | 【推断】 |
| 自己设本核 GIC：`ISENABLER0` 开 SGI、关 PPI，`PMR=0xf0`，`CTLR=1` | 非安全侧只能改 Group 1 的中断。如果较新版固件没有把副核的 SGI 放进 Group 1，SGI 唤醒不到它，门控在 RDY1 一步不会通过：不发布，不会出错。Linux 在副核上也是自己做这些设置 | 【推断】 |
| 主核在启动前把页面清到一致点（`ap-launch.c:102–103`、`:136` 的 `clean`） | 相容，满足规范的缓存要求 | 【离线】 |
| CNTFRQ v2 见证（`../cpu-ap-cntfrq`，未接入） | 相容。规范说 CNTFRQ 由安全侧设置，副核读到的值与 CPU0 不同就不发布 | 【离线】 |

**审查结论：**
- 【推断】副核一侧的代码（入口桩 + 常驻代码 + 门控）**基本不用改**，就能作为 `CPU_ON` 的入口。
- 主核一侧要换掉的只有 `ap-board.c` 里那两步："登记 + PMC `PWRGATE_TOGGLE`"换成"每核一次 `CPU_ON(n, 入口桩地址, 页地址)`"。
- 任何一处不相容，结果都是那个核停住、不写进 MADT，不会让 Windows 去调度一个没起来的核。
- 还要补的离线工作：
  1. Tegra124 副核复位后 `SCTLR.Z` 的值；
  2. `ap-entry.S` 文件头的注释仍写着"登记路径"，接入时要改成同时适用两种入口；
  3. 在主机回放里加一组"以 `CPU_ON` 状态进入"的用例：SVC/Hyp、A/F 屏蔽与否、`ACTLR` 能否写入。
- 12/19 补做：
  - 第 1 项：QEMU 公开的 Cortex-A15 模型复位值是 `0x00c50078`（Z=0），板上 CPU0 读到的 Z 也是 0，与现有描述符的期望值 0 一致。
  - 第 3 项：做成了 `../cpu-psci-entry`。9 个用例、6 个变异，结论是入口代码可以原样用。
- 封存规则不变。真正去启动副核属于主动实验，按 `EXPERIMENT-HOLDS.md` 的要求，必须先有恢复方案、单独写方案并征得同意。

## 6. 这次没做的

- 没有核对 Windows 10 15035 ARM32 能不能直接按 PSCI 启动副核（FADT `ARM_BOOT_ARCH` 的 PSCI 标志）。我们的设计仍然是"固件启动 + 停靠协议"，不依赖这一点。
- 没有搜索其他 Tegra K1 设备（SHIELD Tablet 等）的 bootloader 阶段做法。公开结果里没有找到在 bootloader 阶段、由普通世界启动副核的 Tegra124 实现。
- 没有改动任何既有源码、镜像或回执。
