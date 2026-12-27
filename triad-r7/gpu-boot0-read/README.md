# Mocha R7：带门控的 GK20A `BOOT_0` 只读观察器

**状态（2026-12-13）：只做了离线链接、回放和变异检查【离线】，没有打包，没有上板。**

**同日快照的真机结果【真机】**：用本模块的 `replay.py --facts` 判 `../gpu-board-facts` 的抄录，门控为 `00000087`，即 SMPS45 两项、钳位、热复位状态都不满足。所以本观察器在交接时的状态下只会输出 `skipped`，**不提议打包或上板**。详情见 [../gpu-board-facts/README.md](../gpu-board-facts/README.md) 和 [../2026-12-13-gpu-facts-1-field.json](../2026-12-13-gpu-facts-1-field.json)。

- 打包成可启动镜像需要机主另行授权。
- 上板需要机主对那一次测试说“可以开始本次测试”，并按交接文档 §11 执行。

## 为什么做

[../gpu-board-facts](../gpu-board-facts/README.md) 的快照只读常开模块，从不碰 GK20A 寄存器窗口。它的说明写明：只有前 5 项检查都成立，才提议下一次单独读 `BOOT_0`，那一次仍要单独同意。

本模块把“下一次”离线准备好，并把提议条件变成运行时门控。每次启动都先复查供电、钳位、时钟、复位和内存客户端，条件全部满足时才读 `BOOT_0`，只读一次。不满足时一个字节也不碰 GK20A 窗口，输出与快照相同的数据。

读到 `BOOT_0` 能回答一个问题：Windows 交接时 GK20A 的主控单元能否响应，芯片 ID 是否就是驱动要选的 GK20A（`../gpu-upstream/boot0.c` 的 `selects_gk20a_hal`）。

## 运行时做什么

位置与快照相同：在 BSP 上、`do_bootefi_exec` 之前（[observe.h](observe.h)，`mocha_show_gpu_boot0()`）。

1. 读快照的 6 个常开寄存器和 PMIC 0x58 的 6 个字节，读法与快照完全相同。寄存器读取器就是 `../gpu-board-facts/gpu-facts.c`，原样复用，哈希固定为 `bc671e2e…`。
2. [gate.c](gate.c) 只用这 13 个已打印的值算出 `gate`。它是纯函数：链接后不调用任何函数，不保存栈帧，只读这 13 个值和自己的常量。
3. 只有 `gate == 0` 时，先打印并刷新一行 `reading GK20A BOOT_0 at 57000000`，再调用 [boot0-read.c](boot0-read.c)。
   - 读取器对 `0x57000000` 做一次 32 位读，链接后只有 `mov`、`ldr`、`bx` 三条指令。
   - 整个镜像里只有观察器调用它一次，镜像中也没有存它的地址。
4. 打印 `gk20a boot0=`（没读时是 `80000000`）和带校验和的结束行，然后停 30 秒，照常进入 Windows。

全程不写任何寄存器或 PMIC，不开时钟，不解除复位，不改供电。

## 门控：8 条，任何一条不成立就不读

`gate` 的第 k 位为 1，表示第 k 条不成立，判不出来也算不成立。第 0–6 条就是快照判读脚本的 7 条状态检查；第 7 条是新增的，比快照“前 5 项成立即可提议”的规则更严。

