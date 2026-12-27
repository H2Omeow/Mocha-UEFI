# emmc-card-2：把卡上的内部存储驱动换成第二版（作废，用 `../emmc-card-3`）

**状态（2026-12-27）：机主说了“签名并写卡”。已签名（`8fb717ac441d863de195cdf6e70134250f109896472b7969b2df4dbc1dec8164`，收据 `sign-receipt.json`）。没有写过卡：先是卡没有正常关机，后来发现第二版在 Windows 很忙时可能蓝屏，由第三版代替。脚本现在不再写第二版。** 为什么要换，见 `../emmc-2`。

卡上只换一个文件：`Windows\System32\drivers\SdhciEmmc.sys`。注册表、ACPI 表、测试程序和别的驱动都不动，设备照旧开着。

## 1. 签名和写卡

要机主说“签名并写卡”才做。Windows 必须是从开始菜单正常关机的，卡在电脑上。

**2026-12-27 21:00 只读看过卡：上次 Windows 没有正常关机，脚本会拒绝写。** 先把卡插回平板，开一次 Windows，弹窗都点取消，从开始菜单关机，等屏幕全黑再拔卡。

```bash
python3 -B triad-r7/emmc-card-2/sign.py --issue
```

```bash
python3 -B triad-r7/emmc-card-2/card.py check --device /dev/sdX
```

```bash
python3 -B triad-r7/emmc-card-2/card.py swap --device /dev/sdX --owner-said-sign-and-write
```

## 2. 在平板上看什么

从平板自己的菜单启动 Windows，不用电脑。

1. 不再弹出“需要格式化”；“此电脑”里没有多出来的盘。
2. 磁盘管理里仍有那块只读磁盘，分区显示为“恢复分区”。
3. 再双击一次 `C:\MochaEmmc\EMMC-TEST`，仍是绿色。
4. 从开始菜单正常关机。

## 3. 退路

换回第一版：

```bash
python3 -B triad-r7/emmc-card-2/card.py restore --device /dev/sdX --owner-said-restore
```

Windows 被强制断电以后，加上 `--after-forced-off`。要把内部存储驱动整个拿掉：先换回第一版，再用 `../emmc-card-1/card.py remove`。

## 4. 演练

`rehearse.py`：41 种情形，全部符合。没签名、签名件不对、没关好机、休眠、别人的文件、写到一半拔卡后接着写或换回、卡存错了内容。不碰卡，一秒。
