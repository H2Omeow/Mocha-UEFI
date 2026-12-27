# display-card-1：把换分辨率的驱动写进 TF 卡

**状态（2026-12-27 02:22）：机主说“签名并写卡”，已签名并写进 TF 卡，读回一致。** 2026-12-27 从卡上读回的记录：它一启动就退出，画面仍由微软的驱动管【真机】；修好的是 `../display-modes-2`，2026-12-27 19:04 由 `../gpu-card-2` 换到卡上；本目录的 `remove` 对两版都有效。 回执 `../2026-12-27T022202+0800-card-display-1.json`（`49f817145deac64b046063d78c8689f15a0df1d0caab2fb51c9b53a5bccbe815`），签名回执 `sign-receipt.json`（`f59c363ab9d6105b2e1cab59a6dc585a3d1c0c716894348dcd856a93f2015098`）。撤掉要机主另外说。驱动做什么、怎样防黑屏、在平板上怎么试，见 `../display-modes-1/README.md`。

## 卡上多了什么

- `Windows\System32\drivers\mochadisp.sys`（签名件，25,544 字节，`782c9dfde21bceccbaa8c06185c0fbb1448324ff96e9e5745f57f92f41fd8108`）和 `mochadisp.dat`（保险，4,096 个零）。
- 注册表里一个新的服务项 `ControlSet001\Services\mochadisp`。只改了 6 小块（每块 4 KiB）。在副本上试过撤掉，每个键和值都和原来一样【离线】。旁边 4,025 个文件前后一致。

不动：微软的 `BasicDisplay.sys` 和它的登记、别的驱动、证书库、驱动仓库、安装文件、启动设置、ESP、D 盘。

## 命令

```bash
python3 -B triad-r7/display-card-1/card.py look --device /dev/sdX
```

`look` 和 `check` 只读；`check` 做完写卡以前的全部核对，但不写。`install`、`remove` 要机主先说。`results` 在测试以后读记录。

写卡以前必须正常关过 Windows，否则工具拒绝。写完真正卸载、只读挂载、逐字节读回，再比较旁边约 4,000 个文件。写到一半断了，同一条命令接着写。

## 退路

- 平板自己会退回微软的驱动（见 `../display-modes-1/README.md` 第 3 节），一般用不着下面这些。
- `card.py remove --device /dev/sdX --owner-said-restore`：删掉服务项，再删两个文件。
- 强制断电以后注册表没有收尾，上面这条会拒绝。加 `--after-forced-off`：只删 `mochadisp.sys`，Windows 找不到它就用微软的驱动。文件系统也被标成“脏”时再加 `--repair-file-system`，它会丢掉文件系统没做完的日志，要先问机主。

## 签名

`sign.py --issue` 只签 `mochadisp.sys`，用只管这一次的本地开发证书，私钥不保存，证书不进任何证书库。做事的是 `../gpu-card-1/sign.py`，它没有改。
