# 副核以 PSCI `CPU_ON` 状态进入时，已有入口代码的表现（主机回放）

**状态：【离线】2026-12-19。**
- 只在主机上回放，没有接入任何板级构建，没有打包，没有碰设备。
- 没有改动任何已有模块的文件或回执。
- 这里**没有** `CPU_ON` 启动器。主核一侧用的仍是 `../cpu-ap-launch` 原来的 `mal_launch()`，只用来摆好页面、触发副核开始执行。

## 做了什么

- 复用 `../cpu-ap-launch/check.py` 的副核模型（Unicorn Cortex-A15）。只改了副核进入时的状态，改成 PSCI 0.2（ARM DEN 0022C §6.4）规定的样子：
  - SVC 模式，A/I/F 屏蔽；
  - `SCTLR` = `0x00c50078`：QEMU Cortex-A15 的复位值，Z=0。板上 CPU0 读到的 Z 也是 0；
  - `ACTLR` = 0，`NS_SMP` = 1；
  - GIC CPU 接口（非安全视角）关着：CTLR 0、PMR 0；
  - r0 = context_id，即本核页的物理地址；其余寄存器填垃圾值。
- 每个用例都检查：
  - 每个副核停在哪里：常驻代码的等待点、入口桩里、还是常驻代码里；
  - 入口桩写了什么；
  - 门控结果；
  - MADT 只含通过门控的核。

## 结果

`python3 -B triad-r7/cpu-psci-entry/check.py --verify`（从 `mocha-uefi` 目录运行）：
`OK: 9 CPU_ON entry cases, 6 mutations rejected; entry 70360e42b11ea767`

| 用例 | 门控（CPU1/2/3） | 副核停在 |
|---|---|---|
| 按规范进入，GIC 接口关着，r0 = context_id | OK / OK / OK | 都在等待点 |
| 同上，GIC 接口已开 | OK / OK / OK | 都在等待点 |
| 同上，r0 是垃圾值 | OK / OK / OK | 都在等待点；轨迹与第一例逐项相同 |
| CPU2 以 Hyp 模式进入（前级开了 HVC） | OK / NO_ARM / OK | CPU2 停在入口桩，没有任何写入 |
| CPU3 进入时 A、F 没屏蔽 | OK / OK / NO_ARM | CPU3 停在入口桩 |
| CPU1 写不进 `ACTLR.SMP` | NO_ARM / OK / OK | CPU1 停在入口桩，只试写过 ACTLR |
| CPU3 进入时 I-cache 开着 | OK / OK / NO_ARM | CPU3 停在入口桩 |
| CPU2 进入时 `SCTLR.Z` = 1，描述符期望 0 | OK / NO_ARM / OK | CPU2 停在常驻代码的后段检查 |
| CPU1 收不到 SGI（SGI 不在 Group 1） | NO_READY / OK / OK | 都在等待点，CPU1 没被唤醒 |

**结论【离线】：**
- 已有的入口桩和常驻代码可以原样作为 `CPU_ON` 的入口。
- 前级固件如果没打开 GIC 接口，入口桩会自己设好。r0 里是什么不影响结果。
- 所有不相容的进入状态，结果都是那个核停住、不写进 MADT。

**变异（6 个，全部被发现）：**
- 不写 PMR；
- 不使能 GIC 接口；
- 去掉模式检查：Hyp 用例改停在常驻代码的后段检查，两层检查都会拦；
- 去掉 ACTLR 读回；
- 去掉 SCTLR 检查；
- 把 r0 当作页地址用。

## 局限

- Unicorn 2.1 不能真的停在 Hyp 模式。Hyp 用例改为让每条 `mrs r4, cpsr` 读到 `0x1da`：入口桩里有一条，常驻代码里有一条，在镜像偏移 `0x404`（`.late`）。
- 规范对 A/I/F 只说"通常"屏蔽。平板上的前级固件实际怎么做，要上板才知道。
- 没有模拟 GIC 的 Group 0/1 分配，用"SGI 丢失"代替。
- 主核一侧的 `CPU_ON` 启动器还没有设计。它要另写方案、另做检查；`EXPERIMENT-HOLDS.md` 的要求不变。

## 文件

| 文件 | SHA-256 |
|---|---|
| [check.py](check.py) | `6457e652f31a74b487b4552dc68e6dab6dc1d444c7b140247a871e0ac2448159` |
| [receipt.json](receipt.json) | `c9cb166c8dc72b6ee7d9599b4177b9be74bce43b5c8bd7f2052dc8a3cb5c3175` |

固定输入（完整列表见回执的 `pinned_inputs`）：

| 文件 | SHA-256 |
|---|---|
| `../cpu-ap-launch/check.py` | `b6fa9ad1…cc23` |
| `../cpu-ap-launch/ap-entry.S` | `24fba6fc…762e` |
| `../cpu-ap-launch/ap-entry.ld` | `c6d7aabf…2b09` |
| `../cpu-ap-launch/ap-launch.c` | `2def80f1…ab19` |
| `../cpu-ap-launch/receipt.json` | `cad8c0b1…06c9` |

另外：`../cpu-ap-launch/check.py --verify` 同日复验通过（14 个用例、15 个变异），说明那个模块没有受影响。
