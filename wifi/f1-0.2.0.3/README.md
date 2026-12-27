# F1 0.2.0.3 候选：收包出错不停掉无线；停了也会自己重启

2026-12-12。**【离线】** 只改了 F1（`MochaWlan.sys`）：FullMAC 后端 `wifi/fullmac.c` 的收包路径，和 NDIS 前端 `wifi-ndis/station.c` 的故障处理。F2 `MochaSdio.sys` 与 0.2.0.2 逐字节相同。本次没有签名，没有打包，没有上板，也没有进 Windows。

## 问题

0.2.0.2 的收包路径里，只要有一帧对不上，`poll()` 就把错误一路返回。`mw_service()` 随即调用 `fault()`，后端进入 `MW_PHASE_FAILED`。Windows 端 `StaWorkEvents()` 收到故障后断开连接，把 `hw` 清零，之后不会自动重新启动，要等 NDIS 重置或重新上电。

会触发的情况包括：

- 帧头的长度与反码不符、长度小于 12 或大于接收缓冲区。这时帧的剩余部分还留在芯片的 F2 FIFO 里，后面的读取全部错位。
- 帧头正确，但内容用不了：SDPCM 信道号大于 3、以太帧长于 1518 字节、BDC 版本不是 2、事件帧的子类型不是 1、事件数据长度不符。
- 扫描结果里**任何一个** BSS 的 IE 列表不合规、SSID 长于 32 字节或 BSSID 不是单播。公共环境里常见 IE 长度写错的热点，扫描一次就可能把无线停掉。

## 改法一：收包路径（`wifi/fullmac.c`）

对照上游 brcmfmac（`build/windows-avwifi-15035/wifi/references/sdio.c`）：

| 情况 | 上游 | 0.2.0.3 |
|---|---|---|
| 帧头不可信，帧可能没读完 | `brcmf_sdio_hdparse()` 调用 `brcmf_sdio_rxfail(bus, false, false)`（`sdio.c:1390,1422,1441`），终止读帧后继续 | `unreadable()`：F1 写 `FRAMECTRL`（`0x1000d`）第 0 位终止读帧，轮询 `RFRAMEBCHI/LO`（`0x1001c/0x1001b`）到 0，最多 256 次、每次间隔 10 µs，然后继续读下一帧。连续 8 次帧头不可信时，按总线已失步处理，适配器停止 |
| 整帧已读完，但内容用不了 | 丢弃该帧 | `accept()`：丢弃，计入 `rx_dropped`，继续 |
| 扫描结果里某一条 BSS 内容不合规 | `brcmf_cfg80211_escan_handler()` 忽略该结果 | 这一条长度自洽时只跳过它（计入 `bss_skipped`），同一事件里其余 BSS 照常上报；长度本身不自洽时丢弃整条事件 |
| 聚合帧（glom）头不对 | `rxfail` | 先清掉聚合状态再终止读帧（0.2.0.2 出错时聚合状态不清，下一次还会按聚合帧去读） |

常量出处：`FRAMECTRL`、`RFRAMEBCLO/HI` 见原厂头文件 `build/windows-avwifi-15035/wifi-board/xiaomi-sbsdio.h:51,56,57`；`SFC_RF_TERM` 为第 0 位，见 `references/sdio.c:244`。

不变的部分：

- SDIO 读写本身出错（I/O 错误）、邮箱报固件停机、固件 PSM 看门狗事件（41）、控制命令超时，仍然让适配器停止。
- 不向固件发 NAK 请求重传（上游只在 I/O 出错时这样做）。
- 发包、启动、下载固件、扫描、关联、密钥的代码都没动。

## 改法二：故障后自动重启（`wifi-ndis/station.c`、`sta.h`）

后端停止后，`StaWorkEvents()` 原来只断开连接、把 `hw` 清零。现在接着：

1. 调用 `StaPower(s, FALSE)`：停掉 F1、F2 两个功能，释放 F2 文件引用；
2. 把 `radioPresent` 清掉，向 NativeWifi 报硬件无线关（`DOT11_PHY_STATE_CHANGED`，硬件 0、软件 1）；
3. 借用已有的"F2 迟到"重试：2 秒后重开 F2、重新下载固件。再停就 4 秒、8 秒后各试一次。

