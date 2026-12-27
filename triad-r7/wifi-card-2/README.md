# wifi-card-2：把三个修好的无线驱动一起换进卡里

**状态（2026-12-25 21:27）：通过。平板上的 Windows 搜到了附近 6 个真实的网络【真机】（第 7 节）。同一次启动里连接网络失败，无线关掉后也打不开（第 8 节），修法在 `../wifi-connect`。** 20:39 已签名、写进 TF 卡，读回一致；21:08 那次停在 Windows 之前，没有测到驱动（第 6 节）。 镜像不变，还是 `../wifi-desk4` 的那个。

写卡的授权是“签名并写卡”，只包括这三个驱动。写卡时平板没有参与；平板的分区一直没有动过。修了什么，见 `../wifi-start-fix`。

## 1. 卡上换了什么

| 驱动 | 换之前 | 现在（签名件） |
|---|---|---|
| 主控 `mochawifi.sys` 0.1.0.0 | `fe74523c…` | `c7d05a8dd3072b937577bd16350308d476a0a2c5ad76c1e2dcdf379a14d28fe7` |
| F2 `MochaSdio.sys` 0.2.0.2 | `69201517…` | `f5e7b9f87364a07cad984c786d5c1cb0938c0b26862c713d4788feaf5ac8f30f` |
| F1 `MochaWlan.sys` 0.2.0.1 → 0.2.0.5 | `a856d591…` | `562c623df51941b8728fd1766ac4a149a9ac932eef852f10974acb0286ff0fbd` |

- 每个驱动在 `Windows\System32\drivers` 和驱动仓库（`DriverStore\FileRepository`）里各有一处，两处都换。F2 和 F1 的两处本来就是同一个文件的两个名字。
- 原位覆盖，落盘，真正卸载，再只读挂载读回比对。旁边 349 个文件（注册表、安装文件、目录签名、其他驱动）前后一致。
- 注册表、证书、安装文件、目录签名、启动设置都没有动。所以设备管理器里 F2 和 F1 会继续显示旧的版本号（0.1.0.0 和 0.2.0.1）。
- 旧文件留在本机 `build/windows-triad-r7/card-wifi-2/before/`，`card.py restore` 可以换回去。三个必须一起换，换回去也是。
- 换卡脚本先在电脑上的一份副本里演练过：换、重复换、中断后继续、换回、遇到陌生文件，五种情况都和预期一致。

写卡回执：`../2026-12-25T203901+0800-card-wifi-2.json`（`877894c45cf7bb77e47789e1a6c1c060852590adfcb763231d2410e80fcf2a7f`）。

## 2. 签名【离线】

`sign.py` 沿用 `../wifi-card-1/sign.py`：一次性的本地测试证书，私钥只在内存里，证书没有加进卡的任何证书库。签名件和未签名件逐字节比较：只有校验和、证书表位置和末尾的签名不同。

发布包：`build/windows-triad-r7/wifi-card-2-release/wifi-start-fix-2/`，回执 `sign-receipt.json`。里面有原厂的无线固件，只留在本机，不公开。

同一天 18:59 先签过一版 `wifi-start-fix-1`。写卡前照卡上的情形再测时，发现 F1 还有一处毛病（`../wifi-start-fix` 第 2 节第 6 处），所以那一版没有写进卡。修好后三个都重新签了，就是现在卡上的 `wifi-start-fix-2`。

## 3. 写卡前从卡上读到的【真机记录】

只读取出的副本在 `build/windows-triad-r7/card-wifi-1/read-2026-12-25T185659+0800/`（只留在本机；`SYSTEM` `2fe06f59…`，`System.evtx` `cdf572da…`，即插即用配置日志 `f70ff1b3…`）。是 2026-12-25 15:40 那次启动写下的：

- 4 颗核心，每颗 1020 MHz；**正常关机，没有蓝屏或意外断电的记录**；没有蓝屏转储。
- F2：`0x0A`，`0xC00000BB`，和照片一致。F1：`0x27`，`0xC0000018`，还是旧文件的老问题。主控正常。
- **Windows 的无线服务已经自己改成“自动启动”。** 15:15 读的时候还是手动。所以它会在开机时自己启动，自己搜索。
- 照片里的“Unknown device”是固件发布的 GPU 节点 `ACPI\MOCH0016`，没有驱动，属正常，和无线无关。
- 卡上的 `sdport.sys`（`ac5249a8…`）、`sdbus.sys`（`f8aaadf7…`）、`nwifi.sys`（`68b1af9e…`）、`wlansvc.dll`（`441b8923…`）和安装介质里的相同，也就是虚拟机测试用的那几个。

## 4. 签好的文件先在虚拟机里试装【QEMU】

`release_test.py`，两台虚拟机，原版 15035，测试签名模式，登记、安装文件和目录签名都照抄卡上的：

| 虚拟机 | 用的文件 | 结果 |
|---|---|---|
| 主控单独 | 签名的 `mochawifi.sys`，设备没有硬件 | Windows 自己配置、装入并启动它 |
| 三个一起 | 签名的 `MochaSdio.sys` 和 `MochaWlan.sys`，主控是带模拟芯片的测试版 | 三个都启动；Windows 的无线服务搜到两个编造的网络，名字、频道、信号、加密方式都对。把网卡停用再启用、在 Windows 里关掉再打开无线，之后都还能搜到 |

