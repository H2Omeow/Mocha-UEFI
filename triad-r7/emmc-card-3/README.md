# emmc-card-3：把卡上的内部存储驱动换成第三版

**状态：2026-12-27 22:04 写进了 TF 卡；平板上 `EMMC-TEST` 14 项全过【真机】（机主 23:26 的照片）。格式化的窗口不再弹（机主：“这个问题就算修好了”）。** 机主 21:37 说“签名并写卡”，等 Windows 正常关机以后写的。
签名件 `efd05c09eacecd39e4255b4adb89614dac03dae227109dbb091cf110e6f9c93c`，收据 `sign-receipt.json` 和 `../2026-12-27T220450+0800-card-emmc-3.json`。读回一致，注册表和 4032 个别的文件没有变。
为什么要换，见 `../emmc-3` 和 `../emmc-2`。

卡上只换一个文件：`Windows\System32\drivers\SdhciEmmc.sys`。注册表、ACPI 表、测试程序和别的驱动都不动，设备照旧开着。

## 1. 签名和写卡

要机主说“签名并写卡”才做。Windows 必须是从开始菜单正常关机的，卡在电脑上。

上次没有正常关机时脚本会拒绝写：先在平板上开一次 Windows，从开始菜单关机。

```bash
python3 -B triad-r7/emmc-card-3/sign.py --issue
```

```bash
python3 -B triad-r7/emmc-card-3/card.py check --device /dev/sdX
```

```bash
python3 -B triad-r7/emmc-card-3/card.py swap --device /dev/sdX --owner-said-sign-and-write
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
python3 -B triad-r7/emmc-card-3/card.py restore --device /dev/sdX --owner-said-restore
```

Windows 被强制断电以后，加上 `--after-forced-off`。要把内部存储驱动整个拿掉：先换回第一版，再用 `../emmc-card-1/card.py remove`。

## 4. 演练

`rehearse.py`：41 种情形，全部符合。没签名、签名件不对、没关好机、休眠、别人的文件、写到一半拔卡后接着写或换回、卡存错了内容。不碰卡，一秒。