| 位 | 条件 | 依据 |
|---|---|---|
| 0 | SMPS45 配置为开（0x28 位 1:0 ≠ 0） | 两次采样必须一致，拓扑为独立 SMPS45（0x44 位 5 两次都为 0），电压档有效且在 0.7–1.4 V 之间，与 `../gpu-smps45-state/state.c` 的 `SmpsObserved` 完全相同 |
| 1 | SMPS45 状态为开（0x28 位 5:4 ≠ 0） | 同上 |
| 2 | 供电轨钳位已解除（`PMC_GPU_RG_CNTRL_0` 位 0 = 0） | `tegra12x_gpu_unpowergate()`（`powergate-t12x.c:449`）在 `:491` 写 0 |
| 3 | `gpu_ref` 已开（`CLK_OUT_ENB_X` 位 24 = 1） | `gpu_ref` 的时钟号是 184，即 X 组第 24 位（`tegra12_clocks.c:7594-7598`）；nvgpu 的 `PLLG_ref` 就是它（`:8328`） |
| 4 | GPU 已出复位（`RST_DEVICES_X` 位 24 = 0） | unpowergate 中解除复位 |
| 5 | `pll_p_out5` 已开（`PLLP_OUTC` 位 17、16 都为 1） | nvgpu 的 `pwr` 时钟就是 `pll_p_out5`（`tegra12_clocks.c:8330`），设为 204 MHz（`platform_gk20a_tegra.c:379-381`）；判法同 `../gpu-pwr-clock/decode.c` 的 `LocalOn` |
| 6 | 内存客户端没被要求热复位（`MC_CLIENT_HOTRESET_CTRL_1` 位 2 = 0） | unpowergate 末尾的 `tegra_powergate_mc_flush_done`（`powergate-t12x.c:499`） |
| 7 | 内存客户端热复位已解除（`MC_CLIENT_HOTRESET_STAT_1` 位 2 = 0） | 新增 |

### 原厂在读 `BOOT_0` 之前做了什么

**不用运行时电源管理的路径【源码事实】**

1. `gk20a_pm_init()` 先调 `gk20a_pm_enable_clk()`，打开 `PLLG_ref`、`pwr`、`emc` 三路时钟（`gk20a.c:1283-1285`、`:1139-1153`）。
2. 再调 `unrailgate`（`:1292`），走 `tegra_unpowergate_partition`（`platform_gk20a_tegra.c:371`），最后到 `tegra12x_gpu_unpowergate`。
3. 之后 `gk20a_init_client()` 调 `gk20a_pm_finalize_poweron()`（`gk20a.c:703`）。

**genpd 路径**

- 【源码事实】`gk20a.c:1252-1256` 登记了三个回调：上电 `power_on = unrailgate`、开时钟 `start = enable_clk`、恢复状态 `restore_state = finalize_poweron`。
- 【推断】执行顺序是先上电、再开时钟、最后恢复状态。本地没有 `drivers/base/power/domain.c`，这一点没有逐行核对。

**`gk20a_pm_finalize_poweron()` 本身**

- 读 `BOOT_0` 之前，它先写了 GK20A 的中断屏蔽和使能寄存器（`gk20a.c:821-842`），并重置 PRI 环（`:843`）。
- 然后 `gk20a_detect_chip()`（`:845`，定义在 `:784-800`）读 `mc_boot_0_r()`，偏移为 0（`hw_mc_gk20a.h`），基址 `TEGRA_GK20A_BAR0_BASE` 为 `0x57000000`（`iomap.h:87`）。
- **本观察器不做这些写操作。**

两条路径里，读 `BOOT_0` 时 `gpu_ref` 和 `pll_p_out5` 都已打开，这正是门控第 3、5 条。

另外，`tegra12x_gpu_unpowergate()` 自己也不会关时钟【源码事实】。它的注释写明（`powergate-t12x.c:471-475`）：首次上电时 GPU 参考时钟本来就开着，所以跳过开时钟；无论哪次，退出时都让参考时钟保持开启；GPCPLL 仍关闭，由驱动再开。函数末尾没有关时钟的操作。

这也说明，原厂内核假定它接手时引导程序已经打开了 `gpu_ref`。本板的链路是原厂引导程序 → 我们的 U-Boot → Windows。到观察器运行时这些时钟还开不开，正是快照要回答的问题。

引用文件的 SHA-256：

