# battery-1：在 Windows 里显示电量

**状态（2026-12-27 00:27）：平板上能用【真机】。** 用户 23:58 说“电量能正常显示”；驱动自己的记录也从卡上读出来了（`../2026-12-26h-ap-desk4-wifi-1-battery-1-field.json`）：问了 491 轮，两颗芯片没有一次不回答；拔线、插线都报给了 Windows。和安卓对比、插墙上充电器还没有试。

**为什么从 72% 掉到 70%【真机】：** 那次插的是电脑 USB 口。充电芯片说“有电，输入已到上限，没在充”，电池同时往外放 162～322 mA；拔掉线时放 742～912 mA。也就是平板亮屏要用 3～3.6 瓦，那个口只给约 2.2 瓦，差的由电池补。显示是对的；要边用边充，得插墙上充电器，或者以后由驱动去设充电芯片（现在只读不设）。

在 `../keys-2`（按键、灭屏、按键灯）的基础上加了电量。还是只换一个文件 `MochaTouchVhf.sys`，不动启动镜像，不动注册表，不在 Windows 里安装东西。
不带电量这一部分时，编译出来的文件和 `keys-2` 的一字不差，所以按键和触摸没有被动过。

## 1. 会看到什么

- 任务栏右边出现电池图标，点开有百分比；接上充电器时显示在充电。
- 开机后约 5 秒出现。电量低于 10% 时要多等十几秒（原因见第 2 节）。
- 插拔充电器，5 秒内反映出来；百分比变了，20 秒内反映出来。
- 不显示“还能用几小时”。芯片给不出可靠的数，就如实报“不知道”。

读的是平板上本来就有的两块芯片：电量计 bq27520 和充电芯片 bq24192。**只读，从不往里写。** 充电本身仍由芯片自己管，和以前一样。

## 2. 怎样防止误关机

Windows 只要看到一次低于 5% 的读数，就会马上关机。所以读错一次绝不能报上去：

- 电量一下子变化超过 3%，要连着三次读数一致才算。
- 低于 10% 时，每变一格都要三次一致；如果是突然掉下来的，或者是开机后的第一个读数，要十次（约 20 秒）。电量计自己重启时会有几秒钟报 0%。
- 报低于 10%，但电压还在 3.8 V 以上，说明不是真的没电，按 10% 报。
- 读不到或者读出来不像话，一直保持上一次的值；连着六次不行，才报“没有电池”，和现在一样。

代价：有时会晚十几秒，或者短时间差 3% 以内。

## 3. 出错时

- 总线没反应：一次最多等 0.2 秒，等的时候不占处理器。以后每 2 秒再试一次，恢复了就重新显示。
- Windows 不给资源、电池登记不成：触摸、按键、灯照常，只是没有电量。
- 充电芯片没反应、电量计正常：按电流方向判断是在充还是在用。
- 驱动把经过记在注册表的设备项里（`MochaBattery`，740 字节，最多 10 秒写一次，平时每小时 7 次左右）。卡插回电脑后用 `notes.py` 看，只读。

## 4. 有了电池以后，Windows 会有的变化

现在 Windows 以为一直插着电。有了电池，拔掉充电器后它就用“使用电池”的那套设置。逐项查过【离线】，会有变化的只有这些：

| 什么时候 | Windows 会怎样 | 能不能改 |
|---|---|---|
| 不插电，5 分钟没人碰 | 关屏幕（插电时是 1 分钟，用户 12:47 自己设的） | 能，设置 → 系统 → 电源 |
| 剩 20% | 进入节电模式，后台程序少跑一些 | 能，设置 → 系统 → 电池 |
| 剩 10% | 提醒电量低 | 能 |
| 剩 5% | **自动正常关机** | 能，但建议留着，免得写到一半断电 |

都是 Windows 出厂的设置，写卡之前不用先改什么。

查过、不会变的：

