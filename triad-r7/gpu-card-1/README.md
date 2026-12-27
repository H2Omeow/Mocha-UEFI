# gpu-card-1：把显卡驱动写进卡里，设备先关着

**状态（2026-12-26 15:03）：14:44 写进 TF 卡，14:52 启动，真机测试通过（窗口变绿，两遍都是 0 失败）【真机】，记录在 `../2026-12-26f-ap-desk4-wifi-1-gpu-1-field.json` 和 `../2026-12-26g-ap-desk4-wifi-1-gpu-1-field.json`（卡上的详细记录）。显卡设备从这次起是启用状态，每次启动 Windows 驱动都会跟着启动。** 驱动做什么、怎么防卡死，见 `../gpu-windows-driver`。启动固件不变。

写卡的授权：用户在“要我给显卡驱动签名，并写进 TF 卡吗”之后说“签名并写卡”。写卡时平板没有参与。

## 1. 卡上多了什么

五个新文件，原来都没有：

| 文件 | 用途 | 大小 | SHA-256 |
|---|---|---|---|
| `Windows\System32\drivers\mochagpu.sys` | 驱动（签名件） | 57,280 字节 | `ad880868d533ea7ecd4d8969d29b12773cc2c21724a077130a80fa5575989b41` |
| `Windows\System32\drivers\NETB_img.bin` | 显卡固件，平板自己安卓里的原文件 | 54,913 字节 | `1bb98c2394dd2b2c8204a9355c3d7cf7bb138010a6a4a1b0b46a8b4c72ad685c` |
| `Windows\System32\drivers\mochagpu.dat` | 防卡死的保险，全零 | 4,096 字节 | `ad7facb2586fc6e966c004d7d1d16b024f5805ff7cb47c7a85dabd8b48892ca7` |
| `MochaGpu\gputest.exe` | 测试程序 | 11,776 字节 | `4d4c9dd1cf6adf742a979a394df932749d920e454878e85e75fba6252f9acb72` |
| `MochaGpu\GPU-TEST.cmd` | 测试脚本，双击的就是它 | 893 字节 | `70fd047e359014d0e99033ae044cf7ad7b4f3c086198062937c03c0dc5a6b2b8` |

注册表（`SYSTEM`）里：登记了服务 `mochagpu`、一个显示类的驱动项、已有设备 `ACPI\MOCH0016` 和它们的联系，另加 `GraphicsDrivers\DisableAutoAcpiPostDeivce` = 1。最后这一项是显示设置，不是安全设置：它告诉 Windows，开机画面不是这块显卡显示的。

**设备是关着的**（`ConfigFlags` = 1）。启动 Windows 时连驱动都不会装载，要等有人启用它。

没有动：别的驱动（包括按键、WiFi）、证书库、驱动仓库、安装文件、启动设置、ESP。旁边 4,024 个文件前后一致。

写卡回执：`../2026-12-26T144452+0800-card-gpu-1.json`（`63a2963287b4b9b42bf077785425d9353c0b2097af369d19cbf4a3bfb453a137`）。

分两次写成。14:42 第一次写到第五个文件时停下：测试脚本原来要放在公共桌面上，可 Windows 给那个文件夹加了只读标记，电脑不肯往里写。那时四个新文件已经写好，注册表还没动。没有去改那个标记，脚本改放在 `MochaGpu` 里，14:44 接着写完。

## 2. 签名

只签 `mochagpu.sys`，除了签名一个字节都没变。用的是只管这一次的本地开发证书，私钥没有保存，证书没有加进卡上的任何证书库。`../gpu-windows-driver/checks.json` 查的就是这个文件。

## 3. 在平板上怎么试

要用户说“可以开始本次测试”才做。卡上同时还有没试过的按键驱动（`../keys-2`，第 5 节），先试按键，再试显卡。

1. 平板彻底关机，拔掉充电器和线，插卡，开机。
2. 从平板自己的菜单启动 Windows 就行：分区里的固件也带显卡节点。那里没有 WiFi。要连 WiFi 一起看，用本目录的 `fieldboot.py`（要电脑、线和 fastboot）。
3. 桌面出来以后，先试按键，最后一步“关机”先不做。
4. 打开“此电脑”（This PC）→ C 盘 → `MochaGpu` 文件夹，双击 `GPU-TEST`。约两分钟。它启用显卡，测一遍，等 40 秒，再测一遍。运行期间屏幕不会自己黑。
5. 窗口变**绿**（`ALL GOOD`）是通过，变**红**是有没通过的项。拍一张照片。文字也会存进 `C:\MochaGpu\result.txt`。
6. 再用一分钟：摸屏幕，开关几个窗口，按键照常。
7. 正常关机，卡插回电脑，读结果（只读）：