写卡脚本会核对这个结果：没有通过，或者文件不是这几个，就拒绝写卡。写卡时用的那份是 `release-test-at-card-write.json`，写卡回执里记着它的哈希。

写卡之后复验，有一次没有通过：脚本第一眼看早了。那时无线服务已经启动，网卡还没就绪（`0x139F`）；同一次查看里，8 秒后两个网络就都在了，后面各项也正常。于是把脚本改成等服务接受了搜索再看，重新登记为 `release-test.json`，再复验通过。驱动文件没有变。开机后头几秒网卡“未就绪”是正常的，上板时多等一会儿再看就是为了避开它。

**过滤驱动和卡上一样。** 从第 3 节的注册表副本里看到，Windows 在卡上给 F1 绑了两个过滤驱动：防火墙的底层过滤 `ms_wfplwf_lower`（`wfplwfs.sys`，`1e053861…`，卡上的和安装介质里的相同），上面是无线过滤 `nwifi`。测试系统里原来没有防火墙那个，所以“三个一起”这台把卡上的登记照抄进去，开机前就在；Windows 给 F1 绑上的就是这两个，顺序也一样。

防火墙这个是“必须运行”的那一类：它没有运行，无线服务就一张无线网卡都看不到。以后平板上如果 F1 走到第 16 步，而 `netsh wlan show interfaces` 说没有无线网卡，先看 `WfpLwfs` 这个服务。

在运行中的测试系统里一个接一个地装这几个过滤驱动不行：防火墙的驱动会一直停在“正在启动”，完全不装我们的驱动也一样。那是测试系统的事，卡上的 Windows 早就装好了它。

## 5. 上板时的判据（要单独授权）

步骤和 `../wifi-desk4` 第 6 节一样：先真正断电（拔掉充电器和数据线，关机，全黑 10 秒以上），按音量 − 和电源进 fastboot，再插数据线。卡要在平板里。启动脚本是本目录的 `fieldboot.py`。

**顺序要紧：先断电，后进 fastboot，然后就启动。** 脚本在发送之前会读电脑自己的 USB 日志（`entry_check.py`），有下面任何一条就拒绝，什么都不发：平板停在 fastboot 超过 15 分钟；进 fastboot 之前离开 USB 不到 20 秒；卡是在平板进了 fastboot 之后才从电脑拔下的。日志只能证明“没有断过电”，不能证明“断过电”，所以三条都过了，仍要逐项问。

进桌面后等约 3 分钟：

1. **点任务栏右边的网络图标。列表里出现附近的网络，就是通过。** 拍一张照。
2. 列表是空的，或者显示无线已关闭：打开命令行，运行 `netsh wlan show interfaces` 和 `netsh wlan show networks`，拍下回答。前一条里的 Radio status 应当是 Hardware On、Software On。
3. 不管有没有网络，都打开设备管理器拍一张。

| 位置 | 名字 | 应当看到 |
|---|---|---|
| System devices | Mocha BCM4354 SDIO data function | 没有感叹号 |
| Network adapters | Mocha BCM4354 SDIO wireless station | 没有感叹号。单看它不算通过：芯片没启动时 Windows 也这样显示 |
| Other devices | 一个 SDIO 设备、一个 Unknown device | 有感叹号，**属正常** |

- 三个 SDIO 设备都不见了：是 F2 启动失败，不是芯片没认出来（`../wifi-start-fix` 第 6 节）。
- **这次先不要连接网络。** 连接在虚拟机里还没有试过，是下一步。
- 蓝屏、反复重启、Windows 标志停 5 分钟以上、黑屏、机身明显发烫：拍一张，长按电源键关机。用 `card.py restore` 换回旧文件就恢复原样。

看完从开始菜单正常关机，再正常开机一次看安卓，然后关机取卡插到电脑。卡里会写明 F1 走到了第几步（16 是全部完成），用 `../wifi-card-1/logs.py --device` 读。

## 6. 2026-12-25 21:08 的启动：停在 Windows 之前【真机】

启动回执 `../2026-12-25T210848+0800-ap-desk4-wifi-1-drivers-2-boot.json`，现场记录 `../2026-12-25d-ap-desk4-wifi-1-drivers-2-field.json`，照片抄录 `../2026-12-25d-ap-desk4-wifi-1-drivers-2-transcription.txt`。

屏幕上的 15 行和当天 01:00 那次逐行相同，停在 `MTCH platform unavailable (stage=5 errno=-34)`：触摸屏的供电（LDO3）还开着，电压又不是 3.3 V（`../wifi-desk4` 第 7 节）。没有启动 Windows，没有给无线模块上电。三个驱动没有运行，所以这次对它们什么也没有说明。

**为什么又碰上：启动之前没有断过电。** 电脑的 USB 日志：

