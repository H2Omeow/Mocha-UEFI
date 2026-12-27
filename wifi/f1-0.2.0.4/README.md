# F1 0.2.0.4 候选：SDIO 读出错时中止 F2，并请固件重发

2026-12-13。**【离线】** 只改了 F1（`MochaWlan.sys`）的两处：

- FullMAC 后端 `wifi/fullmac.c`：收包时 SDIO 读出错的处理；
- F1 传输层 `wifi/sdbus_io.c`：新增一条 CMD52。

F2 `MochaSdio.sys` 与 0.2.0.2、0.2.0.3 逐字节相同（`37709565…`）。本次没有签名，没有打包，没有上板，也没有进 Windows。

## 问题

在 0.2.0.3 里，F2 读本身出错时，`receive()` 直接把错误返回。这里的出错指 SdBus 报 I/O 错误（`MW_IO`），例如 CRC 错或数据超时。

错误返回后，`mw_service()` 调用 `fault()`，适配器停止。0.2.0.3 的自动重启要等 2 秒后重新下载固件，这期间连接是断开的。所以一次偶发的 SDIO 读错误，就会造成一次断线和重连。

0.2.0.3 也没有收拾芯片一侧的状态：

- 出错的那条 CMD53 在芯片上可能还没结束；
- 读到一半的帧也没有终止；
- 丢掉的帧不会再来，即使它是控制命令的应答或关联事件。

## 改法：对照上游 brcmfmac

参考源码在 `build/windows-avwifi-15035/wifi/references/`，各文件哈希：

- `sdio.c` `b6271e8f5c6d9049386c781211a078e916fa90580df3938b321c5b8ce2f236d6`
- `brcmsdh.c` `cedb7ad994a38a818cfca204b608d00dcfe70f64b495b4d40b5d0d4ed2d05a8d`
- `brcm-sdio.h` `884ffdbb19500e00da6ae33ca2f8777d01c20fe37f935506fbe7e11040a89137`

| 情况 | 上游 | 0.2.0.4 |
|---|---|---|
| 读帧头（前 64 字节）出错 | `brcmf_sdio_readframes()` 调用 `rxfail(bus, true, true)`（`sdio.c:1897`） | 中止 F2，终止读帧，发 NAK |
| 读控制帧正文出错 | `brcmf_sdio_read_control()` 调用 `rxfail(bus, true, true)`（`sdio.c:1814`） | 同上 |
| 读事件帧正文出错 | `rxfail(bus, true, RETRYCHAN(channel))`（`sdio.c:1956`）；`RETRYCHAN` 只对事件信道为真（`sdio.c:541`） | 同上 |
| 读数据帧正文出错 | 同一调用，`RETRYCHAN` 为假 | 中止 F2，终止读帧，不发 NAK。这一帧丢弃，接着读下一帧 |
| 读聚合帧（superframe）出错 | `brcmf_sdio_rxglom()` 调用 `rxfail(bus, true, false)`，并清掉聚合状态（`sdio.c:1634`） | 同上。聚合状态在读之前就已清掉 |
| 发出 NAK 之后 | 置 `rxskip`（`sdio.c:1250`），期间不读帧（`sdio.c:1871`、`2681-2683`）；邮箱报 `HMB_DATA_NAKHANDLED` 后清掉它，并补一次帧指示（`sdio.c:1136-1143`） | 同上：置 `rxskip` 期间 `poll()` 不读帧；邮箱第 0 位到来时清掉并读帧 |
| 一直等不到 NAKHANDLED | 一直等 | 1000 ms 后按总线失效处理，返回 `MW_TIMEOUT`。适配器停止，交给 0.2.0.3 的自动重启 |
| 连续出错 | 没有上限 | 与"帧头不可信"合计。连续第 8 次（`RX_FAIL_LIMIT`）时返回原来的错误，适配器停止；成功读完一整帧即清零 |
| 其他错误，如设备已移除、请求被取消（`MW_OFFLINE`） | — | 不做恢复，照旧停止 |

上游另外几处 `rxfail`（`sdio.c:1973`、`1984`、`2006`）属于"按上一帧预告的长度直接读下一帧"的路径。本驱动总是先读 64 字节帧头，不走这条路径。

### 恢复步骤（`fullmac.c` 新函数 `rx_error()`）

