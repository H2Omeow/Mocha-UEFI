# F1 0.2.0.5 候选：SDIO 写出错时中止 F2、终止写帧

2026-12-13。**【离线】** 只改了 F1（`MochaWlan.sys`）的 FullMAC 后端 `wifi/fullmac.c`，即发包时 SDIO 写出错的处理。

- F2 `MochaSdio.sys` 与 0.2.0.2 到 0.2.0.4 逐字节相同（`37709565…`）。
- F1 传输层 `wifi/sdbus_io.c` 没动，沿用 0.2.0.4 加的 F0 中止命令。
- 本次没有签名，没有打包，没有上板，也没有进 Windows。

0.2.0.5 包含 0.2.0.3、0.2.0.4 的全部改动。

## 问题

在 0.2.0.4 里，F2 写本身出错时，`transmit()` 直接把错误返回。发数据帧和发控制命令两条路径都会调用 `fault()`，适配器停止。之后由 0.2.0.3 的自动重启接手，断线约 2 秒。

芯片一侧的状态也没有收拾：出错的那条 CMD53 在芯片上可能还没结束，写到一半的帧也没有终止。

## 改法：对照上游 brcmfmac

参考源码与 0.2.0.4 相同，在 `build/windows-avwifi-15035/wifi/references/`，各文件哈希：

- `sdio.c` `b6271e8f5c6d9049386c781211a078e916fa90580df3938b321c5b8ce2f236d6`
- `brcmsdh.c` `cedb7ad994a38a818cfca204b608d00dcfe70f64b495b4d40b5d0d4ed2d05a8d`
- `brcm-sdio.h` `884ffdbb19500e00da6ae33ca2f8777d01c20fe37f935506fbe7e11040a89137`

| 情况 | 上游 | 0.2.0.5 |
|---|---|---|
| 写出错后的收拾 | `brcmf_sdio_txfail()`（`sdio.c:1257-1276`）：中止 F2；`FRAMECTRL` 写 `SFC_WF_TERM`（第 1 位，`sdio.c:245`）；读 `WFRAMEBCHI/LO`（`0x1001a`/`0x10019`，`brcm-sdio.h:87-89`），读到两者都为 0 就停，最多 3 次。每一步出错都不管 | 新函数 `txfail()`，步骤相同。中止的结果忽略；终止写帧、读计数这两步本身出错时，按总线失效处理 |
| 数据帧写出错 | `brcmf_sdio_txpkt()`（`sdio.c:2297-2329`）：收拾后不重发，这批包按失败完成（`sdio.c:2324`），序号不前移（`sdio.c:2320-2321`） | 同上。`mw_send_ethernet()` 返回 `MW_IO`，适配器不停；NDIS 把这个 NBL 按 `NDIS_STATUS_FAILURE` 完成。下一帧沿用同一个序号 |
| 控制帧写出错 | `brcmf_sdio_tx_ctrlframe()`（`sdio.c:2395-2455`）：收拾后用同一个序号重写，最多再写 `TXRETRIES`（2，`sdio.c:121`）次，共 3 次；写成功才前移序号 | 同上 |
| 控制帧 3 次都写失败 | 错误由 `brcmf_sdio_bus_txctl()`（`sdio.c:2933`，返回处 `sdio.c:2967`）交给这条命令，总线状态不变 | 这条命令返回 `MW_IO`，适配器不停。调用方按命令失败处理，例如扫描请求失败、OID 失败 |
| 连续出错 | 没有上限 | 连续第 8 次写出错（`TX_FAIL_LIMIT`；控制帧每重写一次都算一次）时不再收拾，返回原来的错误，适配器停止。任何一次写成功即清零 |
| 设备已移除、请求被取消（`MW_OFFLINE`）等非 I/O 错误 | — | 不做收拾，照旧停止 |