| 时间 | 事情 |
|---|---|
| 18:34:00 | 平板以 fastboot 接上电脑 |
| 18:37:16 | 读卡器接上 |
| 20:39 | 写卡 |
| 21:08:19 | 读卡器拔下 |
| 21:08:49 | 平板离开 fastboot（镜像启动） |

平板在 fastboot 里停了两小时 34 分钟，数据线一直插着；卡是在它开着的时候插进去的。启动前的确认里五条都答“做到了”，而日志当时就能看出不对，只是没有人去看。现在脚本会先看。【未知】18:34 是怎么进的 fastboot。

18 分钟后真正断过电再启动，同一个镜像就过去了（第 7 节），支持上面的解释。分区里的菜单固件会自己关掉这路供电（`../boot-merge-2/menu.c` 的 `mm_touch_supply()`），WLAN 以后并进去就不用再这样断电。

## 7. 2026-12-25 21:27 的启动：搜到了网络【真机】

启动回执 `../2026-12-25T212702+0800-ap-desk4-wifi-1-drivers-2-boot.json`，现场记录 `../2026-12-25e-ap-desk4-wifi-1-drivers-2-field.json`（`e8a1b3c6f3dd0640746a05e47ad13f0f9d4818c1e916def5f6734f7a7f54f37d`）。照片里有网络的名字，不写进记录。

| 看什么 | 看到的 |
|---|---|
| 网络列表 | **6 个附近的网络，都标着 Secured**；Wi-Fi 开关开着，飞行模式关着 |
| F2 `Mocha BCM4354 SDIO data function` | 没有感叹号 |
| F1 `Mocha BCM4354 SDIO wireless station` | 没有感叹号 |
| 一个 SDIO 设备、一个 Unknown device | 有感叹号，和预计的一样：功能 3 和 GPU 节点都没有驱动 |

搜索要靠芯片里的固件来做。所以固件和设置都送到了真芯片，固件启动了，搜到的结果也收了回来：三个驱动、Windows 自己的无线服务和真芯片第一次一起工作。

**这份记录写下时还没有看到的：** 连接、关开无线、关机、两个驱动登记的步骤（这四样见第 8 节）；真芯片上实际的线数和时钟；之后安卓是否正常。

## 8. 同一次启动：连不上，无线关掉后打不开【真机】

现场记录 `../2026-12-25f-ap-desk4-wifi-1-drivers-2-field.json`（`eb0217c8d621e7aa683332574f261d5f912850cb1cc1b0af74943ad6007025dc`）。照片里有网络的名字，不写进记录。

| 看什么 | 结果 |
|---|---|
| 连接一个有密码的网络 | **失败**，“Can't connect to this network”。4 次的原因码都是“找不到这个网络”，密码没有被检查过 |
| 关掉无线再打开 | **打不开**。F1 登记停在第 2 步，结果 −5 |
| 关机 | 正常，没有蓝屏记录 |

都是我们自己驱动的毛病，原因、修法和检查见 `../wifi-connect/README.md`。修好的两个驱动 2026-12-26 00:47 已换进卡里（`../wifi-card-3`），所以第 1 节里的 F2 和 F1 不再是卡上现在的文件。

## 9. 文件

| 文件 | 用途 | SHA-256 |
|---|---|---|
| `sign.py` | 签名 | `dfc8666d8fc907334949a1612070267060c4ecf6aeccebe7f913a8bee2981b83` |
| `sign-receipt.json` | 签名回执 | `e6e77e82e5ca7d23fa62b622f0190acbfffcb19ee497ecd735e485f31c0a855a` |
| `release_test.py` | 第 4 节的测试 | `7f995d6a2ee33ded42344b4e44515c5937ddd86fddea061e744538b84c5de63a` |
| `release-test.json` | 它的结果 | `def96b046779fe7a723b6e9e1a9e6994093ee1bca4eb1c6c94b6dd6d55558754` |
| `release-test-at-card-write.json` | 写卡时用的结果，留作凭据 | `223f1927e96efa44100ca78a274d41830050c9fd01b79e392ad839c0c91ada9e` |
| `card.py` | 看卡、换文件、换回去 | `006df46880a0f25f5fc6c38cb7e914c00e380253e6b3e9c7d80734b4d1a2df7f` |
| `fieldboot.py` | 上板启动，要单独授权；设备步骤全部来自 `../wifi-desk4/fieldboot.py` | `230f84be451d6d5102d41dee1017b5f2ff3c40c46339e92b5be6b44d1a415b62` |
| `entry_check.py` | 发送之前先看电脑的 USB 日志：平板是不是刚进 fastboot | `d429a2ce82648de4cb7fafece8ca8843801ba571ed34c4fe0569352f6b161341` |

复验，都不碰平板和卡：

```bash
python3 -B triad-r7/wifi-card-2/sign.py --verify
```

```bash
python3 -B triad-r7/wifi-card-2/release_test.py --verify
```

```bash
python3 -B triad-r7/wifi-card-2/fieldboot.py --check
```

```bash
python3 -B triad-r7/wifi-card-2/entry_check.py --test
```

第一条约半分钟，第二条约七分钟，后两条几秒。