1. 用 F0 CMD52 向 CCCR `0x06`（I/O abort）写 2，即中止 F2。结果忽略，与上游 `brcmf_sdiod_abort()`（`brcmsdh.c:739-748`）相同。从不写第 3 位 RES，那一位会复位整张卡。
2. 终止读帧，沿用 0.2.0.3 的 `terminate()`：F1 写 `FRAMECTRL`（`0x1000d`）第 0 位，轮询 `RFRAMEBCHI/LO` 直到 0，最多 256 次。
3. 需要重发时，向 SDIO 核心的 `tosbmailbox`（核心基址 + `0x40`）写 `SMB_NAK`（1，`sdio.c:254`）。写成功后才置 `rxskip`，并记下时间。

`poll()` 原来就读 `tohostmailboxdata`（基址 + `0x4c`），并用 `tosbmailbox` 应答。寄存器偏移见 `brcm-sdio.h:223-226`。邮箱第 0 位原来当作"有帧可读"处理，现在另外清掉 `rxskip`。

### Windows 传输层（`wifi/sdbus_io.c`）

共用函数 `mw_sd_direct()` 在 `sdbus_ops.c` 里，F2 包也链接了它。它在 F0 上只允许写 IOEx（寄存器 2），所以会拒绝中止命令。

为了不改 F2 包，由 F1 传输层的 `direct()` 自己处理这一条命令：

- 条件：F0、写、寄存器 6、值 2；
- 用 F1 的 SdBus 接口发一条 CMD52：`SDCMD_IO_RW_DIRECT`、写、无数据阶段、R5 应答；
- 应答检查与共用的 `submit()` 相同：应答至少 2 字节，R5 标志位 `0xcb00` 全为 0；
- 其他值一律返回 `MW_RANGE`，不发命令。

`sdbus_ops.c`、`wire.c`、`driver.c` 都没动，所以 `MochaSdio.sys` 不变。

**【推断】** Windows 的 SdBus 是否接受功能驱动写 F0 的中止寄存器，没有依据。如果它拒绝，`rx_error()` 会忽略这个结果，照样终止读帧、发 NAK，效果退回到"只终止加 NAK"。这一点只能上板确认。

## 验证【离线】

两个全新的私有构建目录，产物逐字节相同，七份回执内容也相同：

- 第一次构建并跑回归：`/var/tmp/mocha-wifi-15035.0204.pKe9K82z`；
- 第二次按下面"复现"的七步从头再跑一遍：`/var/tmp/mocha-wifi-15035.0204v.67H90w00`。本目录的回执取自这一次。

### 主机模型（`wifi/model.py`）

模型卡新增了这些能力：

- F0 只接受"寄存器 6 写 2"，其他 F0 写判为失败；
- 可以按条件让某一次 F2 读返回错误，并可选择"数据已经送出"，即读帧计数照样前移；
- 写 `tosbmailbox` 第 0 位时，把丢掉的那一帧放回队首，在 `tohostmailboxdata` 置 NAKHANDLED，并置主机邮箱中断；
- 也可以设成不响应 NAK。

新增 `test_rx_io_errors`，9 个用例：

1. 数据帧的帧头读在送出 64 字节后出错：依次是中止 F2、终止读帧、发 NAK。这次服务不读任何帧；下一次服务读到重发的帧，两帧各收到一次。
2. 帧头读在送出任何数据之前就出错：步骤相同，原帧收到一次。
3. 数据帧正文读出错：中止、终止，不发 NAK。这一帧丢弃，下一帧收到。
4. 聚合帧读出错：中止、终止，不发 NAK。聚合帧丢弃，下一帧收到。
5. 事件帧正文读出错：发 NAK。断开关联事件重读后生效，链路报断开。
6. 控制命令等待应答期间，应答正文读出错（有效信道应答 112 字节）：发 NAK。命令只发一次，应答读两次，13 个信道的 2.4 GHz 扫描照常提交并完成。
7. 固件不回 NAKHANDLED：999 ms 时仍在等，1000 ms 时适配器以超时停止。
8. 连续 8 次读出错：前 7 次各做一遍中止和 NAK，第 8 次适配器以 I/O 错误停止。
9. 读的时候报设备已移除：不中止、不终止、不发 NAK，适配器停止。

原有结果不变：

- 主流程 CMD52 13,696 次、CMD53 4,555 次，与 0.2.0.3 相同；
- SDIO 启动、CCCR 就绪、扫描频段、`test_rx_recovery` 四组输出，与 0.2.0.3 的 `model.json` 逐项相同。

