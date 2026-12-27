# Mocha R7：Windows 启动前的板载 SDIO 无线模块探测（方案）

**状态：【离线】2026-12-14 写成的方案；同日按机主"现在"实现，并通过离线复验（`README.md`，`receipt.json` `093e3799…`）。** 实现中发现的几处不准确已在本文标出，见 `README.md` §1。**未打包，未上板。** 打包要机主说"授权打包"，上板要机主说"可以开始本次测试"。

本方案只用我们自己写的 `wifi-board/` 代码，不改它的任何文件。只碰 SDMMC1 主机、WLAN 模块的电源脚和与之相关的时钟、复位与引脚寄存器。不碰 TF 卡所在的 SDMMC3，不碰 eMMC 所在的 SDMMC4，不写任何存储，不给模块下载固件，不开射频。

## 0. 为什么做

WiFi 的优先级高于 GPU。目前无线这条线全部停在【离线】：

- 驱动候选 0.2.0.3/4/5 在模型和回放里通过，从没上过板；0.2.0.5 在 2026-12-13 已经逐字节复现。
- 原卡 Check 路线（`../../windows-desktop/AVWIFI-15035-R6.md`）要在原卡上装驱动，违反"不改原 TF 卡""不新建安装入口"两条约束，走不通。
- `../../wifi-board/README.md` 第 3 行写明，**实物芯片 CIS、Windows 设备启动和无线中断电平都还没有板上记录**。

其中最关键的未知是芯片的身份。两个 INF 都只绑定 `SD\VID_02D0&PID_4354`（`../../wifi-ndis/MochaWlan.inf` 第 14 行，`85b45f83…`；`../../wifi/MochaSdio.inf`，`ef8e2a8d…`）。`4354` 来自 Linux 的产品表，不是实测：

- 【源码事实】原厂板文件在 `CONFIG_MMC_EMBEDDED_SDIO` 打开时会把身份写死成 `02d0:4329`（`.deps/mocha-touch-kernel-temp/arch/arm/mach-tegra/board-ardbeg-sdhci.c:159-173`，`7861f71c…`）。
- 【源码事实】原厂 Mocha 配置没有打开这个选项（同目录 `arch/arm/configs/mocha_user_defconfig:3438`，`b8573bc9…`），所以原厂内核读的是芯片的真实 CIS。可是这个值没有人记录过。

如果真实身份不是 `02d0:4354`，那么在 Windows 里装哪个驱动都不会被匹配上。这件事只能在板上读一次才知道。`mocha_wifi_probe()` 原本就是为这一步写的，只是 README 里假定用串口或调试器来读结果。本方案把结果打到屏幕上，照一张相。

## 1. 要回答的问题、上板前提与范围

**要回答的问题：** 在 Windows 之前，我们自己的 `mocha_wifi_prepare()` 和 `mocha_wifi_probe()` 在实机上能不能做到以下几步：
1. 给 SDMMC1 和模块上电；
2. 让模块以 SDIO IO 卡的身份应答；
3. 读出 CIS 身份；
4. 让 CMD52 和 CMD53 读同一个地址，结果一致；
5. 最后完成冷重启。

读出的身份和 INF 绑定的 `02d0:4354` 是否一致。

**上板前提：**
- 本目录的实现和打包都已通过离线检查（§6）；
- 机主说"可以开始本次测试"；
- TF 卡已取出，平板处于 fastboot。

和 CPU 那几次探测不同，本方案**不依赖** CPU 线的任何结果。

**不回答的问题：**
- 不启动 Windows。观察器显示完结果就停住。
- 不验证 Windows 驱动，不验证 F2 数据通路。不下载 WLAN 固件，因此不能证明中断来源。中断那三项只记录（§4 末尾）。
- 不读 EEPROM 板号，不读 MAC，不碰 NVRAM 和射频设置。

## 2. 依据与已有的离线结果