- 自动重启最多 3 次（`STA_RESTARTS`）。用完以后保持关闭，等系统或用户切一次软件无线开关（`OID_DOT11_NIC_POWER_STATE` 关再开），那条路径不受次数限制。
- 计数在一次关联成功后清零。
- 设备已被移除时不做以上任何一步，保持原来的行为。
- 重启期间收到的扫描请求会等待，30 秒内没起来才报未就绪，这是原有逻辑。

## 验证【离线】

在 `/var/tmp/mocha-wifi-15035.0203b.4ScLeCns`（私有构建目录）按 `../SDIO-STARTUP.md` 的六步跑过，全部通过。六份回执已复制到本目录。

`wifi/model.py` 新增 `test_rx_recovery`，6 个用例都在已关联、端口打开的状态下做：

1. 76 字节帧的帧头反码错：终止一次，剩下的 12 字节被丢掉，下一帧正常收到。
2. 帧头声称长度 `0x3000`：终止一次，下一帧正常收到。
3. 信道 5、1614 字节以太帧、子类型 2 的事件、BDC 版本 1，四帧依次到达：都丢弃，不终止，下一帧正常收到。
4. 一条扫描事件里先是一条 IE 越界的 BSS，再是一条正常 BSS：只上报正常的那条，扫描正常结束。
5. 连续 8 帧帧头不可信：前 7 次终止，第 8 次适配器停止，返回 `MW_FORMAT`。
6. PSM 看门狗事件：适配器照旧停止，链路报断开。

用 0.2.0.2 的 `fullmac.c` 跑同一份 `model.py`，第 1 个用例就失败。所以这些用例确实能区分新旧行为。

ARM 侧回放执行的是新链接的 `MochaWlan.sys`：

- SDIO 启动对照（R2b 与候选，核心修订 11/14/15）：通过；
- NDIS 回归：109 次 OID 调用、108 次异步完成、61 条指示、10 次发送完成、5 个接收 NBL，与 0.2.0.2 相同；
- 电源回归：原有场景不变，新增一个场景（见下），合计 9 次固件启动、释放 9 个不同的 F2 引用，通过。

电源回归新增的场景，在 ARM 指令级执行真实的 NDIS 回调和工作线程：

1. 软件无线开，固件起来；
2. 模型卡发 PSM 看门狗事件。工作线程停掉两个功能、释放 F2、报硬件无线关；
3. 时钟走到 1999 ms 时不重开，2000 ms 时重开 F2、重新下载固件，报无线开；
4. 再停两次，分别在 4000 ms、8000 ms 重启；扫描正常完成；
5. 第四次停止后，60 秒内不再重启；切一次软件无线开关后重新启动，扫描正常；
6. 关联成功后再停：报断开，2 秒后又自动重启，说明计数已清零；
7. 软件无线关，所有 F2 引用各释放一次。

用 0.2.0.2 的 `station.c`、`sta.h` 构建（得到只含改法一的 `MochaWlan.sys`，`fa5f2be750e34c99…`），跑同一份新回归：在第 2 步失败，报 `F2 remains referenced`。所以新场景确实能区分新旧行为。

模型卡新增了读帧终止：写 `FRAMECTRL` 第 0 位时丢掉正在读的那一帧的剩余部分，`RFRAMEBC` 返回剩余字节数。真实芯片的终止时序没有板上依据。

## 文件与哈希

源码：

| 文件 | SHA-256 |
|---|---|
| `wifi/fullmac.c` | `379c6f0dfb4a48d70e76c0a43bf519c647809ef8cbbd2724bf16eb389f0804fa` |
| `wifi/model.py` | `bfcfea17939f642aa2a014465815134668b9c297318f2417ae5a116b6b5b26dc` |
| `wifi-ndis/MochaWlan.inf`（`DriverVer=03/01/2017,0.2.0.3`） | `3fc20d5ce6ae1dfe8bdfcf04c27f98e7e29a4b84c5d13a70f0beb9015794d5dc` |
| `wifi-ndis/build.py`（只改了版本断言） | `b03a7d40d0cb8ee76b0ee9105374071e8f295f9d10a79fe47de81b3e9d300af5` |
| `wifi-ndis/station.c` | `7677b8faa3c58b2c659a89c58320b7dd7fd1e44653cfa445b3689b9a3516182e` |
| `wifi-ndis/sta.h` | `d5c0999960cc55da587398c6e3ed56c2c532ce1384c47acfd41c5dc1f4c02d46` |
| `wifi-ndis/tests/power_15035.py` | `77aa6cea5cec45fc9b8ec78f63ad9fedf67a3cd51ca44dea5434ed2a4578fd16` |