反向检查：同一份 `model.py` 配 0.2.0.3 的 `fullmac.c`（`379c6f0d…`），第 1 个新用例就失败，适配器直接停止。

### ARM 侧

执行的是新链接的 `MochaWlan.sys`（`5b0417fe…`）。

**新增 `wifi-ndis/tests/sdbus_abort.py`。** 在 Unicorn 里直接执行映射文件中 `sdbus_io.obj` 的静态函数 `direct`（`0x408470`）。

- 镜像里链接进来的 `sdbus.lib` 函数 `SdBusSubmitRequest`，在入口处由测试接管；
- 结构偏移由测试用同一套 WDK 头和驱动头现场编译得出。

10 个用例：

1. F0、写、寄存器 6、值 2：发出且只发出一条命令。
   - 请求类型 `SDRF_DEVICE_COMMAND`；
   - 命令描述为 52、标准类、写、仅命令、R5；
   - 参数 `0x80000c02`，按 SDIO 规范即写标志（第 31 位）、功能 0、地址 6、数据 2；
   - 没有 MDL，长度 0，返回 `MW_OK`。
2. 总线报超时：返回 `MW_IO`，保留状态码。
3. R5 带 ERROR：返回 `MW_IO`，保留状态码。
4. R5 带 COM_CRC_ERROR：返回 `MW_IO`，保留状态码。
5. 没有应答字节：返回 `MW_IO`，保留状态码。
6. 值为 0、1、3、4、7、8（RES）、0x0a（RES 加 F2）、0xff：都返回 `MW_RANGE`，不发命令。
7. F0 写寄存器 7：返回 `MW_RANGE`，不发命令。共用函数的限制没变。
8. F0 写 IOEx（寄存器 2）：仍走共用函数，命令与原来相同。
9. F0 读寄存器 6：普通读，返回应答字节。
10. 传输已取消：返回 `MW_OFFLINE`，不发命令。

反向检查：同一测试跑 0.2.0.3 的 `MochaWlan.sys`（`1389e319…`），第 1 个用例就失败，没有发出命令。

**NDIS 回归新增一步。** 在已关联、端口打开时，让一个接收帧的帧头读在送出 64 字节后出错：

- 这次服务里，链接后的后端依次中止 F2、终止读帧、发 NAK，不向 NDIS 指示任何东西；
- 下一次服务读到重发的帧，按原格式指示一次，没有状态指示。

整体计数：

- 109 次 OID 调用、108 次异步完成、61 条指示、10 次发送完成，与 0.2.0.3 相同；
- 接收 NBL 从 5 个变为 6 个，多出的一个就是这一步；
- CMD52 从 15,978 次变为 16,015 次，CMD53 从 5,306 次变为 5,317 次，相应增加。

**其他两组：**

- SDIO 启动对照（R2b 与候选，核心修订 11、14、15）：寄存器序列与 0.2.0.3 相同，通过。
- 电源回归：9 次固件启动，释放 9 个不同的 F2 引用，与 0.2.0.3 相同，通过。

### 没有覆盖的

- 板上 SdBus 是否接受 F0 中止写。
- 真实固件处理 NAK 的时序。模型里是立即处理。
- 真实固件的 `tohostmailboxdata` 里，NAKHANDLED 与其他邮箱位同时出现的情况。模型里它单独出现。

## 文件与哈希

源码：

| 文件 | 0.2.0.3 | 0.2.0.4 |
|---|---|---|
| `wifi/fullmac.c` | `379c6f0dfb4a48d70e76c0a43bf519c647809ef8cbbd2724bf16eb389f0804fa` | `08dd9f05b56120dee239db61c29570381b15b0f5e86317c4c6cba60d4da1184a` |
| `wifi/sdbus_io.c` | `38919b09d165ef4d22aa7adafcd6b11454654f3836217d259946c31f44124f27` | `04c97378b1b0578ea0c906d1fb30a5473847ab384d7d350d9e68737796f0f1de` |
| `wifi/model.py` | `bfcfea17939f642aa2a014465815134668b9c297318f2417ae5a116b6b5b26dc` | `b09e7ccef2b236d3b4ed6b5f52fcdf7f1a31a94106b4d73cb95aadfb74885b78` |
| `wifi-ndis/MochaWlan.inf`（`DriverVer=03/01/2017,0.2.0.4`） | `3fc20d5ce6ae1dfe8bdfcf04c27f98e7e29a4b84c5d13a70f0beb9015794d5dc` | `f2f7c186ac9810ae14bed9436d133f79da13ecc52a49bb5b365041a559e80630` |
| `wifi-ndis/build.py`（只改了版本断言） | `b03a7d40d0cb8ee76b0ee9105374071e8f295f9d10a79fe47de81b3e9d300af5` | `5cc2b3bc535f894d1b99d1156c78f6a5ac22ba7c3ed15acfef342a8c066eceb7` |
| `wifi-ndis/tests/ndis_regression.py` | `bba281b3aa9f7c44a9a1f2156d9ca16c39a6143f25fe79bd26de275ac622e16d` | `8f23cfd4db7e2b8fc960290175e1810725d55bfb74e83b23da0c620f8b3c18b0` |
| `wifi-ndis/tests/sdbus_abort.py`（新增） | — | `4e9f26983f524967d070955e87b72d38022da6af01c1735e1b7e6fb101e9beb6` |

