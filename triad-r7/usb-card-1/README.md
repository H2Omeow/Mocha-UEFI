# usb-card-1：把会充得快、会供 5V 的触摸驱动写进卡里

**状态（2026-12-27）：脚本写好，在电脑上演练过【离线】。没有签名，没有写卡，没有上过平板。**
驱动做什么，见 `../usb-otg-1`。启动固件不用换。

## 1. 卡上会换什么

| 文件 | 换成 |
|---|---|
| `MochaTouchVhf.sys`，卡上两处 | `../usb-otg-1` 的签名件。现在卡上的是 `../battery-card-1` 的 `8c3d5bc8…` |
| `Windows\System32\acpitabl.dat` | 加进 `USB1.aml`（1357 字节），Windows 从此看得到 USB 口。里面有内部存储那张表的话，原样留着 |

别的都不动：无线、显卡、屏幕驱动，注册表，证书，启动设置，ESP，D 盘。

## 2. 签名和写卡

要机主说“签名并写卡”才做。Windows 必须是从开始菜单正常关机的，卡在电脑上。

```bash
python3 -B triad-r7/usb-card-1/sign.py --issue
```

```bash
python3 -B triad-r7/usb-card-1/card.py check --device /dev/sdX
```

```bash
python3 -B triad-r7/usb-card-1/card.py swap --device /dev/sdX --owner-said-sign-and-write
```

和 `../emmc-card-1` 一起写也行，谁先谁后都可以。但**最好分两次上机**：两个都是第一次在平板上跑，出了问题才分得清是哪个。

## 3. 在平板上怎么试

从平板自己的菜单启动 Windows，不用电脑。电量 30% 以上。

1. 进桌面，摸屏幕、按按键、看电量，照常。
2. 设备管理器 → 通用串行总线控制器：应该多出一个 USB 主机控制器和一个根集线器，没有黄色叹号。拍一张照。
3. 插**墙上充电器**，等三分钟，再拔掉。
4. 等 15 秒，插 **OTG 转接头**和键盘，等半分钟，再拔掉。显卡驱动还没有共用锁时，键盘不会亮，这是正常的；这一步可以跳过。有自己带电源的集线器，就用它接键盘，按几个字试试。
5. 从开始菜单正常关机。回安卓看一眼是否正常，再把卡插回电脑读记录（只读）：

```bash
python3 -B triad-r7/usb-otg-1/notes.py --device /dev/sdX
```

**一定不要**：把平板的口接到转接头，再用双头线接到另一台会供电的设备上。驱动会拒绝供电，但没必要试。

## 4. 出问题时

- **Windows 起不来、画面定住、触摸不动**：按住电源键 10 秒以上关机。安卓不受影响。卡插回电脑，换回去：

```bash
python3 -B triad-r7/usb-card-1/card.py restore --device /dev/sdX --owner-said-restore --after-forced-off
```

- 正常关过机的，去掉最后的 `--after-forced-off`。电脑说这个分区“脏”、不肯写时，再加 `--repair-file-system`。
- 换回去以后是 `../battery-card-1` 的驱动：触摸、按键、电量都在。

## 5. 脚本的规矩：下面任何一条不对，就什么都不写

- 驱动不是 `../battery-card-1` 的签名件，也不是新的。
- `acpitabl.dat` 里有不认识的表，或者是坏的。
- Windows 没有正常关机，或者在休眠。
- 签名件或 ACPI 表不是 `../usb-otg-1/checks.json` 检查过的。
- 卡上的 `battc.sys` 不是检查时用的那个。

写到一半断了，同一条命令接着写，`restore` 则退回去。写完重新挂载，逐字节读回，旁边的文件前后对照。

## 6. 文件

| 文件 | 用途 |
|---|---|
| `sign.py` | `--ready` 只看东西齐不齐，`--issue` 签名，`--verify` 复验 |
| `card.py` | `look`、`check` 只读；`swap`、`restore` 写 |
| `rehearse.py` | 演练三十多种情况，不碰卡，几秒 |
