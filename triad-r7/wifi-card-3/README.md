# wifi-card-3：把修好的两个无线驱动换进卡里

**状态（2026-12-26）：已签名，00:47 写进 TF 卡，读回一致；00:58 上板，网络列表是空的，没有通过（`../2026-12-26a-ap-desk4-wifi-1-drivers-3-field.json`）。原因和下一版见 `../wifi-connect-2`。** 修了什么、上板怎样算通过，见 `../wifi-connect`（第 8 节）。镜像不变，还是 `../wifi-desk4` 的那个。

写卡的授权：用户对“要给这两个无线驱动签名，并写进电脑上的那张 TF 卡吗”答“开始”。写卡时平板没有参与。

## 1. 卡上换了什么

| 驱动 | 换之前 | 现在（签名件） |
|---|---|---|
| F2 `MochaSdio.sys` | `f5e7b9f87364a07cad984c786d5c1cb0938c0b26862c713d4788feaf5ac8f30f` | `4f35bc1e4fa377f9d6c393280ac5b95546453ae3b9b2f7254a3621f712f98e78` |
| F1 `MochaWlan.sys` | `562c623df51941b8728fd1766ac4a149a9ac932eef852f10974acb0286ff0fbd` | `656f41feb92fbe4c959aba6d21d901acbccca486d560ce61bb10aae6e716136b` |
| 主控 `mochawifi.sys` | `c7d05a8dd3072b937577bd16350308d476a0a2c5ad76c1e2dcdf379a14d28fe7` | 没有换 |

写卡回执：`../2026-12-26T004748+0800-card-wifi-3.json`（`301b18e0fa9ca71e5d06792083ebb18035e5b2d1362b53365efc4093521cfeb5`）。

- 每个驱动在 `Windows\System32\drivers` 和驱动仓库里各有一处，两处都换了。旁边 351 个文件（包括注册表、安装文件、目录签名、主控）前后一致。
- 注册表、证书、安装文件、目录签名、启动设置都没有动，所以设备管理器里继续显示旧的版本号。
- 旧文件留在本机 `build/windows-triad-r7/card-wifi-3/before/`，`card.py restore` 可以换回去。两个必须一起换，换回去也是。
- 签名件和检查过的未签名件逐字节比较：只有校验和、证书表位置和末尾的签名不同。发布包在 `build/windows-triad-r7/wifi-card-3-release/wifi-connect-1/`，里面有原厂的无线固件，只留在本机，不公开。

## 2. 和上次写卡不同的地方

- 上次要求签名件先在虚拟机里试装过。这次用户决定直接在平板上测，所以这道门换成：签名件必须就是 `../wifi-connect/checks.json` 检查过的那两个文件，一个字节都不能多。**它们在写卡之前没有在任何 Windows 里运行过**，写卡回执里照实写着。
- 写之前还核对了主控就是 `../wifi-card-2` 的那个。
- 其余照旧：内容有一处不是预期的就什么都不写；原位覆盖、落盘、真正卸载，再只读挂载读回比对；旁边的文件前后要一致。

`rehearse.py` 在临时目录里演练了十二种情况（换、重复换、换回、重复换回、中断后继续、写了一半的文件、陌生文件、主控不对、Windows 没有正常关机、休眠、没有签名、签名件没有检查过），都和预期一致。

## 3. 写卡前从卡上读到的【真机记录】

2026-12-26 00:43 只读看过，副本在 `build/windows-triad-r7/card-wifi-1/read-2026-12-26T004329+0800/`（只留在本机；`SYSTEM` `66e6e096d85c3c3dce6a860989125e314421fa5e68f14f887bded4790b904742`）。

- 三个驱动就是第 1 节“换之前”那一栏，两处都是。注册表干净，没有休眠。
- 上次读卡（2026-12-25 21:45）以后，卡在平板上又跑过一次 Windows：平板的时钟 02:18 到 03:00，**正常关机**，没有蓝屏记录。无线驱动那次没有运行：登记没有变，无线日志也没有新条目。所以那次的启动固件应该不带无线【推断】。

## 4. 上板（要单独授权）

启动脚本是本目录的 `fieldboot.py`，判据见 `../wifi-connect` 第 8 节。它在发送之前会读电脑自己的 USB 日志（`../wifi-card-2/entry_check.py`）：平板不是刚断过电、刚进 fastboot 的，就什么都不发。

写卡时平板正停在 fastboot，从 2026-12-25 23:13 起就在那里。所以测试前要重新来一遍：拔线，关机，全黑 10 秒以上，把卡插进平板，按音量 − 和电源进 fastboot，最后才插数据线。

## 5. 文件

| 文件 | 用途 | SHA-256 |
|---|---|---|
| `fieldboot.py` | 上板启动，要单独授权；设备步骤全部来自 `../wifi-desk4/fieldboot.py` | `a95ede8ef656e6665e60f6d9378bdb2b99bc5b8077864f77a60ed5933505a977` |
| `sign-receipt.json` | 签名回执 | `11444feaf7ca0764271cab82ee4c7ef16f084404bf059a684ceec753afbd83e6` |
| `sign.py` | 签名；沿用 `../wifi-card-1/sign.py` | `2a611e31dfb487e134919d14ed13564a7cc4eb0333ec6ea36df1a789d90e470e` |
| `card.py` | 看卡、换文件、换回去 | `1de4ee7353579ad409752443c180ce6f06f3203258ec47a03210b22fa4796a37` |
| `rehearse.py` | 演练，不碰卡，几秒 | `cf75a3c9f2541055c0628042756c1493498f548fa82de63b383792823f770ae3` |

复验，都不碰平板和卡，几秒到半分钟：

```bash
python3 -B triad-r7/wifi-card-3/sign.py --verify
```

```bash
python3 -B triad-r7/wifi-card-3/rehearse.py
```

```bash
python3 -B triad-r7/wifi-card-3/fieldboot.py --check
```