### 2.1 探测代码（不改）

| 文件 | SHA-256 |
|---|---|
| `../../wifi-board/mocha_wifi.c` | `dc3ba81ac268c3bc68f64c9342a5b2d3c2083716e60394356e8b11891cbddc39` |
| `../../wifi-board/probe.c` | `fe7014ee8d4968a6c4ba84e1963772e4402e7f3a228c4a9a21224ecdcffc43a6` |
| `../../wifi-board/mocha_wifi.h` | `3d0864ab7401b4a5b836d8aeeafb8205792372dba5c5cfe80e317decacbd54f2` |
| `../../wifi-board/io.h` | `818fde40d3d7db9afa39f8b105f8b1d7129d56f684b2f646a4ae0b3b4756413d` |
| `../../wifi-board/verify.py` | `26a69cbd5ee57b04a22f5df8028752e5bf28b9e79805835f12eb1b7855f68614` |
| `../../wifi-board/build.py` | `868835bb1974fa3d4d2af20b1d38e1001824929b28e7e10d20f6e5da35bdee29` |

`mocha_wifi_probe(delay, &r)` 的流程（`probe.c:207-217`）：
1. 清零结果结构；
2. 调用 `mocha_wifi_prepare()`：解除 SDMMC1 的 IO_DPD2；配置引脚；PX7（WLAN_PWR）先拉低 100 ms 再拉高 100 ms；SDMMC1 时钟取 PLLP 分频到 48 MHz；主机复位；切到 1.8 V；做焊盘校准；
3. 依次执行：
   - 步骤 1：识别，发 CMD0/5/3/7；
   - 步骤 2：读 CCCR，再读 common/F1/F2 的 MANFID；
   - 步骤 3：打开 F1，等待 IORx；
   - 步骤 4：对 F1 `0x1000a` 各做一次 CMD52 和单字节 CMD53，并比对两者；
   - 步骤 5：打开中断使能，采样 25 次，间隔 1 ms，然后恢复原使能值；
   - 走完后 `step=6`；
4. **无论成败，最后都再调用一次 `mocha_wifi_prepare()`，把模块再冷重启一次。**

【源码事实】原厂的 WLAN 上电函数只做两件事：拉 `ARDBEG_WLAN_PWR`，然后 `mdelay(100)`（`board-ardbeg-sdhci.c:278-286`）。我们的 PX7 时序与它一致，原厂代码里也没有额外的 32 kHz 时钟步骤。

### 2.2 本次复现【离线】

2026-12-14 做了一次复现。做法是在临时目录里加载 `wifi-board/build.py` 和 `verify.py`，把 `OUT` 指到 `/var/tmp` 下的临时目录。这次复现**不写项目里的任何文件**，结束后临时目录已自动删除。结果如下：

- `build.json` 与现存的 `build/windows-avwifi-15035/wifi-board/build.json`（`0cf17e2c…`）逐字节相同。其中 7 个产物全部吻合，包括 `mocha_wifi.o` `25e7841c…`、`probe.o` `f7c40c4c…`、`mochawifi.sys` `122068c1…`。
- `model.json` 与现存的同名文件（`1a3d37b0…`）逐字节相同。7 个场景的结果如下：

  | 场景 | status | step | restore |
  |---|---|---|---|
  | active | 0 | 6 | 0 |
  | quiet | 0 | 6 | 0 |
  | no_card | 10 | 1 | 0 |
  | bad_cis | 12 | 2 | 0 |
  | r5 | 13 | 4 | 0 |
  | mismatch | 15 | 4 | 0 |
  | dpd_stuck | 2 | 0 | 2 |

- `oem_board.py` 只调了 `inspect()`。它读的是本地缓存的 DTB（`4a274221…`），**没有加 `--fetch`，没有联网，也没有写文件**。得到的结果与现存的 `oem-board.json`（`597b591f…`）相同。

