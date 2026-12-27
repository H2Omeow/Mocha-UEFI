# usb-otg-1：充电口接 USB 设备、给它们供 5V、插墙充时充得快

**状态（2026-12-27）：写好，在电脑上检查过【离线】。没有签名，没有写卡，没有上过平板。** 写卡脚本在 `../usb-card-1`。

## 1. 装上以后会怎样

- **插墙上充电器**：认出是充电器以后，每三秒加一档，从 0.9 A 加到 1.5 A。充电器带不动就退一档，不再试。
- **插电脑**：不变，仍按 USB 的 0.5 A。
- **插 OTG 转接头**：约两秒后平板给设备供 5V（最多 0.5 A）；拔掉转接头，半秒内停。键盘、鼠标、U 盘、集线器用 Windows 自带的驱动。
- 同一个口，接着 USB 设备时不能充电，也不能连电脑。

**供 5V 这一项现在还不会动作，要等带锁的显卡驱动第二版上卡**（第 4 节；锁已经写进 `../gpu-windows-driver-2`，2026-12-27 23:20 读过，和约定一致，那一版还没写完）。在那以前，自己带电源的集线器可以用来试 USB 口。

## 2. 两个文件

| 文件 | 做什么 |
|---|---|
| `MochaTouchVhf.sys` | 触摸、按键、电量驱动，多了供电和充电这一块（`src/`、`usb.patch`）。去掉这一块编出来就是 `../battery-1` 的那个文件，一字节不差 |
| `USB1.aml` | ACPI 表：打开 USB 口的时钟和收发器，告诉 Windows 这里有一个 USB 控制器。放在 `acpitabl.dat` 里，不用换固件 |

输出在 `build/windows-triad-r7/usb-otg-1`，都没有签名：

| 文件 | 大小 | SHA-256 |
|---|---|---|
| `MochaTouchVhf.sys` | 49,664 | `317499b316319280823d5fda88588239486af35b43d849a5836740144c38f580` |
| `USB1.aml` | 1357 | `d619a42c11589022cc735ed5100963cabec07402e362f23483d3f34395eda27f` |

## 3. 规矩

供 5V：

- 两次都看到转接头的 ID 脚接地才供；拔掉马上停。
- 口上已经有电就绝不供。下命令前再看一次。
- 电量 20% 以上才开始，低于 15% 停；电量不知道也不供。
- 最多 0.5 A。设备用电太多，芯片自己会断；试三次，之后要拔掉转接头才再试。
- 芯片三次不回答就停。停有两条路（充电芯片的寄存器、电源芯片的引脚），一条就够。
- Windows 死机：充电芯片自己的看门狗 40 秒后停止供电。
- 关机、重启、停用设备：先停供电，再把两个芯片恢复原样。

充电：

- 只改“从口上最多取多少电流”。充电电压、电池电流都不动。
- 数据线上认出是充电器才加；最多 1.5 A，这是 USB 标准允许的。
- 电池低于 5 °C 或高于 45 °C 就退回原来的档。
- 有一秒多没看到口的状态，就当可能换了线，重新认。
- 写回寄存器以前先读两遍，两遍一样才用。

## 4. 和显卡驱动共用的锁

电源芯片在 I2C5 上，显卡驱动开关显卡供电也走这条线。两边同时发，可能把错的值写进电源芯片。

- 锁是一个有名字的同步事件：`\BaseNamedObjects\MochaI2C5BusV1`。
- **由显卡驱动创建**（`IoCreateSynchronizationEvent`，创建出来是“空闲”），在 `gk_power_up()` 和 `gk_power_down()` 外面拿着；等锁要有时限，用完 `KeSetEvent`。还锁时控制器里不能有没发完的东西。
- 本驱动只打开，从不创建。打不开，就说明显卡驱动是没有锁的旧版：一次也不碰 I2C5，所以认不出转接头，也不供 5V；充电那部分照常。
- 锁出现以后不用重启，几秒内自己就会用上。

## 5. 在电脑上怎么查的

- `check.py`：把编好的文件真正跑起来，配 15035 自己的 `battc.sys`，芯片是模型。插拔、过载、芯片不回答、回答错、总线卡死、Windows 抢处理器、随时关机，都有。电量和按键原来的检查也用新文件重跑一遍。**172 项全过**（2026-12-27 19:18，23:28 又完整跑了一遍），结果在 `checks.json`。
- ACPI 表和 U-Boot 自己的初始化代码对照：同样的随机起点，写的每个值、先后都一样（`tests/test_table.py`，三处有意的不同写在里面）。时钟不对或收发器起不来时，表就不让 Windows 看到这个口，免得一读就死机。
- `defects.py`：故意弄坏一处，看检查抓不抓得到。**82 处全抓到**（19:23），结果在 `defects.json`。