- TF 卡、声音、USB 的驱动不会因为改用电池而去休眠。声音框架里有这种功能，但我们的声音设备没有开。
- 处理器还是四核，没有找到会因为用电池而关掉核心的设置。
- 平板没有睡眠状态，所以“15 分钟后睡眠”不起作用。
- 无线会被要求省电。我们的驱动会拒绝，Windows 内核里的无线部分不理会这个拒绝；**无线服务自己会不会在意，没有查到底**【推断：不会】。拔掉充电器后要看一眼 WiFi 还在不在。

## 5. 检查【离线】

真的 ARM 文件和 15035 自己的 `battc.sys` 一起，在模拟的芯片上跑。没有用虚拟机。

- `check.py`：89 项全过，约一分半。内容：
  - 100% 一路降到 0% 再充回来，每一格 Windows 都只看到一次，只在 5% 时关机一次
  - 每一条消息用六种方式各坏一次；电量快没时再来一遍；一个半小时里每二十条坏一条
  - 电量计重启、报乱数、不回答、拖着总线不放；固件把总线留成各种样子
  - 请求正等着时停下、重启、拿走设备；停下的那一刻正好轮到读数；144 种随机线程顺序
  - Windows 拒绝 13 样资源中的任何一样，触摸和按键照常
  - `keys-2` 的全部按键和灭屏场景，在电量同时工作时再跑一遍
- `defects.py`：故意弄错 78 处，全部被发现。
- `tests/test_level.py`：第 2 节的规则用另一种写法再写了一遍，两边对了 376 931 轮，全部一致。
- 一次读数约 6 毫秒，每 10 秒一次；充电芯片每 2 秒问一次，不到 1 毫秒。

检查时改好的：拿不到寄存器时，记录会一直停在“还没登记”。故意弄错时发现测试自己漏了 6 处，都补上了。

## 6. 还没有证明的

- ~~这条总线（I2C2）在平板上还从来没有用过。~~ 23:58 起知道它能用，电量计会回答，任务栏图标也有【真机】。
- ~~电流的正负号对不对。~~ 负数是放电，已由上面的记录证明：拔线时 −742～−912 mA，插着电脑 USB 口时 −162～−322 mA【真机】。正数（真的在充）还没有见过。

## 7. 上平板时看什么

1. 开机进桌面，等 30 秒，看任务栏的电池图标和百分比。记下来，回安卓后对比一下（差 3% 以内算对）。
2. 插上充电器，5 秒内应当显示在充电；拔掉，5 秒内变回来。看一眼 WiFi 是否还连着。
3. 触摸、音量键、电源键灭屏照常。
4. **第一次试时电量最好在 30% 以上**，这样就算读错，也离自动关机很远。
5. 正常关机，卡插回电脑，读记录：

```bash
python3 -B triad-r7/battery-1/notes.py --device /dev/sdX
```

## 8. 写卡时要注意的

- 新文件在装载时就需要 `System32\drivers\battc.sys`。写卡前必须核对卡上有这个文件，而且哈希是 `3802de46…`；没有它，触摸驱动整个装不上。
- 退路是换回 `keys-2` 的文件。
- 已经写了：`../battery-card-1`，回执 `../2026-12-26T234634+0800-card-battery-1.json`。

## 9. 文件

| 文件 | 内容 |
|---|---|
| `src/bus2.c` | 读总线 |
| `src/level.c` | 第 2 节的规则，不碰 Windows 也不碰硬件 |
| `src/batdev.c` | 和 Windows 的电池接口打交道 |
| `battery.patch` | 触摸驱动里的几处接线，加在 `keys-2` 之上 |
| `build.py` | 编译，`--verify` 重编并比对 |
| `check.py`、`defects.py`、`tests/` | 第 5 节的检查 |
| `notes.py` | 从卡上读记录 |
| `build/windows-triad-r7/battery-1/` | 编译结果：`MochaTouchVhf.sys`，40 960 字节，`81abe383729fac3a9d90a25c428a453cb20b7fc09e8a3576011bd000889f44cc`（没有签名） |