| 文件 | SHA-256 |
|---|---|
| `gpu-r6/board/references/kernel/drivers/gpu/nvgpu/gk20a/gk20a.c` | `e04e7602cd9a1e4f92820e4ee8a502f638f88a2fdcf4fddcb9b55b0856ad95b5` |
| `…/gk20a/platform_gk20a_tegra.c` | `5d4bf1d09b94f154311489ecc8394c20b7239c3a244ac0d1e996a848478dad06` |
| `gpu-r6/board/references/kernel/arch/arm/mach-tegra/iomap.h` | `3b4b595bc6e7f901fc1729ce9e87cc632747170c51639c306e0af2aef54aa678` |
| `.deps/mocha-touch-kernel-temp/arch/arm/mach-tegra/tegra12_clocks.c` | `d1b34ea0df2bc1f2c97be1411226c6129c4218b9cf21db5dfeda509c67c47a51` |
| `.deps/mocha-touch-kernel-temp/arch/arm/mach-tegra/powergate-t12x.c` | `bb6d39516be1af708fc12b2184b538ff436a45810c59c42e8497b2be2e69cd35` |
| `triad-r7/gpu-upstream/reference/drivers/gpu/nvgpu/gk20a/hw_mc_gk20a.h` | `3ba2199a091fe19dc997c95fff527f1452a7dcd08c694acf6cebc86b133762c1` |

## 屏幕输出（`schema=gpu-boot0/1`）

```
Mocha R7 | GK20A BOOT_0 before Windows (read only)
reading 6 registers
begin schema=gpu-boot0/1
pmc gpu_rg=XXXXXXXX
car enb_x=XXXXXXXX rst_x=XXXXXXXX pllp_outc=XXXXXXXX
mc hotrst_ctrl1=XXXXXXXX hotrst_stat1=XXXXXXXX
reading PMIC 0x58 on I2C bus 0
pmic chip=XXXXXXXX
pmic r44=XXXXXXXX r28=XXXXXXXX r2b=XXXXXXXX
pmic r2b=XXXXXXXX r28=XXXXXXXX r44=XXXXXXXX
gate=XXXXXXXX
reading GK20A BOOT_0 at 57000000          (只在 gate=00000000 时出现)
gk20a boot0=XXXXXXXX                      (没读时为 80000000)
end result=read|skipped sum=XXXXXXXX
Mocha R7 | read only | Windows continues in 30 seconds
```

- `sum` 覆盖 13 个值、`gate` 和 `boot0`，算法与快照相同（左旋 1 位后异或）。
- 若读 `BOOT_0` 时总线挂住，CPU 会停住，屏幕最后一行就是已经刷新的 `reading GK20A BOOT_0 at 57000000`。

### 判读

把 `begin` 到 `end` 之间的行抄进文本文件（含这两行），然后运行：

```bash
python3 -B replay.py --decode 抄录.txt
```

脚本依次做这些事：

1. 核对校验和与结构。它会拒绝这些情况：门控非 0 却出现了 reading 行或 `BOOT_0` 值；结束词与门控不符；门控有第 8 位以上的位。
2. 用主机编译的判读器重新算门控，并与屏幕上的 `gate` 比对。
3. 用 `../gpu-upstream/boot0.c` 解码 `BOOT_0`。键值为 `0x0ea` 时 `selects_gk20a_hal = true`。

快照（`../gpu-board-facts`，`schema=gpu-facts/1`）的抄录也能直接判：

```bash
python3 -B replay.py --facts 快照抄录.txt
```

它先用快照自己的解析和校验和检查，再给出这 8 条的结论和门控值，说明本观察器在那个状态下会不会读 `BOOT_0`。自检会核对：同一状态的快照屏幕和本观察器屏幕，必须得出同一个门控值。

## 离线检查结果【离线】

运行 `python3 -B build.py --verify`，与 [receipt.json](receipt.json) 逐字节比对。

### 链接

