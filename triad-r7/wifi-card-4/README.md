# wifi-card-4：把“芯片不再被停掉”的两个无线驱动换进卡里

**状态（2026-12-26 12:09）：已签名，10:29 写进 TF 卡，读回一致；在平板上通过了【真机】，结果见 `../wifi-connect-2` 第 5 节。** 修了什么、上板怎样算通过，见 `../wifi-connect-2`（第 6 节）。镜像不变，还是 `../wifi-desk4` 的那个。

写卡的授权：用户在“要我给这两个修好的无线驱动签名，并写进现在插在电脑上的这张 TF 卡吗”之后说“签名并写卡”。写卡时平板没有参与。

## 1. 卡上换了什么

| 驱动 | 换之前（`../wifi-card-3`） | 现在（签名件） |
|---|---|---|
| F2 `MochaSdio.sys` | `4f35bc1e4fa377f9d6c393280ac5b95546453ae3b9b2f7254a3621f712f98e78` | `dc2d0fd4418591be7471d02335009e2ba91dc27c24ba44598129513378b99ded` |
| F1 `MochaWlan.sys` | `656f41feb92fbe4c959aba6d21d901acbccca486d560ce61bb10aae6e716136b` | `fbcc2f1e95a5249be8598110911c3c5a83e10817ad98b090ed633c9b8528e5a9` |
| 主控 `mochawifi.sys` | `c7d05a8dd3072b937577bd16350308d476a0a2c5ad76c1e2dcdf379a14d28fe7` | 没有换 |

写卡回执：`../2026-12-26T102924+0800-card-wifi-4.json`（`ea831993366fcef40afde26f633757678d530a5b3de0239aa6dfa06828c007b2`）。

- 每个驱动在 `Windows\System32\drivers` 和驱动仓库里各有一处，两处都换了。旁边 351 个文件（包括注册表、安装文件、目录签名、主控）前后一致。
- 注册表、证书、安装文件、目录签名、启动设置都没有动，所以设备管理器里继续显示旧的版本号。
- 旧文件留在本机 `build/windows-triad-r7/card-wifi-4/before/`，`card.py restore` 可以换回去。两个必须一起换，换回去也是。
- 签名件就是 `../wifi-connect-2/checks.json` 检查过的那两个文件，只多了签名。**它们在写卡之前没有在任何 Windows 里运行过**，写卡回执里照实写着。
- 发布包在 `build/windows-triad-r7/wifi-card-4-release/wifi-connect-2/`，里面有原厂的无线固件，只留在本机，不公开。

写之前只读看过卡：三个驱动都是“换之前”那一栏；Windows 是正常关机的，没有休眠；注册表和 01:17 读的副本一样，所以那以后没有再运行过。

## 2. 规矩（和 `../wifi-card-3` 相同）

内容有一处不是预期的，就什么都不写；原位覆盖、落盘、真正卸载，再只读挂载读回比对；旁边的文件前后要一致。`rehearse.py` 在临时目录里演练了十二种情况，都和预期一致。

## 3. 上板（要单独授权；10:35 做过一次，通过）

启动脚本是本目录的 `fieldboot.py`，判据见 `../wifi-connect-2` 第 6 节。它在发送之前会读电脑自己的 USB 日志（`../wifi-card-2/entry_check.py`）：平板不是刚断过电、刚进 fastboot 的，就什么都不发。

次序：平板完全关机，把卡插进平板；拔掉充电器和数据线；全黑 10 秒以上；按音量 − 和电源进 fastboot；看到 fastboot 以后才插数据线。

## 4. 文件

| 文件 | 用途 | SHA-256 |
|---|---|---|
| `fieldboot.py` | 上板启动，要单独授权；设备步骤全部来自 `../wifi-desk4/fieldboot.py` | `96a9d796f9562d102526b5bf88a77e96c034319c4d0aa49cf379c4afca25aea8` |
| `sign-receipt.json` | 签名回执 | `1f89f7310161f25c89daa1d7fb381daa313ae4603032d451707f13537ef76259` |
| `sign.py` | 签名；沿用 `../wifi-card-1/sign.py` | `8b53c9f20be78937fb16ce067ac8d7bbb5bc4d3cd417056ddf177e87312be81f` |
| `card.py` | 看卡、换文件、换回去 | `9d2a1bd6251fe7cf00349dac8f5ffa89a09616f903b8a386e90013d4d9d344b4` |
| `rehearse.py` | 演练，不碰卡，几秒 | `e2acc5e4b5fe5b4b4d3df06e038779d805210dd8551898705ddf16c31bed208d` |

复验，都不碰平板和卡，几秒到半分钟：

```bash
python3 -B triad-r7/wifi-card-4/sign.py --verify
```

```bash
python3 -B triad-r7/wifi-card-4/rehearse.py
```

```bash
python3 -B triad-r7/wifi-card-4/fieldboot.py --check
```