上游控制帧写失败后，DPC 本轮还会打印 "halting operation"，清掉本轮记下的中断状态，并且不立即重新调度（`sdio.c:2723-2735`）。这一步不改变总线状态。本驱动没有对应这一步，照常继续轮询。

### 收拾步骤（`fullmac.c` 新函数 `txfail()`）

1. 用 F0 CMD52 向 CCCR `0x06`（I/O abort）写 2，中止 F2，结果忽略。这与 0.2.0.4 读出错时相同，走 `sdbus_io.c` 里 0.2.0.4 加的那条 CMD52；从不写第 3 位 RES。
2. F1 写 `FRAMECTRL`（`0x1000d`）第 1 位 `SFC_WF_TERM`，终止写帧。
3. 先读 `WFRAMEBCHI`，再读 `WFRAMEBCLO`。两者都为 0 就停，最多 3 轮；3 轮后仍不为 0 也照样继续，与上游相同。

第 2、3 步的 CMD52 本身出错时，返回该错误，适配器停止。上游忽略这些错误，这里更保守。

### 重复的控制命令

写出错不一定说明芯片没收到这一帧。如果芯片其实收到了，重写会让它把同一条命令执行两次，回两份请求号相同的应答。

这种情况本驱动原有的逻辑已能处理：

- 第一份应答完成这条命令，`poll()` 读到应答就停（`fullmac.c:269`）；
- 第二份应答到达时，要么已经不在等应答，要么请求号已换成下一条命令的，都会被丢掉（`fullmac.c:169`）。

**【推断】** 真实固件遇到重复的序号怎么处理，没有依据。它可能照常执行，模型按这种情况测，这对主机最不利；它也可能丢弃。一条命令被执行两次的后果，没有逐条核对。上游也是这样重写的。

## 验证【离线】

两个全新的私有构建目录，6 个产物逐字节相同，7 份回执也逐字节相同：

- 第一次构建并跑回归：`/var/tmp/mocha-wifi-15035.0205.GyLswpfB`；
- 第二次按下面"复现"的七步从头再跑一遍：`/var/tmp/mocha-wifi-15035.0205v.pHifNgW7`。本目录的回执取自这一次。

### 主机模型（`wifi/model.py`）

模型卡新增了这些能力：

- 可以按条件让某一次 F2 写返回错误；
- 可以选择"芯片其实收到了"，此时芯片照常处理这一帧，并允许下一帧重复上一个序号；
- 写失败且芯片没收到时，写帧计数寄存器（`0x10019`/`0x1001a`）显示这一帧的长度。`FRAMECTRL` 第 1 位把它清零，也可以设成清不掉；
- 记录写帧计数被读了几次；
- F1 寄存器出错注入 `fail_f1` 不再限于启动用到的四个寄存器，原有用法的结果不变。

恢复步骤的记录由 `rxlog` 改名为 `buslog`，读和写共用。`test_rx_io_errors` 和 NDIS 回归里相应改名，判据不变。

新增 `test_tx_io_errors`，9 个用例：

1. 数据帧写出错：依次中止 F2、终止写帧，读一轮写帧计数。发包返回 I/O 错误，芯片没收到，适配器保持关联；下一帧沿用同一个序号发出。
2. 控制帧写出错一次：中止、终止后用同一个序号重写。芯片只执行一次，扫描照常提交并完成。
3. 控制帧连续 3 次写出错：做 3 遍中止和终止后，命令返回 I/O 错误。芯片没收到，适配器保持关联，也没有报扫描结束；下一次扫描正常。
4. 芯片其实收到了控制帧：命令执行两次，第二份应答被丢掉，下一条命令拿到自己的应答。
5. 写帧计数一直不为 0：读 3 轮后照样继续，发包失败，适配器不停。
6. 连续 7 次写出错后有一次写成功：计数清零，再出错仍能收拾。
7. 连续 8 次写出错：前 7 次各收拾一遍，第 8 次适配器以 I/O 错误停止。
8. 写的时候报设备已移除：不中止、不终止，适配器停止。
9. 终止写帧本身出错：适配器以 I/O 错误停止。

