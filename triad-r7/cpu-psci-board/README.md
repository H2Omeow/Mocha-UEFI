# CPU1–3：PSCI 路线的板级接入层（离线链接与回放）

**状态：【离线】2026-12-19。**
- 只做了离线编译、链接、目标文件检查，以及在 Unicorn 里回放链接后的整个固件。
- **没有打包启动镜像**，没有连接设备，没有用虚拟机或 Windows。
- 方案见 `PLAN.md`。

## 这是什么

PSCI 路线一共四层，这是最后一层。前三层：
- `../cpu-psci-entry`：副核入口代码与 `CPU_ON` 入口状态相容；
- `../cpu-psci-launch`：`mpl_launch()`，先查 PSCI 版本，再发 `CPU_ON`；
- `../cpu-psci-retain`：页面保留规则。

这一层就是 U-Boot 里真正发出调用的那段代码，然后把整个固件链接起来做检查和回放。

| 文件 | 内容 |
|---|---|
| `ap-board-psci.c` | 由 `../cpu-ap-board/ap-board.c` 改出：去掉 PMC 两个寄存器和 `mab_pmc_*`；`mab_smc` 换成 `mab_psci(fn, a1, a2, a3)`；启动平台换成 `struct mpl_platform`。代码删 28 行、加 6 行 |
| `ap-publisher-psci.c` | 由 `../cpu-ap-board/ap-publisher.c` 改出：多要求 `CONFIG_MOCHA_AP_PSCI=1`；包含 `ap-psci.c`、`ap-retain-psci.c`、`ap-board-psci.c` |
| `build.py` | 导入并复用 `../cpu-ap-board/build.py`（按哈希固定），换上 PSCI 版的文件和检查 |
| `psci_replay.py` | 导入并复用 `../cpu-ap-board/replay.py`，把调用指令换成 PSCI 夹具 |

`ap-early.c` 直接用 `../cpu-ap-board` 的原文件（按哈希固定），一字未改。

`PLAN.md` 里写的 `replay.py`，实际命名为 `psci_replay.py`，避免与原版的 `replay` 模块重名。`PLAN.md` 的哈希已记进回执，所以没有回头改它。

**调用约定（`mab_psci`）：**
- r0 = 功能号，r1–r3 = 参数，执行 `smc #0`，从 r0 取返回值；
- r0–r3、ip、lr 都声明为会被改写。板上前级固件会保留哪些寄存器没有依据，所以比公开 Linux 调用方（只假设 r0–r3）更保守。

## 结果

`python3 -B triad-r7/cpu-psci-board/build.py --verify` 输出：

```
OK: 13 replay cases, 15 mutations rejected; raw 7431bf8950d6c26f
```

### 编译拒绝

以下 4 种组合都必须停在 `#error`，实测都停了：
- PSCI 发布器缺 `CONFIG_MOCHA_AP_PSCI`；
- PSCI 发布器缺 `CONFIG_MOCHA_AP_OWNER`；
- `ap-early.c` 缺选项；
- CPU0 专用发布器加了这些选项。

### 目标文件（与 CPU0 专用发布器对比）

- 调用指令只在 `mab_psci`，只有一条；没有新增协处理器写；`mab_boot_smp` 只读 ACTLR。
- 寄存器地址范围内的常量：
  - GICD（`0x50041000`）只在 `mab_itargetsr0` 和 `mab_sgir`；
  - `mab_*` 以外只有两个列明的"不是地址"的常量（`MAR_GENERATION`，以及编译后的 `MPL_PAGE_HIGH` 比较值）。
- 没有任何 PMC 页常量，也构造不出登记调用号 `0x82000001`。

### 链接后的整个固件

- 对照固件原本没有任何调用指令，所以整个固件**唯一**的调用指令就在 `mab_psci` 里。
- 新增的协处理器写只有 `mach_cpu_init` 的 ACTLR 写，而且只由 `board_init_f` 调用。
- D-cache 开启路径和 SCTLR 写入者都与对照链接相同。
- 接入层函数只被发布器自己的函数调用。
- 常驻代码和入口桩逐字节嵌入，各出现一次。
- 原始固件哈希：`7431bf89…`（完整值在回执里）。