- **基线**：`../cpu-mp-field` 逐字节复现的身份对照链接，raw 为 `7e78f81c…`。
- **改动**：只把启动器换成调用观察器的版本，并在它后面加 3 个目标文件（`gpu-facts.o`、`gate.o`、`boot0-read.o`）。输入从 392 个变为 395 个，其余输入都是对照链接的原件。
- **链接结果**：raw `5d2aa25d0b1ef146f0ab6017fb3455348c4aa3f8bee624b9e4d39476d0d55520`，符号表 `0f65ecb4b29a92ff7d7d0c951248a54ebd7beaef266bf2a116a1340be802163c`。

### 链接后检查

- Windows 分派只在 `do_bootefi_exec` 前调用观察器一次。
- 观察器只调用以下函数，没有间接跳转：控制台、延时、两个 I2C 函数，以及 3 个新增函数。按地址顺序，调用 `mocha_gpu_boot0` 之前紧挨着 `puts`、`video_sync_all`。
- 3 个新增函数都不调用别的函数。
- 快照读取器的指令只有 `bx ldr str`。
- 门控不含 MCR、SMC、屏障或存储类指令。
- 物理块写和擦除桩仍然返回 0；只含 CPU0 的 ACPI 表还在。

### 门控交叉核对

链接后的 `mocha_gpu_gate` 在 Unicorn 里逐组运行，每组都与主机用 `MochaSmps45Observe` 和 `MochaPwrDecode` 算出的门控逐位比对，共 74,028 组，全部一致。8 个门控位每个都至少被触发 1,366 次。

| 用例组 | 组数 | 门控为 0 的组数 |
|---|---|---|
| 0x28 和 0x2b 的全部字节组合（两次采样一致） | 65,536 | 13,968，与手算一致：144 个控制字节 × 97 个合格电压档 |
| 拓扑位和两次采样不一致 | 75 | 25 |
| 查找失败、各位置读失败、非字节值 | 33 | 0 |
| 6 个寄存器各位逐一翻转 | 192 | 185（只有 7 个关键位会改变结果） |
| 固定种子伪随机 | 8,192 | 408 |

运行时，门控只读这 13 个值和自己的常量池，只写自己的栈帧，并且不改输入。

### 观察器回放

在 Unicorn 中运行链接后的整个观察器，共 21 个合成用例（不是预测）：

- 全满足 2 个：恰好 7 次读，第 7 次是 `0x57000000`，并且发生在 reading 行刷新之后；
- 单条不满足 8 个；
- SMPS45 拓扑或采样变化 2 个；
- 查找失败 1 个；
- 第 0–5 次 PMIC 读失败 6 个；
- 全 0、全 1 各 1 个。

不满足的用例都只有 6 次读，对 GK20A 窗口没有任何访问。所有用例都没有写外设，I2C 调用与快照相同，屏幕文字和校验和逐行一致，最后都是 30 秒延时。

### 抄录自检

拒绝了以下错误抄录：

- 单个数字抄错：2,688 处；
- 缺行：233 处；
- 结构错误：5 种。

### 变异

对 `gate.c`、`boot0-read.c`、`observe.h` 做了 21 处故意改坏，每处都重新链接，全部被回放拒绝。改法包括：

- 不看门控、门控取反、不调门控；
- 读两次、未刷新就读、读偏移 4、写窗口；
- 门控漏掉热复位状态或钳位、复位位错位、`pll_p_out5` 只看一位、忽略 PMIC 查找失败、只看第一次拓扑、忽略电压漂移、电压上限放宽到 1.5 V、ACTIVE 取错位；
- 不打印门控、校验和漏掉 `BOOT_0`、结束词对调、提示行刷新晚于读取、延时缩短。

各处被拦下的方式：

- 只有门控交叉核对能发现的有 4 处：忽略 PMIC 查找失败、只看第一次拓扑、忽略电压漂移，以及电压上限放宽（在穷举组合里）。21 个固定用例都看不出这 4 处。
- “不调门控”时，链接器把没被引用的门控函数整个丢掉了，回放在找符号时就拒绝了。
- 其余 16 处都在观察器回放中被拦下：在门控不为 0 时读了窗口、读了两次、读错地址、写外设、事件顺序不对或屏幕文字不对。

