# 开机时 CPU 供电与时钟的只读探测（2026-12-21）

状态：**已上板一次，四行读数拍到（见"上板结果"）。**

**注意（2026-12-22）：本镜像建在 `../mem-top` 的链接上，带着同一个缺陷：只有 1 颗核心。见 `../mem-top/README.md`。**

## 目的

Windows 下 CPU 停在开机档位 696 MHz（见 `../freq-mem/README.md`）。提频前必须知道固件启动时 CPU 的实际供电电压和时钟来源。
安卓运行时的 1050 mV 是安卓自己调的，不能代表开机值。

## 探测内容（`vprobe.c`，只读）

经 `ld --wrap=efi_watchdog_register` 在 EFI 初始化时运行一次，基线是 `../mem-top` 的链接（四核、复位、内存释放都在）。

| 屏幕行 | 内容 |
|---|---|
| `MVP PMIC 20-27 rc v20 … v27` | 供电芯片 `tps65913@58` 的 8 个寄存器：SMPS12 的 CTRL、TSTEP、FORCE、VOLTAGE，SMPS3 同样四个。`rc` 非 0 表示没找到芯片 |
| `MVP CAR …` | 时钟控制器：OSC_CTRL、PLLX_BASE、PLLX_MISC、CCLKG_BURST_POLICY、SUPER_CCLKG_DIVIDER、CCLKLP_BURST_POLICY，以及流控的 CLUSTER_CONTROL |
| `MVP XCPU HZ …` | U-Boot 按寄存器算出的 CPU 锁相环频率（十六进制，Hz） |
| `MVP THERM …` 或 `MVP THERM off …` | 先读时钟门控和复位两个字；温度模块的时钟开着且不在复位时，才再读它的 4 个字 |

四行显示后在屏幕上停 25 秒，然后照常启动 Windows。**不向任何设备写入。**

CPU 供电来自 SMPS123 这一路的依据：安卓内核 `tegra124-tn8-pmic-e1736-1000-a00.dtsi`（`tegra124-mocha.dts` 包含它），`smps123` 名为 `vdd-cpu`，700 到 1400 mV，与安卓下读到的范围一致。
电压换算（待读数后做）：VSEL 取低 7 位，`0.5 V + (VSEL − 6) × 10 mV`，RANGE 位为 1 时加倍。

## 主机校验【离线】

`build.py --write` 通过；链接 `22e505aa38dafe1da11d378a9c3ed3a50a991140a18e2874f8fc80ddcb4a6034`。输出 `build/windows-triad-r7/ap-desk4-vprobe-1/`。

- `../mem-top` 的全部检查在本次链接上结果不变；相对它只多 `vprobe.o` 一个目标文件，新符号只有本文件的 4 个，不在运行期映像内。
- 入口只被 `efi_init_obj_list` 调用；探测函数只调用查找设备、读寄存器、格式化、输出、取频率、刷新屏幕、延时。
- 仿真四种情形（温度模块开、时钟关、在复位、找不到供电芯片）：输出的四行与预置值一致；对设备地址零写入；
  温度模块关或在复位时不碰它；找不到供电芯片时不读任何寄存器；延时 25 次各 1 秒。

## 没有验证的

- 真机返回什么值。仿真里供电芯片和寄存器都是替身。
- 这几行字在屏幕上是否看得清（控制台字很小，需要近拍）。
- 这是探测版，启动多 25 秒，不是要长期用的固件。

## 镜像【离线】

`build/windows-triad-r7/tf-ap-desk4-vprobe-1/mocha-tf-ap-desk4-vprobe-1.img`，1,329,152 字节，
SHA-256 `480597d4905f9a61ddaf41540ef295b62dbe70d88097f86e344d336b636e39b0`。只用于 `fastboot boot` 临时启动，不刷写。卡不需要改动。
打包时核对：复位代码与已上板镜像相同；内存释放的界线常量在；探测函数和它的四个标签在镜像里各一处；不是封存镜像，也不是此前任何镜像（含 `8337a01b…`）。
`pack.py --publish`、`pack.py --verify`、`fieldboot.py --check` 通过（未查询设备）。

## 上板结果【真机】2026-12-21 23:17 启动

机主照片一张（未拷入项目），转录见 `../2026-12-21-ap-desk4-vprobe-1-field.json`：

```
MVP PMIC 20-27 00000000 00000011 00000002 000000c2 00000038 00000000 00000000 00000000 0000000?
MVP CAR 80000011 48107401 00040000 20008888 80000000 10000000 04004000
MVP XCPU HZ 297c1e00
MVP THERM off 01f42a22 00000000
```

- 供电芯片找到。SMPS12：CTRL `0x11`（开），FORCE `0xc2`（CMD 位置 1，VSEL 对应 1.10 V），VOLTAGE `0x38`（1.00 V）。最后一个值（`0x27`）超出屏幕右边，没读到。
- 【推断，未对照手册】CMD 位为 1 时输出由 VOLTAGE 决定，即 **1.00 V**；另一种读法是 1.10 V。按较低的 1.00 V 做计划。
- 时钟：晶振 12 MHz；PLLX 已开且锁定，M 1、N 116、P 1，即 696 MHz；CPU 时钟源是 PLLX。与 Windows 显示一致。
- 温度模块时钟关着，没有读它。即 Windows 下没有任何温度保护在工作。
- 进桌面和关机这次尚未报告。

## 上板判据

屏幕上出现四行以 `MVP` 开头的文字并被拍下来，之后 Windows 照常进桌面。看不到文字也不算硬件问题，只是需要换显示方式。

## 文件

| 文件 | SHA-256 |
|---|---|
| `vprobe.c` | `3213c5ce5370b0524e33d55cec7969cd7a57c379bbbc894aa50f3f25d2c18db1` |
| `build.py` | `e793c5ba046a6f34f9df78c780e20403f6526a5c76c7f4036576d6521f453656` |
| `receipt.json` | `1816b43eb74aa318553bc672a37ba7a146e2a3b2bcd020987022dbd1707d50aa` |
| `pack.py` | `7502ec1af71af6db29258f2900486cfd45b3b913e670727d26038737800edb13` |
| `fieldboot.py` | `4c6627b035ec782ff1dfe5ca1d63ccce7b806c96583da77c8aed16a6d003e8c0` |