## 10. 调查笔记（英文，地址是 15035 安装镜像里文件的 RVA）

### Files looked at
| File | SHA-256 |
|---|---|
| ntoskrnl.exe | 4d543dcdce34d2dbc110e7d9e3c579d19574b2c68bdc75a205df3c9e0f8756d1 |
| battc.sys (System32\drivers = driver store battery.inf_arm_71eeb60e1d30f339) | 3802de4642b686603e72c54d375201f1af8ab7c50225b51de0a359215d34edb0 |
| CmBatt.sys | 56e3f9c45d966d1751005f5e7908b703fb10d6ebf63f58a56431d632d4b710e1 |
| kernel/bq27520_battery.c, kernel/bq2419x-charger.c | 5bb46530..., d3b5e28e... (public source, commit 8e2ed51f) |

### Hardware
- Gauge bq27520 at 0x55, charger bq24192 at 0x6b, both on I2C2 0x7000c400. tegra124-mocha.dts:56-69; tegra124-tn8-pmic-e1736-1000-a00.dtsi:24-73. The mainline dts also names an INA230 at 0x40 there.
- Registers, 16 bit, low byte first: 0x06 temperature, 0x08 mV, 0x0A flags, 0x10 remaining, 0x12 full, 0x14 current (signed), 0x20 percent, 0x2E design capacity (bq27520_battery.c:34-51).
- Stock Android trusts 0x20 as it is; 0 becomes 1; 100 only when the charger says done, otherwise 99 (301-309). Presence: flags bit 3 (241). Polled every 30 s.
- Charger status 0x08: bits 5:4 = 0x10/0x20 charging, 0x30 done; 7:6 input kind; bit 2 power good. Do not read 0x09 (faults, latched).
- 6520 mAh, 4.35 V cell (mainline dts 2495-2509). 6.52 Ah x 3.8 V = 24776 mWh.
- I2C2: clock number 54 = bit 22 of the H registers, source at CAR 0x198 (tegra12_clocks.c:8322). Set/clear: enable 0x328, reset on 0x308, reset off 0x30c (from lines 51-100: L address + 8).
- Pins GEN2_I2C SCL 0x70003250, SDA 0x70003254 (counted from the enum in U-Boot tegra124/pinmux.h; the same count gives the known 0x1a0/0x1a4 for I2C1).

### Firmware
- board-touch.dtb: i2c@7000c400 "disabled" (board-touch.dts:664/676), pins given as i2c2 (429-431). Clock and reset are left as the earlier stage had them: unknown.
- firmware.nm of tf-ap-desk4-wifi-1 and of ap-desk4-merge-4: no mocha_usb / winusb / bq24 symbol, so neither firmware talks to the charger.
- ACPI in firmware.bin 82659802...: ids ACPI0007, MCHA0001, MOCH0001/2/3/16 only. No PNP0C0A, no ACPI0003, no _BST/_BIF/_PSR, no 0x7000c400. MCHA0001 has no resources.

### Windows
- No compbatt.sys in 15035. The kernel is the composite battery: it registers for the interface {72631E54-78A4-11D0-BCF7-00AA00B7B32A} itself (0x542188, id 3) and sends the four battery requests itself (0x3347fc tag, 0x39670c information, 0x32f0f0 status, 0x441910 time).
- BatteryClassInitializeDevice (battc 0x6030) needs only version 1.0 or 1.1 and a PDO; it registers and enables the interface on that PDO. No check for PNP0C0A.
- BatteryClassIoctl (0x6480) keeps the four battery requests (returns pending) and gives back everything else as STATUS_NOT_SUPPORTED, not completed.
- If SetStatusNotify fails, battc asks for the status by itself, every 20 to 180 s (0x7188; BatteryMinPollRate, 0x9000). It calls the miniport from its own work item.
- First battery interface: SystemBatteriesPresent = 1 (0x33477c). No battery: "on the charger" (0x32f010). A failed status query drops the battery (0x3d5f64), which is the same as today.
- On the charger / on battery = bit 0 of PowerState (0x32e7dc). It selects the AC or the DC half of the power plan.
- Taskbar: stobject.dll listens to the kernel's battery states (0x62d0, 0x62e8, GUID 0x62f8) and reads through batmeter.dll. batmeter 0x39e4 opens each battery interface with GENERIC_READ|GENERIC_WRITE and needs ALL FOUR queries to succeed: tag, information, estimated time, status. So level 3 must answer 0xFFFFFFFF with success, not an error.
- Unknown capacity is no way out: batmeter would compute 0 %, the kernel 100 % (0x32eaf0).
- Critical level: 0x32e7c8 -> 0x32ea1c -> 0x32ea40 compares Capacity with max(DefaultAlert1, level % + 0.5 %) of FullChargedCapacity and acts on the FIRST low reading (0x3d5e52 -> 0x440b44). No check for the charger was found there. If the battery is already low when the limits are armed, it counts as done and nothing happens (0x3d5dd4).