### 2.3 这段准备代码已经在实机上跑过一次【真机，但返回值没有记录】

R6 桌面固件 `build/windows-touch-15035-0.2.1.0-r6/desktop/mocha-tf-r6.img`（`c56fa2f65b9c1478d840f90a4bb10f1b0240c88857c381c0bfdfe4e0a8d9947c`）由 `windows-desktop/avwifi-board/build_board.py`（`2d805417…`）生成：
- 第 60 行在装 ACPI 表之前调用 `mocha_wifi_prepare(udelay)`；
- 第 69 行用同一份 U-Boot GCC 配方编译 `mocha_wifi.c`；
- 它的 `firmware.nm`（`a03de843…`）里有 `80a82af4 T mocha_wifi_prepare`。

2026-11-29，这个固件用 `fastboot boot` 在实机上启动了原卡的 Windows 桌面（`build/windows-touch-15035-0.2.1.0-r6/physical-acceptance.json`）。所以 PX7 冷重启和 SDMMC1 主机初始化**在实机上执行过一次，之后 Windows 照常启动**。但当时没有记录返回值，也没有记录选中的是哪一份 DSDT。所以"准备成功"不能算【真机】。

### 2.4 triad-r7 底座不碰 SDMMC1【源码事实】

- U-Boot 的设备树 `build/u-boot-src/arch/arm/dts/tegra124-xiaomi-mocha.dts`（`817b1653…`）只定义了 `sdmmc3: sdhci@700b0400`（第 479 行）和 `sdmmc4: sdhci@700b0600`（第 490 行），没有 SDMMC1。
- `passive-board/link_checks.py:89` 和 `board/checks.py:99` 都要求 `mocha_wifi_prepare` 不在链接里。

因此，探测是这台机器开机后第一段碰 SDMMC1 的代码，不会和 U-Boot 自己的 MMC 状态冲突。

### 2.5 用 U-Boot 的 GCC 配方编译【离线】

在临时目录里，用 `cpu-mp-field/build.py`（`9d45b0e5…`）提供的 `fw.compile_object(mp.RECIPE, …)` 编译了两个文件，编译选项与 `gpu-board-facts` 的 `FACTS_FLAGS` 相同，另加 `-I wifi-board`。结果：

- `mocha_wifi.o` 只导出 `mocha_wifi_prepare`，没有任何外部依赖；
- `probe.o` 只导出 `mocha_wifi_probe`，唯一的外部符号是 `mocha_wifi_prepare`；
- 两个目标文件里的间接调用全都是 `blx r5`/`blx r6`，也就是传进来的延时函数；屏障只有 `dmb`/`dsb`（来自 `io.h`）；没有 `memset`，也没有其他库调用。

**实现时更正（`README.md` §1）：** 实现里没有沿用 `FACTS_FLAGS`，改为只用 U-Boot 配方本身，即 `-Werror` 加暂存目录。这与 R6 桌面固件编译 `mocha_wifi.c` 的方式相同。原因是 `FACTS_FLAGS` 里的 `-mabi=aapcs` 会把这两个目标文件标成可变大小枚举，而 U-Boot 其余部分是 32 位枚举，链接器会报警告。换选项后链接出的代码字节不变，上面三条结论照样成立。

## 3. 镜像：在身份底座上改两处

底座与 `../gpu-board-facts` 和 `../cpu-board-facts` 相同：`../cpu-mp-field` 复现出的身份对照链接（`build.py` `9d45b0e5…`），也就是 12 月 7 日和 12 月 12 日上板镜像的底座。没有任何 AP 组件，也没有 MP 查询。

