# Mocha R7：Windows 启动前的板载 SDIO 无线模块探测

**状态：【离线】2026-12-14 按机主"现在"实现，并通过离线复验。** 回执是 [receipt.json](receipt.json)，SHA-256 `093e3799c530400fd82bd2ae3bc5480da2648180be0a7b312b5a005f08b8e783`。**未打包，未上板。** 打包要机主说"授权打包"，上板要机主说"可以开始本次测试"。方案见 [PLAN.md](PLAN.md)，SHA-256 `15d766c8f36a36dddd470184093bfb0ecd39641bcf49a67159f2cf8bfcb1f910`。

这一版做了以下改动：
- 在身份底座上重新编译启动器；
- 把未改动的 `../../wifi-board/mocha_wifi.c` 和 `probe.c` 用 U-Boot 配方编译后加进链接；
- Windows 映像验过之后，由观察器调用 `mocha_wifi_probe(udelay, &r)`，把 29 个值和校验和打到屏幕上，然后停在 WFI 循环里，**不启动 Windows**。

`wifi-board/` 下的文件一个都没改。

## 1. 实现时对 PLAN 的更正

1. **编译选项。** PLAN §2.5 原本打算沿用 `../gpu-board-facts` 的 `FACTS_FLAGS`。实际改为只用 U-Boot 配方本身，即 `-Werror` 加暂存目录，这与 `../../windows-desktop/avwifi-board/build_board.py` 为 R6 桌面固件编译 `mocha_wifi.c` 的方式相同。原因是 `FACTS_FLAGS` 里的 `-mabi=aapcs` 会把两个目标文件标成可变大小枚举，而 U-Boot 其余部分用 32 位枚举，链接器因此报了警告。换选项后链接出的 raw 字节不变（都是 `61f686a9…`），警告消失。
2. **Windows 启动调用。** 观察器永不返回，GCC 因此把它后面的 `do_bootefi_exec` 调用整个删掉了。链接后检查改为确认三件事，与 `../cpu-ap-smcpub` 的做法相同：
   - `__wrap_main_loop` 里已经没有 `do_bootefi_exec`；
   - 观察器只在这里被调用一次；
   - `do_bootefi_exec` 的其他调用者与对照链接相同，都是 `efi_binary_run_dp` 和 `efi_bootmgr_run`。
3. **回放用例和变异都加了。**
   - 第一次带变异运行时，"某个值打两遍、漏掉旁边那个值"这个变异没被发现：模型的所有场景里，`wow level` 和 `high` 恰好相等。为此加了一个只测观察器的用例：用桩函数代替 `mocha_wifi_probe`，检查它收到的确实是 `udelay` 和一块栈上的缓冲区，再把 29 个值填成各不相同的数，逐字比对屏幕。
   - 加了变体 `restore_fails`，让退出时的主机复位一直不完成，用来覆盖 W6。
   - 变异从 PLAN 列的 7 个增加到 11 个，见 §5。

## 2. 复现

在 `triad-r7/` 目录下运行：

~~~sh
python3 -B wifi-sdio-probe/build.py --verify
python3 -B wifi-sdio-probe/replay.py --selftest
~~~

- `--verify` 会在 `/var/tmp` 下建临时目录，重建对照链接和探测链接，跑回放、判读器自检和 11 个变异，然后与 `receipt.json` 逐字节比较。2026-12-14 实测耗时约 2.5 分钟，结束后临时目录自动删除。运行时峰值约占 6.3 GB 临时空间：每个变异都重新链接一次，全都放在同一个临时目录里。
- `--write` 只在回执不存在时才写。
- 上板后用 `replay.py --judge 抄录文件` 判读，抄录文件每行对应屏幕上的一行。

## 3. 链接结果【离线】

| 项 | 值 |
|---|---|
| 对照 raw | `7e78f81c…`（`../cpu-mp-field` 复现，与 12 月 7 日、12 日上板镜像的底座相同） |
| 探测 raw | `61f686a9ee3857d8b0204f7c3a60ede244d986824000829d4894aae46b5f08ee` |
| 链接输入 | 392 → 394：替换 `diagnostic.o`，新增 `mocha_wifi.o`（`ceb6bf9c…`）和 `probe.o`（`4a656bbe…`） |
| 观察器 | `mocha_show_wifi_probe` `0x80a82918`，结尾是 `wfi` `0x80a82b68` 加 `b .-4` `0x80a82b6c` |
| 探测 | `mocha_wifi_probe` `0x80a838dc`；`mocha_wifi_prepare` `0x80a83038`；延时函数 `udelay` `0x80a7b720` 以字面量形式传入 |

目标文件和链接后的检查（`build.py` 的 `object_checks` 和 `linked_checks`）：

- **导入导出：** `mocha_wifi.o` 没有导入；`probe.o` 只导入 `mocha_wifi_prepare`。各自定义的函数集合固定：前者是 `bits32`、`set_pad`、`mocha_wifi_prepare`，后者是 `cis`、`command`、`direct`、`wait_event`、`mocha_wifi_probe`。
- **重定位：** 只指向上面这些函数。
- **指令：** 没有协处理器、系统、独占访问或 `wfi` 一类的指令；只有通过寄存器的间接调用，也就是延时指针，没有写 pc 的跳转。
- **调用关系：** 8 个探测函数只在彼此之间跳转。观察器依次调用 `puts`、`puts`、`video_sync_all`、`mocha_wifi_probe`、`puts`，接着 11 次 `printf`，最后是 `puts` 和 `video_sync_all`。
- **其他：** 物理块写和擦除的桩函数仍然返回 0；CPU0 单核表照旧嵌入；没有 AP 组件，也没有 MP 查询。

## 4. 回放结果【离线，模型值，不是预测】