未签名产物（构建可复现：同一套工具从 0.2.0.2 源码重建，五个哈希与 `../SDIO-STARTUP.md` 记录的完全一致）：

| 产物 | SHA-256 |
|---|---|
| `wifi-ndis/MochaWlan.sys`（583,168 字节） | `1389e319cff56ae4123ebd6decc4440c17f61464898e8ca25ebedd7b34302e62` |
| `wifi-ndis/MochaWlan.inf`（UTF-16） | `08b9827f1f0302bdec15936c504790fe71648b69d8ed6740fbe2b15cf0e32f05` |
| `wifi/backend/MochaFullmac.lib` | `664e86e6ab1925cef27b8b57e9c8e63acdbbf36f91fd36008549b5db18a69573` |
| `wifi/driver/MochaSdio.sys`（不变） | `37709565b17547b322704e8215f662a9236cff4a14d508516f9f4c7eb6a4627d` |
| `wifi/driver/MochaSdio.inf`（不变） | `6f2219d79d43ea86aa47b9b7c9708e712fcadb65e2acfd9dedee5e6bfbf433fb` |

本目录的回执：

| 文件 | SHA-256 |
|---|---|
| `model.json` | `ef5bb48672725ddfe1bb694056dfefa7f436621c35353ed466b4f8e4d467ebc7` |
| `driver-build.json` | `75abd70fdaba45eea3eced11ece51e10b15241b2d6b68f2a15c30364abeb20ae` |
| `ndis-build.json` | `135ca0d3c395001c6628ce75596fd8442e7feb93597138fa73948a4936f7de61` |
| `ndis-regression.json` | `af008eb9acc059cefd3eb6af8a39a0b8c4dfac7bb3afc48524a28b5031017670` |
| `power-armnt.json` | `4f881b1ae2b4a1918ae6b89526d385c5037bccdfac0139d1b615efc4bdea0176` |
| `sdio-startup-armnt.json` | `3f9cf52c367073a6ecd15a665c99e129e3dfa804fac7f0b8b6afde9c4d9a5403` |

改动前（0.2.0.2）的哈希：`station.c` `1de8c15e2986cb6cc451660d54c3537e85ef3a3644e3d02e90c7df55fa1e12dd`、`sta.h` `44a0f5de19d7e66f027b56fb3617fe30cfd6d5b94a243987856001ffcadb514f`、`power_15035.py` `4c9573b30dfd480413e7c99e60b6800af9880ade05d2dc901b7a0f2f10c0417c`；`fullmac.c` `820af6bce485fa871263176190f0eca84055668e9d014096a12ed76f7f2b99af`、`model.py` `ab17483aaae724e98668c13977923ff3cafe10b13a02a6d750135d7b842a926d`、`MochaWlan.inf` `b6c382caf3be4771992058dd64873b5edbb53b66755eb0727269d5497724b4e5`、`build.py` `e682e6f1df58cfc651426942ae5b68de32f417ebb259904aa2da7373a0a8ca75`。改动前的整套 `wifi/`、`wifi-ndis/` 源码另存在会话临时目录，没有进项目；临时目录可能被清掉，回退时以这里的哈希核对。

## 与已交付的 R6 增量包的关系

R6 增量包里是已签名的 F1/F2 0.2.0.2，本次没有动它，它的签后回放也不受影响。0.2.0.3 要用到板上，需要按维护人的签名流程另做新包、新目录文件；不复用旧目录文件。

## 还没做

- I/O 错误时的 F2 中止和 NAK 重传。
- 任何板上验证：板上 SdBus、真实芯片的终止时序、真实热点的扫描、关联、DHCP 都没有测。

## 复现

在项目根目录：

```sh
export PYTHONDONTWRITEBYTECODE=1
MOCHA_WIFI_BUILD_ROOT="$(mktemp -d /var/tmp/mocha-wifi-15035.XXXXXXXX)"
export MOCHA_WIFI_BUILD_ROOT
python3 -B wifi/build.py --only driver
python3 -B wifi-ndis/build.py
python3 -B wifi/model.py
python3 -B wifi-ndis/tests/sdio_startup.py --r2b build/windows-avwifi-15035/wifi-ndis
python3 -B wifi-ndis/tests/ndis_regression.py
python3 -B wifi-ndis/tests/power_15035.py
```