1. **启动器重新编译**（暂存副本，精确文本替换，与 `gpu-board-facts/build.py` 的 `insert_observer` 相同）：
   - 在 `windows-desktop/sd_diagnostic.c`（`9b49c290…`）第 96–97 行之间插入 `mocha_show_wifi_probe();`，也就是 `do_bootefi_exec` 之前、RAM ESP 上的 Windows 映像已经验过之后。**实现时发现（`README.md` §1）：** 观察器永不返回，编译器因此把它后面的 `do_bootefi_exec` 调用整个删掉了；链接后检查改为确认分派路径里已经没有这条调用（与 `../cpu-ap-smcpub` 相同）；
   - 加入 `#include "observe.h"`。
2. **加两个目标文件**：用 U-Boot GCC 配方编译未改动的 `wifi-board/mocha_wifi.c` 和 `probe.c`（`-I wifi-board`），放在启动器之后。除此之外的链接输入全部与对照链接相同。

`observe.h` 的观察器（草案）：

```c
static noinline void mocha_show_wifi_probe(void)
{
	struct mocha_wifi_probe_result r;
	u32 v[29], sum = 0;
	int ret, i;

	puts("\nMocha R7 | SDIO probe before Windows (SDMMC1 + WLAN power only)\n");
	puts("probing SDMMC1 0x700b0000: power cycle, CMD0/5/3/7, CMD52/53\n");
	video_sync_all();
	ret = mocha_wifi_probe(udelay, &r);
	/* v[] 按 §4 的顺序取 29 个值，sum = rotl(sum, 1) ^ v[i]，与 gpu-facts/1 相同 */
	puts("begin schema=wifi-probe/1\n");
	/* 10 行 printf，每行 2–3 个 %08x */
	printf("end result=probed sum=%08x\n", sum);
	puts("Mocha R7 | SDIO probe done | module power cycled | Windows will not start | hold power to turn off\n");
	video_sync_all();
	for (;;)
		asm volatile("wfi");
}
```

为什么停住、不继续进 Windows：
- 探测会写硬件；
- triad-r7 的 DSDT 里没有 `\_SB.SDC1`，进了 Windows 也得不到任何新信息；
- 停住可以保证每次只有一个判据、一张照片，然后关机。

这与 CPU 那几次探测的收尾一样。

镜像打包到 `build/windows-triad-r7/ram-wifi-sdio-probe-1/mocha-triad-wifi-sdio-probe-1.img`，打包时再定。RAM 盘与之前各次相同，只有 U-Boot 不同。

## 4. 屏幕（schema `wifi-probe/1`）

一共 14 行：开始 2 行，结果 12 行，最后 1 行停机说明。每个数值都按 `%08x` 打印，与之前各次的抄录格式一致。29 个值按下表顺序计算校验和：

```
begin schema=wifi-probe/1
status ret=… probe=… restore=…      v0 返回值  v1 probe_status  v2 restore_status
last step=… cmd=… arg=…             v3 step  v4 last_command  v5 last_argument
host int=… resp=… present=…         v6 interrupt_status  v7 response  v8 present_state
card ocr=… fn=… cccr=…              v9 ocr  v10 functions  v11 cccr
cis0 at=… man=… prod=…              v12 common_cis  v13 manufacturer  v14 product
cis1 at=… man=… prod=…              v15 fn1_cis  v16 fn1_manufacturer  v17 fn1_product
cis2 at=… man=… prod=…              v18 fn2_cis  v19 fn2_manufacturer  v20 fn2_product
data ready=… cmd52=… cmd53=…        v21 io_ready  v22 cmd52_value  v23 cmd53_value
irq ien=… pend=… dat1=…             v24 irq_enable  v25 irq_pending  v26 dat1_irq_seen
wow level=… high=…                  v27 wow_level  v28 wow_seen_high
end result=probed sum=…
```

下面是用模型和改了身份字节的变体（§5 的 `inf_id`）生成的屏幕样例。这是【离线】样例，不是实测：