### The card (registry copy read-2026-12-26T011753+0800)
- battery.inf_arm_71eeb60e1d30f339, cmbatt.inf_arm_af33d5e6bf62cf3a and the ids pnp0C0A, acpi0003 are in SYSTEM\DriverDatabase. Service CmBatt: start 3. No battery device, no battery interface. battc.sys itself was not read from the card.
- Balanced plan. Critical 5 %, low 10 %, reserve 7 %; critical action 2 (hibernate), override value 3 (shut down). HibernateEnabled 0.
- Different on battery (acdc.py lists all): display off after 300 s (on the charger: never in this copy, 60 s since 2026-12-26 12:47, both set by the user); wireless power saving 2 instead of 0; battery saver from 20 %.
- wifi-ndis/oids.c:140 refuses every power saving value except "none".

### Scripts here
reg.py, acdc.py (registry copy); imp.py, xrefs.py, consts.py, calls.py, users.py (ARM files); linktest/ (an empty battery driver, compiled with the set-up of keys-1/build.py and a battc.lib made from battc.def: builds without a warning and imports BATTC.SYS; not signed, not run).

### Found while writing the driver (2026-12-26 afternoon)
- Sign of the current: positive is charging. drivers/power/supply/bq27xxx_battery.c of the public mainline kernel ("Other gauges return signed value", curr > 0 -> CHARGING).
- battc.sys: SetInformation may be NULL (the worker then completes with 0xc00000bb). It keeps a status for 2 s unless BatteryClassStatusNotify was called. DllInitialize asks for connected standby (ZwPowerInformation 0x42): longest poll 180 s or 3600 s. When SetStatusNotify fails it polls, and the driver calls BatteryClassStatusNotify for every change anyway.
- battc.sys registers two interfaces: battery {72631e54-78a4-11d0-bcf7-00aa00b7b32a} and power meter {e849804e-c719-43d8-ac88-96b894c191e2}. Its notification is for {de246fc9-6529-4927-bed2-907856a9c14f}, which this tablet does not have. If the registration of the second interface is refused, battc.sys itself (0x60e0) gives back a notification that does not exist: not tried in the tests.
- Access: Everyone has read and write on the device, so batmeter can open it.
- Who does something else on battery. Of the drivers in use, only portcls, ndis, tcpip, monitor, pdc, volsnap and fvevol know {5d3e9a59-e9d5-4b00-a6bd-ff34ff516548} (AC or DC). portcls 0x22e50 reads ConservationIdleTime and PerformanceIdleTime from PowerSettings of the device, both 0 without that key; the audio device on the card has none. ndis tells the miniport "power profile changed", ours looks at surprise removal only (StaPnp). sdport, sdstor and sdbus use fixed idle times. Nobody imports PoRegisterDeviceForIdleDetection, the user of the device idle policy {4faab71a-...} (kernel 0x39ac34).
- Wireless power saving: the kernel part of nwifi ignores the refusal of our driver. What the WLAN service does with it was not traced.
