# emmc-card-1：把内部存储的驱动写进卡里，设备先关着

**状态：2026-12-27 19:55 签名并写进了 TF 卡，机主说过“签名并写卡”。平板上测过，绿色；多出来的格式化窗口由 `../emmc-card-2` 解决。** 回执 `triad-r7/2026-12-27T195505+0800-card-emmc-1.json`（`3e943d59fba8772b1a210f58e1609de4cea3b820f7dbd40f402d41b394d28eae`）；卡上的驱动 21,952 字节，`fd58a51a0f3d384817c90b9996b34adad93523977440111b5cc6afd9f0c9a546`。
驱动做什么、为什么不会改坏内部存储，见 `../emmc-1`。启动固件不用换。

## 1. 卡上会多什么

四个新文件，原来都没有：

| 文件 | 用途 | 大小 |
|---|---|---|
| `Windows\System32\drivers\SdhciEmmc.sys` | 驱动（签名件） | 约 22 KB |
| `Windows\System32\acpitabl.dat` | 告诉 Windows 有这个设备。15035 在测试签名打开时自己会读这个文件。`../usb-otg-1` 的表已经在里面的话，加在它后面，那张表原样留着（`tables.py`） | 446 字节 |
| `MochaEmmc\emmctest.exe` | 测试程序，只会读 | 10,752 字节 |
| `MochaEmmc\EMMC-TEST.cmd` | 双击的就是它 | 831 字节 |

注册表（`SYSTEM`）里多一个服务、一个驱动项、一个设备（`ACPI\MOCH0004\4`），内容和 `SdhciEmmc.inf` 说的一样。

**设备是关着的。** Windows 照原样启动，连驱动都不装载，要等有人双击 `EMMC-TEST`。

不动的：别的驱动、证书库、驱动仓库、启动设置、ESP、D 盘。平板的内部存储从头到尾都不会被写。

## 2. 签名和写卡

要机主说“签名并写卡”才做。Windows 必须是从开始菜单正常关机的，卡在电脑上。

```bash
python3 -B triad-r7/emmc-card-1/sign.py --issue
```

```bash
python3 -B triad-r7/emmc-card-1/card.py check --device /dev/sdX
```

```bash
python3 -B triad-r7/emmc-card-1/card.py install --device /dev/sdX --owner-said-sign-and-write
```

`check` 只读，把要改的列出来。签名的做法和显卡驱动一样：只管这一次的本地证书，私钥不保存，证书不进任何证书库。

## 3. 在平板上怎么试

从平板自己的菜单启动 Windows 就行，不用电脑，不用插线。

1. 进桌面，打开“此电脑”→ C 盘 → `MochaEmmc`，双击 `EMMC-TEST`。大约两分钟，运行时屏幕不会黑。
2. 窗口变**绿**（`ALL GOOD`）是通过，变**红**是有没通过的项。两种都拍一张照。文字也存在 `C:\MochaEmmc\result.txt`。
3. 右键开始按钮 → 磁盘管理：多了一块标着“只读”的磁盘，里面有二十多个分区。它和 TF 卡差不多大，别认错。要是弹出“初始化磁盘”，点取消。
4. 摸屏幕、开几个窗口，照常。
5. 从开始菜单正常关机。回安卓看一眼是否正常，再把卡插回电脑读记录（只读）：

```bash
python3 -B triad-r7/emmc-1/notes.py --device /dev/sdX
```

**画面定住超过一分钟**：按住电源键 10 秒以上关机，再启动一次 Windows。还是不行，就把卡插回电脑，用第 4 节的第二条。

测过以后设备就是开着的，以后每次启动都会看到这块磁盘。

测试程序查的是：设备能启动；大小合理；Windows 认为它写保护；分区的名字和大小与安卓里的一样；启动分区整个读一遍，算出 SHA-256；64 MB 连着读两遍、500 个小块随机读两遍，两遍必须一样；最后一个扇区对不对。启动分区的 SHA-256 应当是 `447e69673f65be222e2dd4e985695d97fc7fe69dd51ed18776908dfd2e76ae1b`，这是 2026-12-24 从安卓里读出来的【真机】；那以后刷过启动分区，数字就会变。

## 4. 退路

- 撤掉，恢复原样：

```bash
python3 -B triad-r7/emmc-card-1/card.py remove --device /dev/sdX --owner-said-restore
```

- 强制断电以后，注册表没有收尾，上面这条会拒绝。先只拿走驱动和设备表：

```bash
python3 -B triad-r7/emmc-card-1/card.py remove --device /dev/sdX --owner-said-restore --after-forced-off
```

  Windows 正常开关一次以后，再用上面那条撤干净，然后才能重新装。
- 文件系统被标成“脏”、电脑不肯写时，再加 `--repair-file-system`。它会丢掉文件系统没做完的日志，要先问机主。

## 5. 写卡前查过什么【离线】

- `rehearse.py`：在临时文件夹里，用卡上注册表的副本演练 14 种情形，全部符合：正常写入和撤掉、没关好机、休眠、别人的文件、USB 口那张表已经在或后来加进来、已有同名设备、SD 命令名单不一致、两套控制集、写到一半拔卡（三个位置）后接着写或收回、Windows 用过以后再撤、设备被人卸载、强制断电、没有签名。它查出一个毛病并已改好：强制断电撤掉驱动后重装，设备会是开着的；现在必须先撤干净。
- `program.py`：编译好的测试程序在模拟的 Windows 接口上跑了 24 种情形，全部符合：一切正常、驱动启动不了、没有芯片、读错、两遍不一样、分区不对、没有写保护……它对磁盘只发过“读”和三个查询。
- `sign.py --ready`：签名要的东西都齐了，什么都没签。

没有证明的：设备预先登记好、Windows 直接拿来用，这一点是读 15035 内核代码得出的【离线】，平板上还没看到过。

## 6. 文件

| 文件 | 用途 |
|---|---|
| `card.py` | 看卡、检查、写入、撤掉。共用的部分在 `../gpu-card-1/card.py` |
| `tables.py` | 两个驱动的 ACPI 表放在同一个文件里，各管各的；`../usb-card-1` 也用它 |
| `sign.py` | 签名；`--ready` 只看是否齐全 |
| `EMMC-TEST.cmd`，`test/emmctest.c` | 上机测试 |
| `program.py`、`program.json`，`test/test_program.py` | 编译测试程序、它的记录和检查；`--verify` 重新编译并比较，约一分钟 |
| `rehearse.py` | 演练，不碰卡，约半分钟 |