```
begin schema=wifi-probe/1
status ret=00000000 probe=00000000 restore=00000000
last step=00000006 cmd=00000034 arg=80000800
host int=00000101 resp=00000000 present=00000000
card ocr=a0ff8000 fn=00000002 cccr=00000032
cis0 at=00001000 man=000002d0 prod=00004354
cis1 at=00001100 man=000002d0 prod=00004354
cis2 at=00001200 man=00000000 prod=00000000
data ready=00000002 cmd52=00000080 cmd53=00000080
irq ien=00000003 pend=00000002 dat1=00000001
wow level=00000001 high=00000001
end result=probed sum=798b96df
```

**中断三项（`pend`、`dat1`、`high`）只记录，不进入判读行。** 这时模块里没有运行 WLAN 固件，安静是正常的。PU5 自带上拉，单独看到高电平也不能说明设备发出了中断（`wifi-board/README.md` "板型和板级资源"表）。

## 5. 判读器：行和判据（上板前固定，之后不改）

### 5.1 先判有效性：满足以下全部条件才判 MEASURED，否则判 INVALID

1. `begin` 行之后的 11 行都在，格式完全符合 §4；
2. 按 §4 的顺序算出的校验和等于屏幕上的 `sum`；
3. 每个值不超过它在结构里的类型宽度（u8 ≤ `ff`，u16 ≤ `ffff`）；
4. `ret == (probe ? probe : restore)`；
5. `probe` 在当前 `step` 下是代码能返回的值，`restore` 是 0 或者是准备函数能返回的值。各步骤允许的取值来自 `mocha_wifi.c` 和 `probe.c`：

   | step | 代码能返回的 probe 值 |
   |---|---|
   | 0 | 2 PAD_POWER，3 PINMUX，4 PARENT_CLOCK，5 HOST_RESET，6 PAD_CALIBRATION，7 POWER |
   | 1 | 8 CLOCK，9 TIMEOUT，10 COMMAND_ERROR，11 NO_IO_CARD |
   | 2 | 9，10，12 CIS_ERROR，13 R5_ERROR，14 UNSUPPORTED_PROBE |
   | 3 | 9，10，13 |
   | 4 | 9，10，13，15 DATA_MISMATCH |
   | 5 | 9，10，13 |
   | 6 | 0 |

6. 如果 `step=6`，还要同时满足：`fn ≥ 2`，`cmd52 == cmd53`，`ocr` 第 31 位为 1。

### 5.2 行

下文所说的"INF 身份"指以下两条同时成立：
- `cis0` 为 `02d0:4354`；
- `cis1` 为 `0000:0000`（F1 没有自己的 MANFID）或 `02d0:4354`。

| 行 | 条件 | 含义 | 下一步（预先定好） |
|---|---|---|---|
| **W1** | `step=6`，`probe=0`，`restore=0`，INF 身份 | 我们自己的 pre-OS 代码在实机上给模块上了电，完成了枚举，读出了 CIS，CMD52/53 一致，退出时冷重启成功；身份与两个 INF 一致 | 硬件这一层成立。下一步在 Windows 侧，需要另写方案。已知阻碍是：在不改原卡、不新建安装入口、不降低签名策略的前提下，怎样让已签名的驱动在 Windows 里加载 |
| **W2** | `step=6`，`probe=0`，`restore=0`，身份**不是** INF 身份 | 硬件成立，但 INF 绑定的 ID 和实物不符，现有驱动不会被匹配 | 离线按实测身份修订两个 INF 的硬件 ID，形成新候选；重新签名另需机主配合 |
| **W6** | `step=6`，`probe=0`，`restore≠0` | 枚举成功，但退出时的冷重启失败 | 离线分析这一步的准备函数返回码；不重复上板 |
| **W3** | `step` 为 2–5，`probe≠0` | 卡对 CMD5 有应答，但后面的某一步失败了（CIS、身份不是 Broadcom、IORx、R5、数据不一致） | 只离线分析屏幕上记录的那一步 |
| **W4** | `step=1` | 主机侧准备完成，但没有 SDIO IO 卡应答，或者一直没有就绪 | 离线对照原厂上电和时钟顺序；不盲目重试 |
| **W5** | `step=0` | 主机侧准备失败（DPD、引脚、时钟、复位、校准、电源） | 离线分析返回码对应的那个寄存器步骤 |
| **WS** | 拍照时屏幕最后一行是 `probing SDMMC1 …`，没有 `begin` 行 | 探测在 15 分钟内没有返回 | 不重复上板；离线分析 |
| INVALID | §5.1 任一条不满足，或者屏幕连 `probing` 行都没有 | 读数不可用 | 不做结论 |

