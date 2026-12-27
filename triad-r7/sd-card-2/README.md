# sd-card-2：把补好的 TF 卡驱动写进卡里

**状态：2026-12-27 22:05 签名并写进了 TF 卡，机主说“签名并写卡”。提速留在机主设的第 1 档。机主 2026-12-27 22:27 报告：在平板上“一切正常”【真机】。用了多久、日志里有没有出错记录，还没有读卡核对；第 2、3 档还没有试。**

补了什么见 `../sd-once-1/README.md`：同一个请求不再完成两次。提速和 `../sd-speed-1` 一样。

## 1. 改了什么

只换了 `C:\Windows\System32\drivers\mochasd3.sys`：

| | 大小 | SHA-256 |
|---|---|---|
| 换之前（`sd-speed-1`） | 18,384 字节 | `c468557fdcfc473be72e52a7d7bb5b23464da8907d28d7c9d053e73f1fc2d9d9` |
| 换之后（`sd-once-1`） | 18,376 字节 | `71ffb71c363ec29c4acc222a141d441f3692def984a76d782e875798b91725fc` |

写完真正卸载，再只读挂上，逐字节读回相同；注册表没有变，旁边 4,032 个文件没有变。回执 `triad-r7/2026-12-27T220530+0800-card-sd-once-1.json`（`b0ccf05587e0bfd2b188e804e1624198ccb82dc89705cd530f95ed9b804ec30f`），签名回执 `sign-receipt.json`。

备份：上一版在 `build/windows-triad-r7/card-sd-2/before/`，最早那版（0.2.1.0）在 `build/windows-triad-r7/card-sd-1/before/`，卡上的驱动库里也还有最早那版。

第一次写时程序停了 5 分钟：它在等全电脑的磁盘同步，另一个程序的虚拟磁盘那时卡住了。卡当时一个字节也没有写，核对过。脚本改成只同步卡这个分区以后，22 秒写完。

## 2. 上一次开机的结果【真机】

2026-12-27 21:52 正常关机的那次开机，用的是换之前的驱动，提速第 1 档第一次生效。驱动自己记下的：

> 启动自检：通过；CPU 5.6 MB/s，DMA 11.4 MB/s；现在用：DMA 读

也就是读卡约快一倍。没有出错后降速的记录。日志的副本在 `build/windows-triad-r7/card-sd-2/read-2026-12-27T220604+0800/`（只在这台电脑上）。那次开机很短，只到进桌面再关机。

## 3. 在平板上怎么试

1. 正常启动，用一阵，从开始菜单关机。
2. 没问题再双击 `C:\MochaSd\SPEED-2`，重启；最后才是 `SPEED-3`。第 2 档起会改变写卡的办法，在这块板上是第一次。
3. 卡插回电脑后读结果（只读）：

```bash
python3 -B triad-r7/sd-card-2/card.py results --device /dev/sdX
```

能进 Windows 但不对劲：双击 `SPEED-0`，重启。

## 4. 退回

退回上一版：

```bash
python3 -B triad-r7/sd-card-2/card.py restore --device /dev/sdX --owner-said-restore
```

退回最早那版，加 `--original`。如果提示“Windows was not shut down completely”，再加 `--after-forced-off`。退回走的是和写入同一段程序，但退回本身没有在卡上试过。

`../sd-card-1/card.py restore` 现在不能用了，它不认识新的驱动，会拒绝，不会写坏。