### 回放（Unicorn 执行链接后的固件，13 个场景）

| 场景 | PSCI 调用 | 发布的 CPU | 保留页 |
|---|---|---|---|
| 12/12 板上读值，PSCI 0.2；remove 后同会话再装一次 | 版本查询 + 3 个 `CPU_ON`；第二次不发 | 0–3；第二次只有 0 | 保留 |
| PSCI 1.0 | 同上 | 0–3 | 保留 |
| 前级固件保留 r1–r3、ip、lr | 同上 | 0–3 | 保留 |
| `board_init_f` 时 MMU 和 D-cache 已开 / NS_SMP 为 0 / SMP 写不进 | 无 | 0 | 不保留 |
| ACTLR.SMP 已置位 | 4 个调用 | 0–3 | 保留 |
| MC 报安全态 | 无 | 0 | 不保留 |
| ITARGETSR0 不对 | 无 | 0 | 不保留 |
| `PSCI_VERSION` 返回 −1 | 只有版本查询 | 0 | 不保留 |
| 三个 `CPU_ON` 都返回 DENIED | 4 个调用 | 0 | 保留 |
| CPU2 返回 ALREADY_ON | 4 个调用 | 0、1、3 | 保留 |
| 发给 CPU3 的 SGI 丢失 | 4 个调用 | 0、1、2 | 保留 |

**每个场景还检查了以下几项：**
- 每个 `CPU_ON` 的参数：r1 = 核号，r2 = CPU0 页 + `0x800`，r3 = 该核自己的页；
- 屏幕上 `WINPROBE PSCI …` 那一行与夹具值逐字相同；
- 寄存器访问白名单：PMC TOGGLE 谁都不能碰，PMC STATUS 只有 `mach_cpu_init` 能读；
- 假唤醒后副核仍回到等待点；
- 保留的页没有被改动。

**15 个变异全部被发现：**
- 调用 r1、r2 对调；
- 不传 r3；
- lr 没声明会被改写：回放里返回时 lr 被改写，主核取指出错；
- 从 r1 取返回值；
- 无效化范围为空；
- 清缓存不按行对齐；
- 忽略读到的 SMP 位；
- 用 SGIR + 4 发 SGI；
- 记录打印顺序错；
- `ap-early.c` 的 6 个原有变异。

### 原版仍然通过

2026-12-19 清理磁盘后，`../cpu-ap-board/build.py --verify` 重跑通过：`OK: 10 replay cases, 13 mutations rejected; raw d1eaed28b62596cd`。

## 局限

- **PSCI 一侧是夹具。** 平板报告什么版本、`CPU_ON` 返回什么，都还没在板上读过。
- **其余的模型和局限与 `../cpu-ap-board` 相同**：EFI 服务、缓存、时钟、MC、GICD 都是模型；副核的上电、SGI 送达和时序也是模型。
- **CPU0 的 ACTLR.SMP 问题沿用 `../cpu-ap-board` 的结论**，`ap-early.c` 没有改。
- **没有打包。** 打包需要"授权打包"。
- **主动启动副核的上板实验受 `EXPERIMENT-HOLDS.md` 约束：** 需要先有恢复方案，再取得机主的单次同意。

## 文件

| 文件 | sha256 |
|---|---|
| `ap-board-psci.c` | `f19235a00e4665384c39b09560b726433cccbd71df1cc33018a5db5cde49dc39` |
| `ap-publisher-psci.c` | `9371353e0496c8cd85dd542be2c65fe8d6341af1a99bf9f6ba1f598be720d86a` |
| `build.py` | `5681fa6270bd5e4c582997c27b0a65041475e6ded9658bed8570b351a4dc15eb` |
| `psci_replay.py` | `5fdebe8a6650d378646d55921c99df55f401c76209e109d845b15e6acf3fffac` |
| `PLAN.md` | `ba9368a0da3413d7676e1b4b8bacaf4207d5a6ccaf43c0ae69854bdc59723133` |
| `receipt.json` | `ee2adbe030c5d99ba427faeb4f7e2cfb89aa500e63d414b9f5c250b567c715a4` |
