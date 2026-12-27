# CPU1–3：用标准 PSCI `CPU_ON` 启动的主核一侧（只在主机上）

**状态：【离线】2026-12-19。**
- 只在主机上编译和回放，没有接入任何板级构建，也没有打包。
- 没有连接设备，没有用虚拟机或 Windows。
- 方案见 `PLAN.md`。

## 这是什么

- `../cpu-public-callers` 的推断【推断】：板上的前级固件不接受登记调用，但可能提供标准 PSCI 0.2。
- 如果是这样，`../cpu-ap-launch/ap-launch.c` 的"登记 + PMC 上电"在这块板上走不通。
- `ap-psci.c` 的 `mpl_launch()` 是替代方案：用 `CPU_ON` 启动三个副核。其余部分都沿用已验证过的组件：
  - 副核页面的准备，与 `mal_launch()` 逐字节相同；
  - 入口桩 `ap-entry.S`（入口镜像 280 字节，`70360e42…`）；
  - 常驻代码、门控 `mwg_qualify()`、MADT 填表。

## 步骤

1. 准备并清好页面，然后执行一次屏障。
2. 不在非安全态：什么调用都不发。
3. 发 `PSCI_VERSION`（`0x84000000`），版本低于 0.2 或返回错误就停下。
4. 逐个副核：先屏障，再发 `CPU_ON`（`0x84000003`）。
   - 参数：r1 = 核号（Aff0），r2 = CPU0 页 + `0x800`，r3 = 该核页的物理地址。
   - 返回值原样记录，非 0 一律记为 `ON_REFUSED`，不解释是哪种拒绝。
5. 不碰 PMC、流控、EVP、CAR、IRAM，也不发登记调用。
6. 哪些核能发布，仍然只由门控决定。

## 回放结果

`python3 -B triad-r7/cpu-psci-launch/check.py --verify` 输出：

```
OK: 11 CPU_ON launch cases, 9 mutations rejected, pages identical to mal_launch
```

| 用例 | 启动结果（CPU1/2/3） | 门控 | 副核结束位置 |
|---|---|---|---|
| PSCI 0.2，三核都返回 0 | 都是 STARTED | 三核 OK | 都停在等待点 |
| PSCI 1.0 | 都是 STARTED | 三核 OK | 都停在等待点 |
| `PSCI_VERSION` 返回 −1 | 都是 NO_PSCI_0_2，只发了一次版本查询 | 三核 NO_ARM | 都未启动 |
| PSCI 0.1 | 都是 NO_PSCI_0_2 | 三核 NO_ARM | 都未启动 |
| 主核在安全态 | 都是 SECURE_STATE，没发任何调用 | 三核 NO_ARM | 都未启动 |
| CPU2 返回 ALREADY_ON（−4） | CPU2 为 ON_REFUSED | 只有 CPU2 NO_ARM | CPU2 未启动 |
| CPU3 返回 DENIED（−3） | CPU3 为 ON_REFUSED | 只有 CPU3 NO_ARM | CPU3 未启动 |
| CPU3 的页超出窗口 | CPU3 为 BAD_CONFIG，不对它发调用 | 只有 CPU3 NO_ARM | CPU3 未启动 |
| CPU2 以 Hyp 模式进入 | 都是 STARTED | 只有 CPU2 NO_ARM | CPU2 停在入口桩 |
| CPU1 调用返回 0，但核没有执行 | 都是 STARTED | 只有 CPU1 NO_ARM | CPU1 未执行 |
| CPU3 起来了，但 SGI 丢失 | 都是 STARTED | 只有 CPU3 NO_READY | 都停在等待点 |

**每个用例还检查了以下几项：**
- 调用序列和参数；
- 每个 `CPU_ON` 前都有屏障；
- 清缓存都发生在第一个调用之前；
- 没有 PMC 或登记调用的事件；
- 页面的系统区（+16 到 +0x800）没有被改动；
- MADT 行与门控掩码一致。

**另外两项：**
- 同一份输入交给 `mal_launch()` 和 `mpl_launch()`，准备出来的四个页面逐字节相同。哈希记在回执的 `pages_identical_to_mal_launch` 字段。
- 把第一个用例换一组寄存器垃圾值重跑，轨迹完全相同。

**9 个变异全部被发现：**
- 不查版本；
- 接受 0.1；
- 忽略 `CPU_ON` 返回值；
- 目标核号错一位；
- context_id 传入口地址；
- 入口传页基址；
- 不清入口页；
- `CPU_ON` 前不加屏障；
- 安全态下照样发调用。

**ARM 扫描**（`-O2 -march=armv7-a`，`.text` 共 2348 字节）：
- 只引用了 `memcpy`、`memset`、`memcmp`；
- 没有协处理器、系统、屏障、调用类指令；
- 构造不出 IRAM、GIC、CAR/流控/EVP、APB misc、PMC 地址，也构造不出登记调用号。

## 局限

- **PSCI 一侧是假设的夹具。** 板上的前级固件报告什么版本、`CPU_ON` 是否返回 0，都必须在板上读了才知道。这是 `../cpu-public-callers` §5 那项只读检查，需要机主同意。
- **这些都是模型：** 核上电、入口状态、缓存一致性、SGI 送达、时序。
- **没有板级接入层**，也就是实际发出调用的那段代码及其寄存器约定。它会是唯一含调用指令的地方，写法应参照 `../cpu-ap-board`；要写需另立方案。
- **没有接入任何镜像。** 任何上板使用仍然受 `EXPERIMENT-HOLDS.md` 约束。

## 文件

| 文件 | sha256 |
|---|---|
| `ap-psci.c` | `54b9e686075d943e542b52d34d549459003c4a8d2fc9a3d53bbd7d5294f03063` |
| `check.py` | `83a3525893762fe82626c044fe0dc123c248575117c1fe57a9da8760a3d3efc6` |
| `PLAN.md` | `39de212bb9b47f0554806c9c858f4bc76ed17c5654fbaac8ddd2f0ce85aebb46` |
| `receipt.json` | `7d7f584b5b014bd815d6674cdcca33f82750157ac65584e40bd5d9c3b96f6229` |

上游文件按哈希固定，回执里有完整列表：
- `../cpu-psci-entry/check.py`、`../cpu-psci-entry/receipt.json`；
- `../cpu-ap-launch` 的全部文件；
- `../cpu-witness-gate` 的全部文件。

这三个模块都没有改动。2026-12-19 重跑 `--verify` 均通过。
