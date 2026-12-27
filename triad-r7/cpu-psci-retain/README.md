# CPU1–3：PSCI 路线的页面保留层（只在主机上）

**状态：【离线】2026-12-19。**
- 只在主机上编译和回放，没有接入任何板级构建，也没有打包。
- 没有连接设备，没有用虚拟机或 Windows。

## 这是什么

- `ap-retain-psci.c` 是 `winprobe_install_acpi()` / `winprobe_remove_acpi()` 的 PSCI 版本。
- 它由 `../cpu-ap-retain/ap-retain.c`（登记调用版本）改出来，启动部分改用 `../cpu-psci-launch/ap-psci.c` 的 `mpl_launch()`。
- 回执的 `derivation` 字段记录了全部代码差异：删 8 行、加 10 行，不含注释。

| 改动 | 原版 | PSCI 版 |
|---|---|---|
| 启动调用 | `mal_launch()`（登记调用 + PMC） | `mpl_launch()`（`PSCI_VERSION` + `CPU_ON`） |
| 什么时候把页面保留到复位 | 发过登记调用（结果不是 BAD_CONFIG/SECURE_STATE） | 发过任何一个 `CPU_ON`（结果是 STARTED 或 ON_REFUSED） |
| 屏幕记录 | 每核一行 `launch/gate` | 另加一行 `WINPROBE PSCI version=… cpu_on=…/…/…`，返回值原样打印、不解释 |

**为什么被拒的 `CPU_ON` 也要保留页面：** 我们只记录返回值，不解释。所以不能因为返回了非 0，就断定那个核一定不会从入口页起跑。

**以下部分不变：**
- 主核 ACTLR.SMP 检查，必须在任何 PSCI 调用之前；
- 主核必须是 GIC 接口 0；
- 同一次 U-Boot 会话里第二次安装只发布 CPU0；
- 门控只检查调用返回了 0 的核。

## 回放

复用 `../cpu-ap-retain/check.py` 的会话模型（按哈希固定）：
- 页面分配器；
- 配置表；
- 缓存与 DRAM 分离的视图；
- 结束时把所有空闲页写成 `0xde`；
- 每个已启动的副核都假唤醒一次。

启动平台换成 `../cpu-psci-launch` 的 PSCI 夹具：
- 副核以 `CPU_ON` 规定的入口状态进入；
- r0 = context_id。

每次安装额外检查两点：
- 没有 PSCI 调用早于主核 SMP 检查；
- 每个 `CPU_ON` 的入口都是 CPU0 页 + `0x800`，context_id 是该核自己的页。

`python3 -B triad-r7/cpu-psci-retain/check.py --verify` 输出：

```
OK: 17 scenarios, 12 mutations rejected, control caught; retain b782f3fd28169af9
```

| 场景 | PSCI 调用 | 发布的 CPU | 结束时仍保留 |
|---|---|---|---|
| 正常启动、镜像返回、同会话再装一次 | 版本查询 + 3 个 `CPU_ON`；第二次一个都不发 | 0–3；第二次只有 0 | 第一次的页 |
| PSCI 1.0 | 版本查询 + 3 个 `CPU_ON` | 0–3 | 页面 |
| 主核在安全态 | 无 | 0 | 无 |
| `PSCI_VERSION` 返回 −1 | 只有版本查询 | 0 | 无（页面已释放） |
| PSCI 0.1，之后再装一次 | 先只有版本查询，第二次 3 个 `CPU_ON` | 先 0，后 0–3 | 第二次的页 |
| 三个 `CPU_ON` 都被拒 | 版本查询 + 3 个 `CPU_ON` | 0 | **页面**（发过调用） |
| 设备树报 1 个 CPU，之后报 4 个 | 先无，后 4 个调用 | 先 0，后 0–3 | 第二次的页 |
| 启动后配置表安装失败 | 4 个调用 | — | 页面 |
| 事件、页面分配被拒，或表已存在 | 无 | — | 无 |
| ITARGETSR0 不对，或主核 SMP 为 0 | 无 | 0 | 无 |
| CPU2 返回 ALREADY_ON | 4 个调用 | 0、1、3 | 页面 |
| CPU1 返回 0 但没执行 | 4 个调用 | 0、2、3 | 页面 |
| 发给 CPU3 的 SGI 丢失 | 4 个调用 | 0、1、2 | 页面 |
| CPU2 以 Hyp 模式进入 | 4 个调用 | 0、1、3 | 页面 |

**对照组：** 把 remove 和安装出错路径改回直接释放页面。假唤醒后三个副核都执行到了被重用的内存，回放发现了这一点。

**12 个变异全部被发现：**
- remove 释放页面；
- 出错路径释放页面；
- 只在有核返回 0 时才保留；
- 没发 `CPU_ON` 也保留（照搬登记调用版的规则）；
- remove 后忘记已保留的页；
- 之后的安装再启动一次；
- 跳过 GIC 接口检查；
- 跳过 SMP 检查；
- 启动后才查 SMP；
- 门控检查未启动的核；
- 页 n 用接口 n+1；
- 不打印 PSCI 行。

**ARM 扫描**沿用 `../cpu-ap-retain` 的检查（`.text` 共 7460 字节）：
- 外部引用只有 EFI、打印和 `mem*` 函数；
- 没有协处理器、系统、屏障、调用类指令；
- 构造不出外设地址。

## 局限

- PSCI 一侧是假设的夹具。板上报告的版本、`CPU_ON` 的返回值，都要在板上读了才知道。
- EFI 服务、缓存和副核一侧都是模型，局限与 `../cpu-ap-retain` 和 `../cpu-psci-launch` 相同。
- 一次启动之后，同一会话里再引导别的系统不在覆盖范围内；这一点与原版相同。

## 下一步：板级接入（还没做）

- **要做什么：** 照 `../cpu-ap-board` 做一个 PSCI 版本。
  - `ap-board.c` 里的 `mab_smc` + PMC 读写，换成一个 `mab_psci(fn, a1, a2, a3)`；
  - 发布器改为包含 `ap-psci.c` 和 `ap-retain-psci.c`；
  - `build.py` 和 `replay.py` 里"整个固件只有一条调用指令、在 `mab_smc` 里"以及 PMC 模型的检查，都要改成 PSCI 版。
- **还没定的一处：** 板上较新的前级固件，调用之后会保留哪些寄存器，目前没有依据。
  - 公开的 Linux 调用方把 r0–r3 都当作会被改写；
  - 所以接入层应把 r0–r3、ip、lr 都声明为会被改写，比原版 `mab_smc` 更保守。
- **约束不变：** 和其他项一样，只做离线链接和回放，不打包。

## 文件

| 文件 | sha256 |
|---|---|
| `ap-retain-psci.c` | `b782f3fd28169af9eac91151a76d55c2698a4945481977e580f4cd94a6a631f1` |
| `check.py` | `7f566ed748b4911dfa8fe6d674c6fb67e8692873296691f0237bef8b523293b9` |
| `receipt.json` | `51913356ba9335b45cc0400f0bd74ab47336bdbb2040d2a800d90d71ee861d6f` |

上游文件按哈希固定，回执的 `pinned_inputs` 有完整列表：
- `../cpu-ap-retain` 的 `check.py`、`ap-retain.c`、`receipt.json`；
- `../cpu-psci-launch` 的 `check.py`、`ap-psci.c`、`receipt.json`；
- 以及它们各自固定的文件。

2026-12-19 重跑了 `../cpu-ap-retain` 和 `../cpu-psci-launch` 的 `--verify`，都通过。