如果 `restore≠0` 出现在 W3–W5，就在这一行后面附上 `+restore=n`，不另立一行。

**等多久：**
- 【离线】按模型，成功路径的延时调用合计约 0.43 s，失败路径更短。
- 【推断】卡应答正常时，较慢的几种情况各自的耗时：
  - CIS 全是空字节，每个函数最多遍历 4096 字节，3 个函数共约 12288 次 CMD52。总线是 400 kHz，每次约 0.45 ms，合计约 6 s；
  - CMD5 和 IORx 的等待循环各最多 1000 × 约 1.5 ms，各约 1.5 s。
  
  所以正常情况下应在 15 s 内结束。
- 只有每次等待都拖到接近 `20000 × 10 µs` 的超时（`probe.c:13`、`:35`）才可能拖到一小时以上，这属于病态情况。
- 规则：出现 `probe done` 行就拍照；如果 `probing` 行出现 15 分钟后仍没有 `begin` 行，就在那时拍照，判 WS。所以 WS 的确切含义是"15 分钟内没有返回"，不区分是停在某次访问上还是极慢。

### 5.3 判读器原型的设计校核【离线，临时，未入库】

在临时目录里用现有的 clang 版目标文件做了一次设计校核：用 `wifi-board/verify.py` 的 `CardModel` 跑出结果，按 §4 排版，再按 §5 判读。各变体的判读结果：

| 变体 | 判读 |
|---|---|
| 7 个原场景 | active/quiet → W2（模型故意用了假身份 `02d0:beef`）；no_card → W4；bad_cis、r5、mismatch → W3；dpd_stuck → W5 `+restore=2` |
| 把 common/F1 的身份字节改成 `4354` | W1 |
| F1 无 MANFID，common 为 `4354` | W1 |
| common 为 `02d0:4329` | W2 |
| 厂商不是 Broadcom | W3（step 2，status 14） |
| 合成：只有 `probing` 行 | WS |
| 合成：空屏 | INVALID |
| 合成：`sum` 末位抄错 | INVALID |
| 合成：某个值抄错 | INVALID |
| 合成：少一行 | INVALID |

每行至少有一个用例命中，没有误判。正式版本由 `replay.py` 实现，并且在**链接后的** U-Boot 代码上重跑（§6）。

## 6. 实现时要做的离线检查（`build.py --write/--verify`，写 `receipt.json`）

**目标文件检查**
- `mocha_wifi.o` 只导出 `mocha_wifi_prepare`，没有任何导入；
- `probe.o` 只导出 `mocha_wifi_probe`，只导入 `mocha_wifi_prepare`；
- 4 个源文件按 §2.1 的哈希固定。

**链接检查**
- 只替换启动器，只增加这两个目标文件；其他输入全部与对照链接相同；
- 没有 AP 组件，也没有 MP 查询。

**链接后检查**
- Windows 分派路径只到达观察器一次，位置就是原来 `do_bootefi_exec` 那一处；那条调用已被编译器删掉；`do_bootefi_exec` 的其他调用者与对照链接相同（实现时更正）；
- 观察器只调用 `puts`、`printf`、`video_sync_all`、`mocha_wifi_probe`，`udelay` 只作为参数取地址；观察器以 `wfi` 死循环结束，没有返回路径；
- 两个探测函数里的间接调用只有延时指针，没有 `mcr`/`smc`/`hvc`/`svc`/`msr`/`cpsid`/`wfi`；
- 物理块写和擦除的桩函数仍然返回 0；CPU0 单核表照旧嵌入。