```bash
python3 -B triad-r7/gpu-card-1/card.py results --device /dev/sdX
```

**画面定住超过一分钟**：按住电源键 10 秒以上关机，再启动一次 Windows。驱动会看到上次没有结束，不碰显卡，桌面应当照常出来。然后正常关机，读结果。

测过以后设备是启用状态，以后每次开机驱动会自己启动。要关掉，见 `../gpu-windows-driver/README.md` 第 9 节，或者下面的 `remove`。

## 4. 退路

- `card.py remove --device /dev/sdX --owner-said-restore`：把登记的几处逐项撤掉，再删掉这五个文件和 `result.txt`。Windows 在这期间改过的别处不受影响。
- 强制断电以后注册表没有收尾，上面这条会拒绝。这时加 `--after-forced-off`：只删 `mochagpu.sys`，Windows 就没有东西可装载，注册表留给它自己修。
- 文件系统被标成“脏”、电脑不肯写的时候，再加 `--repair-file-system`。它会丢掉文件系统没做完的日志，所以要先问用户。
- 休眠中的 Windows 一律不写。

## 5. 写卡前查过什么【离线】

- `rehearse.py`：在临时目录里用卡上注册表的副本演练了 13 种情况，都和预期一致：正常写入和撤掉、没关好机、休眠、有陌生文件、设备已有别的驱动、写到一半拔卡（文件中途、注册表之前、注册表中途）后接着写或收回、Windows 用过以后再撤、强制断电以后、没有签名。它查出过一个毛病并已改好：强制断电以后撤驱动，最后读注册表那一步会出错。
- 在一个小的 NTFS 映像文件上实测了写入和读回：注册表只写 13 块（每块 4 KiB），新文件的访问权限和所在文件夹相同。映像里没有带只读标记的文件夹，所以没有提前发现第 1 节说的那件事。
- 两次虚拟机检查（`vm.py`，结果在 `vm-results.json`）：
  - 照搬卡上 Windows 里这个设备的登记，用 `card.py` 自己的函数登记，再运行 `GPU-TEST`：21 项加 18 项，0 失败，窗口显示 `ALL GOOD`。显卡是软件写的那一块。
  - 签名件本身：Windows 接受签名，装载了它，入口返回 0；设备关着，没有碰硬件。改过的那份 `SYSTEM`，Windows 能装载，四处内容和计划一致。
- 这以后用户说不要再用虚拟机。所以测试程序的最后一处小改动（运行时保持屏幕亮）只逐条比较了机器码，没有再运行过。驱动本身没有变。

## 6. 文件

| 文件 | 用途 | SHA-256 |
|---|---|---|
| `card.py` | 看卡、写入、读结果、撤掉 | `cfa67da306b75fd5aee7c761ea015761110ae6981a71862d6ce81aec77b8e242` |
| `sign.py`、`sign-receipt.json` | 签名和回执 | `5870a184d5ce33f98f8856ac83d88e69031333f0feb2f0835ec9a2530321b641`、`cfc0278d5a9e8b2b79c9cdac71b93dbd2c9005d8ea3376d7f139539e5ee0217e` |
| `GPU-TEST.cmd` | 测试脚本 | `70fd047e359014d0e99033ae044cf7ad7b4f3c086198062937c03c0dc5a6b2b8` |
| `rehearse.py` | 演练，不碰卡，半分钟 | `8d14ab773b51c62fefa0025267e87990f530b4e7bb192dcee0d08a860d917088` |
| `vm.py`、`vm-results.json` | 两次虚拟机检查 | `5821dcf7b213e5881c41fa368ef16318bd3c5af40d1990a3c95a3d0ce2fbbc21`、`8b61cadc59f84d803699a716b46c56e3f7cd892fabd50a952a7c5292e0f68200` |
| `fieldboot.py` | 用 fastboot 上板，要单独授权；设备步骤来自 `../wifi-desk4/fieldboot.py` | `46d55867bd209ba9ed2b89b0a13dffcbdd168a4e4e202aaa8bb71eb54184cac4` |

`../keys-card-2/fieldboot.py` 现在会拒绝，因为卡在它之后又写过；本目录的 `fieldboot.py` 两样都管。

复验，都不碰平板和卡：

```bash
python3 -B triad-r7/gpu-card-1/sign.py --verify
```

```bash
python3 -B triad-r7/gpu-card-1/rehearse.py
```

```bash
python3 -B triad-r7/gpu-card-1/fieldboot.py --check
```