原有结果不变：

- 主流程 CMD52 13,696 次、CMD53 4,555 次，与 0.2.0.4 相同；
- SDIO 启动、CCCR 就绪、扫描频段、`test_rx_recovery`、`test_rx_io_errors` 五组输出，与 0.2.0.4 的 `model.json` 逐项相同。

反向检查：同一份 `model.py` 配 0.2.0.4 的 `fullmac.c`（`08dd9f05…`），第 1 个新用例就失败（`model.py:489`）。

### ARM 侧

执行的是新链接的 `MochaWlan.sys`（`7f9433ed…`）。

**NDIS 回归新增一步。** 在已关联、端口打开时：

1. 让下一个数据帧写出错：这个 NBL 按 `NDIS_STATUS_FAILURE` 完成，芯片没收到；链接后的后端依次中止 F2、终止写帧。
2. 同一个帧再发一次，正常发出。
3. 让下一个控制帧写出错，再设一次组密钥：命令帧重写一次，OID 成功完成，固件收到一份密钥。
4. 整个过程没有状态指示，适配器也没有停止。

整体计数与 0.2.0.4 相比：

- OID 调用 109 → 110 次，异步完成 108 → 109 次，多出的是这次的组密钥 OID；
- 发送完成 10 → 12 次，多出一次失败、一次成功；芯片收到的数据帧 4 → 5 个，固件收到的密钥 4 → 5 份；
- 61 条指示、6 个接收 NBL 不变；
- CMD52 16,015 → 16,056 次，CMD53 5,317 → 5,328 次。

反向检查：同一回归跑 0.2.0.4 的构建（`5b0417fe…`），在这一步失败。日志只记录到写错误，没有中止和终止（`TX write error steps ['write error']`）。

**其他三组：**

- `sdbus_abort.py`：10 个用例通过，发出的命令与 0.2.0.4 相同。`direct` 的地址随代码增长变为 `0x4085d0`。
- SDIO 启动对照（R2b 与候选，核心修订 11、14、15）：寄存器序列与 0.2.0.4 相同，通过。
- 电源回归：9 次固件启动，释放 9 个不同的 F2 引用，与 0.2.0.4 相同，通过。

### 没有覆盖的

- 板上 SdBus 是否接受 F0 中止写（同 0.2.0.4）。
- 真实芯片写出错后写帧计数的取值，以及终止写帧的时序。
- 真实固件对重复序号的处理，以及扫描、关联等命令被执行两次的后果。
- 发包失败后 Windows 网络栈的重传行为。

## 文件与哈希

源码：

| 文件 | 0.2.0.4 | 0.2.0.5 |
|---|---|---|
| `wifi/fullmac.c` | `08dd9f05b56120dee239db61c29570381b15b0f5e86317c4c6cba60d4da1184a` | `0d2ec2e42371464ce738e8ddb5244257cc37f1be2f3bf02e4ddebf0847901e2a` |
| `wifi/model.py` | `b09e7ccef2b236d3b4ed6b5f52fcdf7f1a31a94106b4d73cb95aadfb74885b78` | `df8729efbec1438c5872602bf7ca73510c39e3be7ea7fc15886fe6cecf6123cf` |
| `wifi-ndis/MochaWlan.inf`（`DriverVer=03/01/2017,0.2.0.5`） | `f2f7c186ac9810ae14bed9436d133f79da13ecc52a49bb5b365041a559e80630` | `85b45f83463c3bc471c41b596d919de7a85058dc525c1eada754dd6f34752a0f` |
| `wifi-ndis/build.py`（只改了版本断言） | `5cc2b3bc535f894d1b99d1156c78f6a5ac22ba7c3ed15acfef342a8c066eceb7` | `7262acda848212b831f031eb552ae51c24477867ce96d2af0f4d442e1004dc66` |
| `wifi-ndis/tests/ndis_regression.py` | `8f23cfd4db7e2b8fc960290175e1810725d55bfb74e83b23da0c620f8b3c18b0` | `df410f8334a4193fc16ee12f60a909e5f1918adb26faec2cd205cff2d0574392` |