**回放（`replay.py`）**
- 在 Unicorn 里运行**链接后的**观察器和探测代码，MMIO 用 `wifi-board/verify.py` 的 `attach_mmio(uc, scenario)`（文件哈希固定，不改它）。7 个原场景，加上 §5.3 的 4 个身份变体，每个都要落到预定的行。实现时又加了一个变体 `restore_fails`：退出时的主机复位一直不完成，用来覆盖 W6。
- 所有外设访问只能落在五个范围内。写入只能落在模型里记录到的 37 个寄存器上：
  - CAR：SDMMC1 时钟与复位；
  - GPIO：PX7 和 PU5；
  - APB：引脚和 SDIO1 焊盘；
  - PMC：DPD 和焊盘电压；
  - SDMMC1：`0x700b0000–0x700b01ff`。
  
  **对 SDMMC3 `0x700b0400`、SDMMC4 `0x700b0600` 的任何访问都判失败。**
- 屏幕文本、校验和、`ret` 的推导、`udelay` 调用序列（4 次 100 ms），以及结尾停在 `wfi`，都要与模型对上。
- 用合成屏幕对判读器做自检，覆盖 §5.3 的全部用例。

**变异检查（每个都要重新链接，并且必须被检查发现）**
- 少打一个值；两个值交换位置；校验和不做循环移位；
- 去掉 `wfi` 死循环，让流程继续进 Windows；
- 改调 `mocha_wifi_prepare` 而不是 `mocha_wifi_probe`；
- 延时指针传 `NULL`；
- 把探测基址改到 SDMMC3。

实现时又加了 4 个变异：探测前不刷新 `probing` 行；跳过出口的冷重启；把 WLAN 上电稳定时间缩短到 1 ms；去掉 CMD52/CMD53 比对。

**打包时（另需"授权打包"）**
- `pack.py` 照 `cpu-ap-iram1/pack.py` 的做法：重建并逐字节比对，写 `verification.json`；
- `fieldboot.py --check/--boot` 固定镜像哈希；`--boot` 只做 `fastboot boot`。

## 7. 上板流程（另需"可以开始本次测试"）

1. 用 AskUserQuestion 确认 TF 卡已取出、平板处于 fastboot（序列号 `YOUR_SERIAL`）；
2. `fieldboot.py --boot --tf-removed`，只执行 `fastboot boot`，不刷写、不擦除、不发 oem 命令；
3. 等 `probe done` 行出现，最长等 15 分钟（§5.2），拍一张照片；
4. 长按电源键关机。所有改动都在易失状态里：模块电源、SDMMC1 主机、引脚、时钟。断电后全部还原；
5. 抄录，按 §5 判读，写现场记录。照片只记哈希，不拷进项目。

## 8. 风险与边界

- **探测会写硬件，但范围有限：** 只涉及 §6 列出的 37 个寄存器，以及模块内部的 CCCR IOEx/IEN。这些都是标准 SDIO 寄存器，而且在出口处会冷重启，掉电即复原。不写 PMIC：SDMMC1 的 1.8 V 来自常开的 SMPS8，沿用原厂 LK 的设置。
- **最坏情况是 15 分钟内不返回（WS）：** 按住电源键关机即可，不留下任何持久状态。
- **身份判据依赖两个 INF 的现状：** 如果以后 INF 改了，W1/W2 的分界要按改后的 INF 重新确定，而且只能在下次上板之前定。
- **这一步不证明 WLAN 能用：** 即使得到 W1，也只说明硬件层和身份成立。离连上网络还有 Windows 侧加载、固件下载、F2 数据通路、中断这几道关。
