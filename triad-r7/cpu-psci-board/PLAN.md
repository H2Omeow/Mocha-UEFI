# 方案：PSCI 路线的板级接入层（离线链接与回放）

**状态：【离线】2026-12-19 写。**
- 只做离线编译、链接、目标文件检查，以及在 Unicorn 里回放链接后的固件。
- 不打包启动镜像，不碰设备。
- 任何上板使用都需要另外取得机主同意，并遵守 `EXPERIMENT-HOLDS.md`。

## 1. 文件

| 文件 | 来源 | 内容 |
|---|---|---|
| `ap-board-psci.c` | 由 `../cpu-ap-board/ap-board.c` 改出 | `mar_board()`：硬件访问层 |
| `ap-publisher-psci.c` | 由 `../cpu-ap-board/ap-publisher.c` 改出 | 发布器入口 |
| `ap-early.c` | `../cpu-ap-board/ap-early.c`，按哈希固定，不改 | 早期设置 CPU0 的 ACTLR.SMP |
| `build.py` | 导入 `../cpu-ap-board/build.py`，按哈希固定 | 构建与检查 |
| `replay.py` | 导入 `../cpu-ap-board/replay.py`，按哈希固定 | 链接后固件的回放 |

`ap-board-psci.c` 相对原版的改动：
- 去掉 PMC 的两个寄存器和 `mab_pmc_*`；
- `mab_smc` 换成 `mab_psci(fn, a1, a2, a3)`；
- 启动平台换成 `struct mpl_platform`。

## 2. 发布器入口

- 要求 `CONFIG_MOCHA_R7=1`、`CONFIG_MOCHA_AP_OWNER=1`，以及新的 `CONFIG_MOCHA_AP_PSCI=1`。缺任何一个都停在 `#error`。
- 包含的文件：
  - 4 核 ACPI 定义；
  - `witness-gate.c`、`witness-fill.c`；
  - `ap-psci.c`、`ap-retain-psci.c`；
  - 镜像（`ap-images.inc`）；
  - `ap-board-psci.c`。
- 不包含 `ap-launch.c` 和 `ap-retain.c`。

## 3. 调用约定（`mab_psci`）

- **传参：** r0 = 功能号，r1–r3 = 参数，执行 `smc #0`，从 r0 取返回值。这与公开 Linux 调用方（MiLux 设备树 `method = "smc"`）一致。
- **假设会被改写的寄存器：** r0–r3、ip、lr，另加 `memory`、`cc`。
  - 依据：板上较新的前级固件调用后会保留哪些寄存器，目前没有依据；公开 Linux 调用方只把 r0–r3 当作会被改写。
  - 这里更保守，把 ip、lr 也算进去。
  - 原版 `mab_smc` 的写法依据的是 2017 年旧版的行为（保存 r0–r12 和 lr），新固件不能照搬。
- **只发两个功能号：** `PSCI_VERSION`（`0x84000000`）和 `CPU_ON`（`0x84000003`），都由 `ap-psci.c` 决定。接入层只负责传递。

## 4. 检查（照 `../cpu-ap-board/build.py`，改成 PSCI 版）

**编译拒绝：**
- `ap-publisher-psci.c` 缺 `CONFIG_MOCHA_AP_PSCI` 或缺 `CONFIG_MOCHA_AP_OWNER`，都必须停在 `#error`；
- CPU0 专用发布器加了这些选项，也必须停在 `#error`；
- `ap-early.c` 缺选项，必须停在 `#error`。

**目标文件检查（与 CPU0 专用发布器的目标文件对比）：**
- 新增导入、导出；
- 调用指令只出现在 `mab_psci`；
- 没有新增协处理器写；
- `mab_boot_smp` 只读 ACTLR；
- 寄存器地址范围内的常量只出现在 `mab_*` 里，例外逐条列出；
- 整个目标文件里没有 PMC 页（`0x7000e000`–`0x7000efff`）的常量，也没有登记调用号 `0x82000001`。

**链接后检查：**
- 整个固件新增的调用指令只有 `mab_psci` 里的一条；
- 新增的协处理器写只有 `mach_cpu_init` 里的 ACTLR 写；
- D-cache 开启路径和 SCTLR 写入者与对照链接相同；
- 接入层函数只被发布器调用；
- 常驻代码和入口桩逐字节嵌入，各出现一次。

## 5. 回放（链接后的整个固件，Unicorn）

- **复用原版回放：**
  - CPU0 依次执行链接后的 `mach_cpu_init`、`winprobe_install_acpi`、`winprobe_remove_acpi`；
  - EFI、控制台、时钟、缓存，以及 HIDREV、MC、GICD 都是模型；
  - 寄存器访问白名单里不再有 PMC TOGGLE；PMC STATUS 只允许 `mach_cpu_init` 读。
- **调用指令的模型：** 换成 PSCI 夹具，行为如下：
  - 记录 r0–r3；
  - `PSCI_VERSION` 返回夹具给的版本（默认 `0x00000002`）；
  - `CPU_ON` 返回夹具给的值；返回 0 时，副核就以 `CPU_ON` 规定的状态在给定入口起跑（`../cpu-psci-entry` 的模型），r0 = context_id；
  - 返回前把 r1–r3、ip、lr 改成垃圾值，用来检验 `mab_psci` 声明的改写列表是否够用；
  - 其他功能号判为失败。
- **场景：**
  1. 板上 12/12 读到的值，正常启动，remove 后同会话再装一次；
  2. `board_init_f` 时 MMU 和 D-cache 已开；
  3. NSACR.NS_SMP 为 0；
  4. ACTLR.SMP 写不进；
  5. ACTLR.SMP 已置位；
  6. MC 报安全态；
  7. ITARGETSR0 读到 `0x02020202`；
  8. `PSCI_VERSION` 返回 −1；
  9. 三个 `CPU_ON` 都被拒；
  10. CPU2 返回 ALREADY_ON；
  11. 发给 CPU3 的 SGI 丢失。
- **每个场景都检查：** 调用序列与参数、发布的 CPU、副核结束位置、保留的页、假唤醒、PSCI 记录行。

## 6. 变异（每个都必须被发现）

- 调用时 r1 和 r2 对调；
- 不传 r3；
- 改写列表漏掉 r1–r3；
- 主核读到的 SMP 位被忽略；
- 用 GICD_SGIR + 4 发 SGI；
- 无效化范围为空；
- 清缓存不按缓存行对齐；
- `ap-early.c` 的原有变异（不改 `ap-early.c`，只确认链接后仍被发现）。

## 7. 判据

`python3 -B triad-r7/cpu-psci-board/build.py --verify` 返回 0，并且回执与重跑结果逐字节相同。