查出来并改掉的：读错一个字节会把充电电压写错；芯片一时不回答时把充电器换成电脑，会沿用充电器的档；读错一个字节会让 5V 断一下；一只充电器带不动、降过档以后，换上好的也只能充得慢；表里一个掩码多留了两位旧值。

## 6. 只有平板能回答的

- `gpio7` 是不是真的接着充电芯片的 `OTG` 引脚【推断】。不是的话，记录里会写“下了命令但 5V 没出来”。
- 墙充实际能到多少毫安。
- 收发器的参数在这块板上合不合适。
- 时钟 PLLU 是不是 960/12、12 MHz。不是的话，表不会打开 USB 口，记录里有它的值。

## 7. 文件

| 文件 | 用途 |
|---|---|
| `build.py` | `--write` 编译一次，`--verify` 再编一遍对照 |
| `check.py`、`defects.py` | 见第 5 节 |
| `notes.py` | 读平板上的记录：谁插进来过、供了多久 5V、充电到哪一档。只读 |
| `src/supply.*` | 什么时候做什么，不碰硬件 |
| `src/pmic.*`、`src/port.*`、`src/usbdev.*` | 电源芯片、USB 口、和 Windows 打交道的部分 |

## 8. 调查笔记（英文）

### Charger bq24192 (0x6b, I2C2)
- Data sheet SLUSAW5B (pdf `676f680a…`): boost needs BAT > VBATLOWV, VBUS < BAT + VSLEEP, OTG pin HIGH and REG01[5:4] = 10, then 220 ms (9.3.1.5). REG01[0]: 0 = 500 mA, 1 = 1.3 A. REG08[7:6] = 11 while boosting. Faults: REG09[6], cleared by reading.
- Input limit without a host: PSEL high, OTG pin low = 100 mA; PSEL high, OTG high = 500 mA; PSEL low = 3 A (table 3). REG00[2:0] = 100, 150, 500, 900, 1200, 1500, 2000, 3000 mA; the ILIM pin still limits. REG00[7] = HIZ, may stay set after a 100 mA host.
- When the watchdog runs out, the registers go back to their defaults and boost ends. The stock kernel switches it off (REG05[5:4] = 0).
- Stock kernel `bq2419x-charger.c` (`d3b5e28e…`): boost = REG01 update only; the limit goes up step by step from 500 mA; `tps6591x_gpio7_enable(0)` with current > 0, `(1)` with none (443-447).
- Stock limits: USB host 500 mA, DCP and CDP 1.5 A (`tegra_udc.h` 41-43), 3000 mA for DCP on boards 1761/1784/1780, "h/w will do 2A" (`board-ardbeg.c` 490, `f9f222f3…`). `nvidia,boardids` of mocha begins with 1780.
- On the tablet, computer port: REG08 = 0x4c (USB host, limit reached, not charging); about 2.2 W.

### Power chip TPS65913 (page 0x59, I2C5 0x7000d000)
- GPIO: DIR 0x81, OUT 0x82, CLEAR 0x84, SET 0x85; gpio7 = bit 7 (`palmas.h`: base 0x280; `gpio-palmas.c` `3a54f299…`). Pinmux of the stock tree: gpio7 is a GPIO.
- ID: comparator and 16 uA source through 0x56/0x57, answer in 0x5f (bit 0 ground, bit 4 open); VBUS 0x54/0x55, 0x58, line 0x1c. All in `mocha_usb_power.c`, settling 300 ms.
- The graphics driver uses the same controller in packet mode for register 0x28 of page 0x58 (`gpu-windows-driver/hw/power.c`), at start and recovery only.

### Kind of charger
- `utmi_phy_charger_detect()` in `tegra11x_usb_phy.c` (`2161323e…`): USB1 + 0x830: clear PD_CHRG (bit 0), set OP_SRC (3) and ON_SINK (2), 100 ms, then + 0x408 bit 18 = charging port. The stock kernel does it in device mode with the pull-downs off. In host mode with nothing connected: to be checked.

### USB1 as a host
- Windows never uses the port as a device, so it can stay in host mode; with a computer or charger on the cable no device appears.
- Stock host pad settings: hssync_start_delay 0, elastic_limit 16, idle_wait_delay 17, term_range_adj 6, xcvr_setup 15 (fuses), lsfslew 0, lsrslew 3, hsslew_lsb 2 (`board-ardbeg.c` 316-341). Order of the writes: `utmi_phy_power_on()`; the U-Boot way: `usb_common_init()` as used by `mocha_winusb.c`.
- `usbport.inf`: `*PNP0D20` -> EHCI_SOC.Dev. Card registry: services usbehci, usbhub, usbccgp, HidUsb, kbdhid, mouhid, USBSTOR (start 3); DriverDatabase has PNP0D20, ROOT_HUB20, the storage classes.
