# keys-card-1：把带按键的触摸驱动换进卡里

**状态（2026-12-26 12:16）：已签名，已写进 TF 卡，读回一致。上过板，结果见 `../2026-12-26c-…-field.json`、`../2026-12-26d-…-field.json`；13:49 起卡上换成了 `../keys-card-2`。** 驱动做什么、上板看什么，见 `../keys-1`（第 7 节）。镜像不变，还是 `../wifi-desk4` 的那个。

写卡的授权：用户在“要我现在给带按键的触摸驱动签名，并写进这张 TF 卡吗”之后说“签名并写卡”。写卡时平板没有参与。

## 1. 卡上换了什么

| 文件 | 换之前 | 现在（签名件） |
|---|---|---|
| `MochaTouchVhf.sys`（触摸） | `74dfbebddd3f755566cdb5a33f62a3092c443dc0ff31f1e55a2d8b70ef3db768` | `76e5f5ff9c5ecfe9ea8ee9ffd5a014536a1e98bd1182c20807c89c15bc89bffa` |

写卡回执：`../2026-12-26T121644+0800-card-keys-1.json`（`7bbcf464c50f64995ba9f92b5648dab1c397ee8d33e32978c941598cb381155d`）。

- 同一个文件在卡上有两处：`Windows\System32\drivers`，和驱动仓库里现用的 0.2.1.0 包。两处都换了。仓库里更旧的 0.2.0.0 包没有动。
- 无线驱动、注册表、证书、安装文件、目录签名、启动设置都没有动，旁边 353 个文件前后一致。设备管理器里继续显示 0.2.1.0。
- 签名件就是 `../keys-1/checks.json` 检查过的那个文件，只多了签名。它在写卡之前没有在任何 Windows 里运行过。
- 签名用的是只管这一次的本地开发证书，私钥没有保存；证书没有加进卡上的任何证书库。

## 2. 规矩

- 卡上的内容有一处不是预期的，就什么都不写。
- 原位覆盖、落盘、真正卸载，再只读挂载读回比对；旁边的文件前后要一致。
- 旧文件先留一份在本机 `build/windows-triad-r7/card-keys-1/before/`。

## 3. 退路：触摸失灵的时候

没有触摸，Windows 就没法正常关机，只能按住电源键强制关掉。那以后注册表和文件系统可能没有收尾。普通的 `restore` 会拒绝，所以多了两个开关：

- `--after-forced-off`：强制关机以后也允许换回旧驱动。只写这一个文件，注册表留给 Windows 自己修。
- `--repair-file-system`：文件系统被标成“脏”、这台电脑不肯写的时候，先用系统自带的 `ntfsfix` 修一下。它会丢掉文件系统没做完的日志，所以也要先问用户。

休眠中的 Windows 一律不写。

## 4. 演练

`rehearse.py` 在临时目录里演练了十八种情况，都和预期一致。另外在一个小的 NTFS 映像文件上实测过：标成“脏”以后，这台电脑拒绝写；修一下就能写。桌面的文件管理器会自动打开新插的卡，占用一小会儿，脚本会等它放手再卸载。

## 5. 文件

| 文件 | 用途 | SHA-256 |
|---|---|---|
| `sign-receipt.json` | 签名回执 | `373d2c4bee77918b4efbcc27de6ab2697caab116381c0a9748ef1e62bd619d1d` |
| `sign.py` | 签名；沿用 `../wifi-card-1/sign.py` | `1a5d5fd73a700f5d8530a6df21aa5bdf49b5105b5d59b3f4d3681650701466b4` |
| `card.py` | 看卡、换文件、换回去 | `f40be9d47f6a2810a9e66464a5edef978d5fbee5171c63577085e747aaee1d50` |
| `rehearse.py` | 演练，不碰卡，几秒 | `0a3d882058166f2ea00508b3401abe849f5aa6f12fcbe708fe592ee2129c7e04` |
| `fieldboot.py` | 上板启动，要单独授权；设备步骤全部来自 `../wifi-desk4/fieldboot.py`，发送前先读电脑的 USB 日志 | `f3988da366159cab870d03d98e4ca45d74fc8649ff788406b65b1d7d63ceb082` |

复验，都不碰平板和卡：

```bash
python3 -B triad-r7/keys-card-1/sign.py --verify
```

```bash
python3 -B triad-r7/keys-card-1/rehearse.py
```

```bash
python3 -B triad-r7/keys-card-1/fieldboot.py --check
```
