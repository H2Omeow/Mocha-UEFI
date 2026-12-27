# battery-card-1：把会显示电量的触摸驱动换进卡里

**状态（2026-12-26 23:46）：已签名，已写进 TF 卡，读回一致；23:51 上过平板，用户说“电量能正常显示”【真机】（`../2026-12-26h-ap-desk4-wifi-1-battery-1-field.json`）。**

写卡的授权：用户在“要我现在给带电量显示的触摸驱动签名，并写进电脑上这张 TF 卡吗？”之后说“签名并写卡”（23:45）。写卡时平板没有参与。

驱动做什么、上平板看什么，见 `../battery-1`（第 7 节）。启动镜像不变，还是 `../wifi-desk4` 的那个；从平板自己的菜单启动也行，只是没有无线。

## 1. 卡上换了什么

| 文件 | 换之前（keys-2，签名件） | 现在（签名件） |
|---|---|---|
| `MochaTouchVhf.sys`（触摸、按键、电量） | `fc5422be4ccb061e8a1ab24343a32b499bd1dedfccbee792d4dcd188ad79036f` | `8c3d5bc85ae51a7b1fc3086d36acd341c88825912c00fd3e069a29288485d913`（42 952 字节） |

写卡回执：`../2026-12-26T234634+0800-card-battery-1.json`（`8b2156015bad5b8bdc77a623d70b17ac4b1c1a510266560e2ec76fc30497fd15`）。

- 签名件就是 `../battery-1` 的 `81abe383729fac3a9d90a25c428a453cb20b7fc09e8a3576011bd000889f44cc`，只多了签名。它在写卡之前没有在任何 Windows 里运行过。
- 同一个文件在卡上有两处：`Windows\System32\drivers`，和驱动仓库里现用的 0.2.1.0 包。两处都换了。设备管理器里继续显示 0.2.1.0。
- 无线驱动、显卡驱动、注册表、证书、安装文件、启动设置都没有动。写完重新挂载，逐字节读回，旁边 356 个文件前后一致。
- 写之前 Windows 正常关过机，注册表是收好尾的；卡上的 `battc.sys` 就是检查时用的那个。
- 签名用只管这一次的本地开发证书，私钥没有保存，证书没有加进卡上的任何证书库。

## 2. 写卡脚本的规矩：下面任何一条不对，就什么都不写

- 卡上两处文件不是 `keys-2` 的签名件（或者已经是新的）。
- Windows 没有正常关机，注册表没收好尾，或者处于休眠。
- 签名件不是 `../battery-1/checks.json` 检查过的那个文件。
- 卡上的 `System32\drivers\battc.sys` 不是检查时用的那个（`3802de46…`）。新驱动装载时就要用到它，没有它连触摸都装不上。

## 3. 看卡

只读，看现在卡上是哪个文件。显卡那边的测试结果也在这张卡上，要写卡先跟那边对先后。

```bash
python3 -B triad-r7/battery-card-1/card.py look --device /dev/sdX
```

## 4. 换回去

`restore` 换回 `keys-2`：按键、灭屏、按键灯都在，没有电量。强制关机以后要加 `--after-forced-off`。旧文件留在本机 `build/windows-triad-r7/card-battery-1/before/`。

```bash
python3 -B triad-r7/battery-card-1/card.py restore --device /dev/sdX --owner-said-restore
```

## 5. 文件

| 文件 | 用途 |
|---|---|
| `sign-receipt.json` | 签名回执，`f30829a4b47ee2f8c951bd3b40ced9927d97fb5b6a935f3d2a159005d43db810` |
| `sign.py` | 签名（已经签过一次），`--verify` 复验；沿用 `../wifi-card-1/sign.py` |
| `card.py` | 看卡、换文件、换回去；沿用 `../wifi-card-1/card.py` |
| `rehearse.py` | 演练二十一种情况，不碰卡，几秒 |
| `fieldboot.py` | 上板启动，要单独授权；写卡回执已经填好，`--check` 只在电脑上核对 |

磁盘很忙时签名会报错、什么都不签，在命令前加 `TMPDIR=/dev/shm` 就好。