链接后的代码在 Unicorn 里运行，外设用 `../../wifi-board/verify.py` 的 `attach_mmio()` 模型。参考对象是 `wifi-board` 自己回放的 clang 目标文件（`25e7841c…`、`f7c40c4c…`），在 `CardModel` 里跑同一个变体。每个变体都要满足：

- 外设访问序列（读：地址加宽度；写：地址、宽度加值）和 `udelay` 的参数与参考对象完全相同；
- 屏幕文本逐字相同；
- 判读结果是 MEASURED，并且落在预定的行上。

12 个变体合起来，写入的寄存器正好是 37 个，`replay.py` 的 `WRITES` 列出了全部地址。所有访问都落在 CAR、GPIO、APB 引脚、PMC 和 SDMMC1 `0x700b0000–0x700b01ff` 这五个范围内，**没有一次碰到 SDMMC3 或 SDMMC4**。

| 变体 | 行 | probe | restore | step | common 身份 | 外设访问次数 | 延时合计 |
|---|---|---|---|---|---|---|---|
| active | W2 | OK | OK | 6 | 02d0:beef | 691 | 0.426 s |
| quiet | W2 | OK | OK | 6 | 02d0:beef | 691 | 0.426 s |
| no_card | W4 | COMMAND_ERROR | OK | 1 | — | 165 | 0.401 s |
| bad_cis | W3 | CIS_ERROR | OK | 2 | — | 232 | 0.401 s |
| r5 | W3 | R5_ERROR | OK | 4 | 02d0:beef | 408 | 0.401 s |
| mismatch | W3 | DATA_MISMATCH | OK | 4 | 02d0:beef | 413 | 0.401 s |
| dpd_stuck | W5 | PAD_POWER | PAD_POWER | 0 | — | 2016 | 0.020 s |
| inf_id | W1 | OK | OK | 6 | 02d0:4354 | 691 | 0.426 s |
| inf_id_common_only | W1 | OK | OK | 6 | 02d0:4354 | 656 | 0.426 s |
| id_4329 | W2 | OK | OK | 6 | 02d0:4329 | 656 | 0.426 s |
| not_broadcom | W3 | UNSUPPORTED_PROBE | OK | 2 | 012d:beef | 337 | 0.401 s |
| restore_fails | W6 | OK | HOST_RESET | 6 | 02d0:beef | 10669 | 0.426 s |

另有一个只测观察器的用例，填入 29 个各不相同的值，屏幕 16 行，`sum=e41edf6e`。

判读器自检（`replay.py --selftest`）：
- 21 个用例全部判对，覆盖 W1–W6、WS 和 11 种 INVALID；
- 两块屏幕上每个十六进制位的 4 种单比特抄错，以及每一行缺失，共 1950 处，全部判为 INVALID。

## 5. 变异（每个都重新链接，回放必须发现）

| 变异 | 回放怎么发现的 | 链接后检查 |
|---|---|---|
| 一个值打两遍、旁边的值漏掉 | 只测观察器的用例：屏幕不同 | 通过 |
| 厂商和产品号对调 | active：屏幕不同 | 通过 |
| 校验和不做循环移位 | active：屏幕不同 | 通过 |
| 探测后继续启动 Windows | 观察器里没有 WFI | 也发现：分派又能到达 `do_bootefi_exec` |
| 只做准备、不做探测 | `mocha_wifi_probe` 不在链接里 | 也发现 |
| 延时指针传 NULL | 外设访问 0 次，参考对象是 691 次 | 也发现：`udelay` 没有传入 |
| 探测前不刷新 probing 行 | 事件顺序不同 | 也发现：调用顺序不同 |
| 探测基址改到 SDMMC3 | 外设访问序列不同 | 通过 |
| 跳过出口的冷重启 | 外设访问序列不同 | 通过 |
| WLAN 上电稳定时间缩到 1 ms | `udelay` 参数不同 | 通过 |
| 去掉 CMD52/53 比对 | mismatch：外设访问序列不同 | 通过 |

## 6. 范围与限制

- 只做了主机侧的链接、符号检查和 Unicorn 回放。**没有生成启动镜像，没有碰任何设备。**
- 卡、SDHCI 控制器，以及焊盘、时钟、复位、GPIO 寄存器都是 `wifi-board/verify.py` 的模型。身份、CIS 字节和中断电平都是合成值。回放只能说明代码会访问哪些寄存器、按什么顺序，屏幕上显示什么，以及判读器怎样判。它不能说明 BCM4354 模块和 Tegra124 在这块板上实际怎样响应。
- 参考对象是 clang 版，链接的是同一份源码的 GCC 版。两者比较的是外设访问、延时和结果，不是逐条指令。
- `udelay` 只检查参数，不检查实际耗时。

## 7. 文件

| 文件 | SHA-256 |
|---|---|
| [PLAN.md](PLAN.md) | `15d766c8f36a36dddd470184093bfb0ecd39641bcf49a67159f2cf8bfcb1f910` |
| [observe.h](observe.h) | `33e6eaf30a5bd425a658d821d6db9eeb1981b7df5771f6383f25df475bfc82d5` |
| [replay.py](replay.py) | `b7f7bb4bf139198677fe185daa6ee8505342407aacb3eaadb8edd631f1d79962` |
| [build.py](build.py) | `0ffac1889bc3e12f4e40e13c6f593d4474f3dfd042e79a6e7925a0e2d673c437` |
| [receipt.json](receipt.json) | `093e3799c530400fd82bd2ae3bc5480da2648180be0a7b312b5a005f08b8e783` |

另外固定了以下输入：`wifi-board` 的 4 个源文件和 `verify.py`、两个参考目标文件、`windows-desktop/sd_diagnostic.c`、`cpu-mp-field/build.py`。它们的哈希都记在回执的 `sources` 里。