其余源码与 0.2.0.3 相同，35 个哈希已与 0.2.0.3 的回执逐一核对过。

未签名产物（两次构建逐字节相同）：

| 产物 | SHA-256 |
|---|---|
| `wifi-ndis/MochaWlan.sys`（583,680 字节） | `5b0417fe608eac6a84d025b117eb8037d2416f328bebe5ab67d99d9dcb62958e` |
| `wifi-ndis/MochaWlan.inf`（UTF-16） | `cf5069fb169797269d18c037d5bb764f6c2fcc6baeb9f277cd35a78046b59496` |
| `wifi-ndis/MochaWlan.map` | `bc98617538bcd548bfc24cbaf34b026ef711c5ddeba7b4da3bf7b444b49eeb4f` |
| `wifi/backend/MochaFullmac.lib` | `bb0cf2be2b40adfde886674eecaf64352f3c31774fcdaedfcf700fc832aa8f23` |
| `wifi/driver/MochaSdio.sys`（不变） | `37709565b17547b322704e8215f662a9236cff4a14d508516f9f4c7eb6a4627d` |
| `wifi/driver/MochaSdio.inf`（不变） | `6f2219d79d43ea86aa47b9b7c9708e712fcadb65e2acfd9dedee5e6bfbf433fb` |

本目录：

| 文件 | SHA-256 |
|---|---|
| `model.json` | `e5802caf641f4c9d269e5698d5db161d3586065bd1d466c3debae44b2c76f41d` |
| `driver-build.json` | `7c1e5402446b9deb22bf6e81ddc3191748905cc556396190d08955646ff6f271` |
| `ndis-build.json` | `9f94844cbb81054c80c33f239a77faa94f6dedbe6f1a1144b3a536e17420f0b3` |
| `ndis-regression.json` | `ff0b36881bcc157ff864960012802f7610a4fb230519260decad9a64314808ba` |
| `power-armnt.json` | `f14ea3549c005d2d51c0fd12904b24be5470019d7884597a4d041c16726bfe34` |
| `sdio-startup-armnt.json` | `914ac4c3bb3feb906bf076ef43656aa3b6a1594a7803424b3464c39f55cd925f` |
| `sdbus-abort-armnt.json` | `e5ce78038ee3f9e65f607ce714b3e0335dd526af629047aff1b82e621599041e` |
| `0.2.0.3-to-0.2.0.4.diff` | `8ed8a17449cdc17553f889f74c6f2dbfde16b038d45e4bcf9c21f63ab06af07e` |

`0.2.0.3-to-0.2.0.4.diff` 是上表 7 个文件相对 0.2.0.3 的统一 diff：

- 在 0.2.0.3 源码上 `patch -p1`，能逐字节得到当前文件，已验证；
- `patch -R -p1` 可以回退。

## 与已交付的 R6 增量包的关系

R6 增量包里是已签名的 F1/F2 0.2.0.2，本次没有动它。

0.2.0.4 要用到板上，需要维护人按签名流程另做新包和新的目录文件，不复用旧目录文件。只有 F1 变了，F2 不变。

## 还没做

- 发包出错时的 F2 中止和写帧终止（上游 `brcmf_sdio_txfail()`，`sdio.c:1257`）。0.2.0.4 发包出错仍然让适配器停止。
- 任何板上验证，包括：
  - 板上 SdBus 是否接受 F0 中止；
  - 真实芯片的终止时序和 NAK 重发；
  - 真实热点的扫描、关联、DHCP。

## 复现

在项目根目录运行：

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
python3 -B wifi-ndis/tests/sdbus_abort.py
```