`wifi/`、`wifi-ndis/` 下其余 34 个 `.c`、`.h`、`.py`、`.inf` 文件，与改动前的 0.2.0.4 快照逐字节相同。其中包括 `sdbus_io.c`（`04c97378…`）和 `sdbus_abort.py`（`4e9f2698…`）。

未签名产物（两次构建逐字节相同）：

| 产物 | SHA-256 |
|---|---|
| `wifi-ndis/MochaWlan.sys`（583,680 字节） | `7f9433ed813ee1a326ff1d403fa37f50aa8a20f902bf5d951e119e6fc50b0eff` |
| `wifi-ndis/MochaWlan.inf`（UTF-16） | `e6db260705a26ca81d9db0a2cd64488dbba6124852d9b571036461aebeba7916` |
| `wifi-ndis/MochaWlan.map` | `d0312ab2d3d34f3a73dea3e022d096d6d47e93699def234b891e6eedb9978151` |
| `wifi/backend/MochaFullmac.lib`（629,554 字节） | `2241cdc225b6bffc7f6edd14110c3f3025c64a0544e52c4507d4d473882152ff` |
| `wifi/driver/MochaSdio.sys`（不变） | `37709565b17547b322704e8215f662a9236cff4a14d508516f9f4c7eb6a4627d` |
| `wifi/driver/MochaSdio.inf`（不变） | `6f2219d79d43ea86aa47b9b7c9708e712fcadb65e2acfd9dedee5e6bfbf433fb` |

本目录：

| 文件 | SHA-256 |
|---|---|
| `model.json` | `a976f514a2ff4c5695576e8516b52c821bdb6239c69a7625e211f52c8e40d49c` |
| `driver-build.json` | `54d66a96c62575d07e195add0e57d34341ca3f5c1ef5324ccc913c624a953e14` |
| `ndis-build.json` | `12657731b298e7e112b2a55bae42b9ee27c8722ba7557eb274bfd4362cd51a1b` |
| `ndis-regression.json` | `289d1e2195449d1e8f252c11bf042aa2b5897c4524d512eceaf8eaa73dc7a727` |
| `power-armnt.json` | `0a012f3a42d89322042e42a5a58922c3bb6f4a50cdce2ba2081f66bdecba346b` |
| `sdio-startup-armnt.json` | `df8763e3b99296d5d996df86f7d4307ad2118fe351d4ee221712a47e8862ad7f` |
| `sdbus-abort-armnt.json` | `57e55e61fc23d9ec4833e0da8b6d26bda7ad2aceb42d09196262b97f0af005b2` |
| `0.2.0.4-to-0.2.0.5.diff` | `148776158a27b5226f89e9eeb64aa8b503b26a0465cc6c2f28d85e189fa3d772` |

`0.2.0.4-to-0.2.0.5.diff` 是上面源码表里 5 个文件相对 0.2.0.4 的统一 diff：

- 在 0.2.0.4 源码上 `patch -p1`，能逐字节得到当前文件，已验证；
- `patch -R -p1` 能逐字节退回 0.2.0.4，已验证。

## 与已交付的 R6 增量包的关系

R6 增量包里是已签名的 F1/F2 0.2.0.2，本次没有动它。

0.2.0.5 要用到板上，需要维护人按签名流程另做新包和新的目录文件，不复用旧目录文件。只有 F1 变了，F2 不变。签名时只需要 0.2.0.5，不必先签 0.2.0.3 或 0.2.0.4。

## 还没做

任何板上验证，包括：

- 板上 SdBus 是否接受 F0 中止；
- 真实芯片读写出错后的终止时序、NAK 重发、写帧计数；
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
