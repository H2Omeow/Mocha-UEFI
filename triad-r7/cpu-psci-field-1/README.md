# 2026-12-19 真机只读检查：平板 Android 下的 PSCI 和副核启动

**这是什么：**
- 【真机】只读检查。机主在 2026-12-19 同意（"现在开始"）。
- 平板序列号 `YOUR_SERIAL`，运行它自己的 Android 9（MoKee）。
- 内核 `3.10.108_SmokeR24.1-V3.5.3 … Fri Apr 24 07:53:18 CST 2020`，与 `../cpu-public-callers` §1.3 离线分析的 LNX 备份是同一个内核版本字符串。
- 开机后约 77 秒开始读。

**怎么读的：**
- 全程只用 `adb -s YOUR_SERIAL shell su -c` 读取 `dmesg`、`/proc/device-tree`、`/sys/devices/system/cpu`、`/proc/cpuinfo`、`/proc/kallsyms`。
- 内核命令行只看了几个与启动相关的键，`otf_key`、`androidboot.cpuid`、`serialno` 都被滤掉了；输出里已复查，没有这些内容。
- 没有写入、没有安装、没有重启。
- 开始前平板在 fastboot 模式，我试过一次 `fastboot getvar`。它卡住了，被我停掉，没有读到任何值；之后平板出现在 Android 里。

## 原始输出

| 文件 | sha256 |
|---|---|
| `1-dmesg-dt-cpus.txt` | `78264c5457b0748704d6d0957c25f50948e48e33e307a356e5849bc1260fc763` |
| `2-kallsyms-names.txt` | `46cfde9080083d7e1c217fe7b4d2df71615c9ec8d17a371b60397d5dd5a2d5ed` |
| `3-early-dmesg.txt` | `8294811ae6d12eb02eb54a6621c8c6e593e532777f84873c32abe9eb345053f3` |
| `4-kallsyms-addresses.txt` | `ba277f9e7c9d2549ac50a444302b7c929ea33ef3f3cde965c79d4e34f888aa1f` |

`2-kallsyms-names.txt` 前半段是 `sed` 时间窗写错了，抓成了 10 秒前后的 dmesg，与副核启动无关。正确的早期 dmesg 在 `3-early-dmesg.txt`。

## 读到的事实【真机】

**设备树 `/proc/device-tree/psci`：**

| 属性 | 值 |
|---|---|
| `compatible` | `"arm,psci"`（PSCI 0.1 的写法，**不是** `arm,psci-0.2`） |
| `method` | `"smc"` |
| `status` | `"okay"` |
| `cpu_on` | `0x84000003` |
| `cpu_suspend` | `0x84000001` |

没有 `cpu_off` 和 `migrate`。

**内核日志：**
- 0.103 s：`psci: probing for conduit method from DT.`，接着 `psci: Using PSCI v0.1 Function IDs from DT`。
  - 日志里**没有** `PSCIvX.Y detected in firmware`。走 0.1 路径的内核不会查询 `PSCI_VERSION`，所以固件版本这次没有读到。
- 0.113 / 0.116 / 0.119 s：CPU1、CPU2、CPU3 依次上线，MPIDR 分别为 `0x80000001`、`0x80000002`、`0x80000003`。
- 随后是 `Brought up 4 CPUs`、`SMP: Total of 4 processors activated.`、`CPU: All CPU(s) started in SVC mode.`。
- 0.206 s：`[TLK] starting platform early init (TLK built: Feb 16 2017 21:15:16)`。

**系统接口：** `/sys/devices/system/cpu` 的 online、possible、present 都是 `0-3`；`/proc/cpuinfo` 有 4 个 Cortex-A15 核（part `0xc0f`，rev 3）。

**内核符号（只读到名字，地址被内核隐藏为 0）：**
- PSCI：有 `psci_init`、`psci_0_1_init`、`psci_0_2_init`、`psci_cpu_on`、`__invoke_psci_fn_smc`。
- Tegra：也有 `tegra_boot_secondary`、`tegra_secondary_init`、`tegra_smp_prepare_cpus`、`tegra_smp_init_cpus`、`tegra_cpu_reset_handler_init`。
- **没有**名为 `psci_smp_ops` 的符号。

## 解读

1. **同一个前级固件下，4 核在 Android 里都能起来，并且都以 SVC 模式进入**【真机】。
   - 所以前级固件本身能把 CPU1–3 交给非安全侧启动。
   - SVC 模式与 `../cpu-psci-entry` 假设的入口模式一致。
2. **设备树按 PSCI 0.1 的写法声明了 `cpu_on = 0x84000003`**。
   - 这个功能号与我们启动器用的 `CPU_ON` 相同，参数含义（目标核、入口、context）在 0.1 和 0.2 里也相同。
   - 但设备树是随内核打包的，写的是内核作者对固件的认识，不是固件自己报告的。【推断】
3. **Android 用哪条路径启动的副核，这次读不出来**。
   - 内核里同时有 Tegra 的 `tegra_boot_secondary` 和 PSCI 的 `psci_cpu_on`；
   - 但没有 `psci_smp_ops`，Tegra 的那组函数更可能是实际用到的。【推断】
   - 下一步可以离线反汇编本地同版本内核镜像里的 `tegra_boot_secondary`，看它到底调用了什么。
4. **对我们已写好的 PSCI 启动器有直接影响**【推断】：
   - `mpl_launch()` 先发 `PSCI_VERSION`，版本不低于 0.2 才发 `CPU_ON`；
   - 如果板上固件只实现 0.1，`PSCI_VERSION` 很可能不被支持，启动器就会安全地停下，一个核也不启动；
   - 按目前的设计，它在这块板上**大概率起不了副核**，不过不会出事。
5. **真机上运行的前级固件是 2017-02-16 构建的**。
   - 本地那份 `tos.img`（2017-09）不是这一份，与之前"本地 tos.img 不是板上那份"的推断一致。
   - 之前从 U-Boot 发登记调用，两次都没有返回 0（`ffffffe8`）；而 Android 下 4 核正常。两者之间的差别还没查清。

## 后续（都是离线，不碰设备）

- 离线反汇编本地 Smoke 内核镜像里的 `tegra_boot_secondary`、`tegra_smp_prepare_cpus`、`tegra_cpu_reset_handler_init`，查清 Android 实际用的是登记调用加 PMC 上电，还是 `psci_cpu_on`。
  - 内核镜像的 SHA-256 是 `c06557dd…`，见 `../cpu-public-callers` §1.3。
  - 符号地址可以从镜像自带的 kallsyms 表里离线恢复。
- 根据反汇编结果再决定：
  - 启动器要不要加"PSCI 0.1"分支，即不查版本，直接用设备树声明的 `0x84000003`；
  - 或者回到登记调用路线，查清它为什么在 U-Boot 下被拒。
- 【离线，12/19 已做】反汇编结果在 `../cpu-android-smp/README.md`（回执 `85a7614c…`）。
  - Android 内核不发 `0x82000001`。
  - 它只在开机时发一次 PSCI `CPU_ON(0, 0x40000000)`，用来交出 IRAM 复位向量。
  - 副核由 PMC `PWRGATE_TOGGLE` 上电。