链接后检查另外独立拦下了其中 7 处，结论都记在回执里。

### 源文件

| 文件 | SHA-256 |
|---|---|
| `gate.c` | `03475887c755176f1c17e19f988af9a5d3380e63ff07c88e7dd5138819daad25` |
| `boot0-read.c` | `d458ba17d70615b4890a0de3ece2ec3237ed8b8edd4621404e75c0f06bb5cdda` |
| `observe.h` | `096722d1374a4dcbc4b090390ca084a635508d959cc013bead8659a85f672c42` |
| `replay.py` | `96184c4cf9e5023dc120834e60ee4207adf8f07d48085be2d88ff6231a9898ac` |
| `build.py` | `223664b11785f43665096703bc8c996fd7b3171203a50be38f8fd28ba3ce12fe` |
| `receipt.json` | `08f2dcb7d38915ed066dfb816314b089e3deba9225adc2660704949d475ab5d7` |

## 局限：明确不知道的

- **【推断】最可能的结果是门控不满足。** 本 U-Boot 不给 GPU 上电：快照说明写过，它只在安全态写 MC 视频保护寄存器，而本板在非安全态运行。若交接时 GPU 分区仍断电、被钳住或在复位中，本观察器只会输出 `skipped`，数据与快照相同。到那时，要读到 `BOOT_0` 就得主动执行上电序列（写 PMC、CAR、MC），那是另一类实验，需要另行设计和授权。
- **门控是必要条件，不是安全证明。** 原厂读 `BOOT_0` 前还写了中断寄存器、重置了 PRI 环。【推断】`BOOT_0` 在 GK20A 主控单元里，不经过 PRI 环。但这个板子在非安全态下读 `0x57000000` 会不会完成，本地没有任何依据。
- **门控只看一个快照。** 从快照到读取之间没有任何东西锁定状态。
- **I2C 和寄存器含义的来源有限。** `dm_i2c_reg_read()` 以下的 I2C 路径是对照链接里未改的目标代码，回放中用桩代替，没有模拟。寄存器含义来自原厂内核源码和本地判读器，没有核对 Tegra124 TRM。

## 上板建议（未执行，需机主同意）

建议的顺序如下：

1. 先跑已经打包、已经授权的快照镜像（`../gpu-board-facts`，不碰 GPU 窗口）。
2. 只有用本模块的 `replay.py --facts` 判快照抄录，得出 `gate` 为 `00000000`（8 条全满足），才提议打包并运行本观察器。
3. 如果快照显示不满足，本观察器上板只会输出 `skipped`，不值得占一次上板机会。

将来那一次的判据和停止条件：

- **成功**：屏幕出现 `end result=read`，`--decode` 校验通过，并且 `selects_gk20a_hal = true`。
- **门控不满足**：出现 `end result=skipped` 时，拍下屏幕，正常结束。
- **挂住**：屏幕停在 `reading GK20A BOOT_0 at 57000000` 超过 60 秒时，长按电源关机，保留照片。不重试。

## 回执

- `receipt.json` 的 SHA-256 为 `08f2dcb7d38915ed066dfb816314b089e3deba9225adc2660704949d475ab5d7`。回执里记录 `physical_boot=false`、`image_packed=false`、`physical_values=null`。
- 2026-12-13 用 `--write` 生成，用时 15 分 43 秒。
- 随后用 `python3 -B build.py --verify` 从头重建并与回执逐字节比对，结果通过，用时 14 分 57 秒：

  ```
  OK: 21 replay cases, 74028 gate cases, 21 mutations rejected; raw 5d2aa25d0b1ef146
  ```

  两次都比不含变异时（约 1 分钟）慢很多，主要是变异重新链接，加上当时主机上有其他程序占用 CPU。
