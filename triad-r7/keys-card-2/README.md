# keys-card-2：把会灭屏、会亮灯的触摸驱动换进卡里

**状态（2026-12-26 15:07）：已签名，已写进 TF 卡，读回一致；14:52 上过平板，用户说按键全部通过【真机】（`../2026-12-26e-ap-desk4-wifi-1-keys-2-field.json`）。** 驱动做什么、上板看什么，见 `../keys-2`（第 5 节）。镜像不变，还是 `../wifi-desk4` 的那个。

写卡的授权：用户在“全部通过后，要我现在就给新的触摸按键驱动签名，并写进这张 TF 卡吗”之后选了“签名并写卡”。
选的时候最后一遍检查还没有跑完。它先查出一处毛病，改了驱动里的一行，全部检查重新通过以后才签名、写卡。写卡时平板没有参与。

## 1. 卡上换了什么

| 文件 | 换之前（keys-1） | 现在（签名件） |
|---|---|---|
| `MochaTouchVhf.sys`（触摸和按键） | `76e5f5ff9c5ecfe9ea8ee9ffd5a014536a1e98bd1182c20807c89c15bc89bffa` | `fc5422be4ccb061e8a1ab24343a32b499bd1dedfccbee792d4dcd188ad79036f` |

写卡回执：`../2026-12-26T134942+0800-card-keys-2.json`（`2d9676538f536c781a1090cc372eb35cea6c7d4591c11d12600ce083775e1bce`）。

- 同一个文件在卡上有两处：`Windows\System32\drivers`，和驱动仓库里现用的 0.2.1.0 包。两处都换了。更旧的 0.2.0.0 包没有动。
- 无线驱动、注册表、证书、安装文件、目录签名、启动设置都没有动，旁边 353 个文件前后一致。设备管理器里继续显示 0.2.1.0。
- 写之前 Windows 正常关过机，注册表是收好尾的。
- 签名件就是 `../keys-2/checks.json` 检查过的那个文件，只多了签名。它在写卡之前没有在任何 Windows 里运行过。
- 签名用的是只管这一次的本地开发证书，私钥没有保存；证书没有加进卡上的任何证书库。

## 2. 换回去

规矩和退路与 `../keys-card-1` 第 2、3 节相同，`restore` 换回的是 keys-1：音量键和触摸键能用，灭屏和灯没有。

```bash
python3 -B triad-r7/keys-card-2/card.py restore --device /dev/sdX --owner-said-restore
```

强制关机以后要加 `--after-forced-off`。旧文件留在本机 `build/windows-triad-r7/card-keys-2/before/`。

## 3. 文件

| 文件 | 用途 | SHA-256 |
|---|---|---|
| `sign-receipt.json` | 签名回执 | `bc8d125982f1a1c42fb61142f38dd0ba928d592bc75b2b1a0f785f1ac5a98d1e` |
| `sign.py` | 签名；沿用 `../wifi-card-1/sign.py` | `7e1c7120d91ff4149b2b51cc2427dc40b4052be8c1730f8cbed10a1e0ce23909` |
| `card.py` | 看卡、换文件、换回去 | `bde4c719658d62d2b95734aefb7dc47460f9a3a9cac27a01f1c3d608f0020e92` |
| `rehearse.py` | 演练十八种情况，不碰卡，几秒 | `e7412f103db20075a752fe90d4598257feada5e1f94c1a65285c245bffccd37b` |
| `fieldboot.py` | 上板启动，要单独授权；发送前先读电脑的 USB 日志 | `ad79cc9a4e752392fb458ebf47d4e0c0e004003af377e23b6dceb655e57b283d` |

磁盘很忙的时候，签名用的临时环境可能建不起来，`sign.py` 会报错，什么都不签。把临时目录放到内存盘就好：在命令前加 `TMPDIR=/dev/shm`。

复验，都不碰平板和卡：

```bash
python3 -B triad-r7/keys-card-2/sign.py --verify
```

```bash
python3 -B triad-r7/keys-card-2/rehearse.py
```

```bash
python3 -B triad-r7/keys-card-2/fieldboot.py --check
```
