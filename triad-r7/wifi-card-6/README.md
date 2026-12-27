# wifi-card-6：把修好信号格数的无线网卡驱动写进 TF 卡

**状态（2026-12-27）：脚本备好，在假卡上演练过；没有签名，没有写卡。** 机主说了“测完后签名并写卡”：等 `../wifi-card-5` 的蓝屏测试（带无线至少 2 小时）跑完、卡插回电脑以后才做，只管这一次。**随后机主说“这个问题到时候再修吧”：先放着，要写之前再问一次。**

只换一个文件 `MochaWlan.sys`，两处（`System32\drivers` 和驱动仓库）：

| | 签名件 SHA-256 |
|---|---|
| 卡上现在的（`../wifi-card-4`） | `fbcc2f1e95a5249be8598110911c3c5a83e10817ad98b090ed633c9b8528e5a9` |
| 新的（`../wifi-signal-1`） | 还没有签；签名前 `c250c7eb630d8bf8…` |

## 先看测试结果

- **没有蓝屏**：照下面的次序做。
- **又蓝屏了**：先不写，先查蓝屏。
- 写之前先读一次这次运行的记录（只读），和 `../wifi-card-5/README.md` 的表对比：`python3 -B triad-r7/wifi-signal-1/trail.py --device /dev/sdX`

## 次序

先确认没有别的会话在用卡。写卡程序不要用 `timeout` 去掐。

```bash
python3 -B triad-r7/wifi-card-6/sign.py --issue
```

```bash
python3 -B triad-r7/wifi-card-6/rehearse.py
```

```bash
python3 -B triad-r7/wifi-card-6/card.py check --device /dev/sdX
```

```bash
python3 -B triad-r7/wifi-card-6/card.py write --device /dev/sdX --owner-said-sign-and-write
```

退回旧驱动（要机主说了才做）：

```bash
python3 -B triad-r7/wifi-card-6/card.py restore --device /dev/sdX --owner-said-restore
```

Windows 没有正常关机、在休眠、卡上的驱动不认识、或者另外两个无线驱动不是配套的版本，脚本都拒绝写。演练 13 种情形【离线】：`rehearse.py`。

平板上怎么算通过，见 `../wifi-signal-1/README.md` 第 4 节。
