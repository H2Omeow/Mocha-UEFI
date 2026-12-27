# sd-card-1：把新的 TF 卡驱动写进卡里，旧的先备份

**状态：2026-12-27 19:57 签名并写进了 TF 卡，机主说“现在开始写入驱动吧把旧驱动备份一份，以防万一”。提速关着。2026-12-27 约 20:22 在平板上第一次启动成功，提速没有生效；那次运行最后蓝屏，原因没有定论。这版还有一处会蓝屏的空档，已在 `../sd-once-1` 补好，2026-12-27 22:05 写进卡里换下了这一版（`../sd-card-2`）。第 1 档在平板上生效过：读卡 5.6 → 11.4 MB/s【真机】。**

**下面第 4 节的退回命令已经过时，改用 `../sd-card-2/README.md` 第 4 节。**

驱动做什么、怎样提速、还不能保证什么，见 `../sd-speed-1/README.md`。它也修好了卡住 10 秒就蓝屏的毛病（`../sd-reset-fix`）。启动固件不用换。

## 1. 改了什么【离线】

只换了一个文件，`C:\Windows\System32\drivers\mochasd3.sys`，Windows 启动时装入的就是它：

| | 大小 | SHA-256 |
|---|---|---|
| 旧（0.2.1.0） | 13,784 字节 | `444cae0c9959272999ef6ba8e8fdac1081118cf1fb7f265643d8c6a7ec65f1fe` |
| 新 | 18,384 字节 | `c468557fdcfc473be72e52a7d7bb5b23464da8907d28d7c9d053e73f1fc2d9d9` |

新文件去掉签名就是 `../sd-speed-1` 核对过的那一份（`b8806510a7ac61fa0053d6b0f713cd53edd8178c33c96e1a3950fb44fe7764bd`）。签名的做法和旧的一样：只管这一次的本地证书，私钥不保存，证书不进任何证书库，只有测试签名模式才认。

写完后真正卸载，再只读挂上，逐字节读回相同；注册表没有变，旁边 4,030 个文件没有变。回执 `triad-r7/2026-12-27T195740+0800-card-sd-speed-1.json`（`c1056e49e1f42853d3f80f58e8cde693414878e0dc4ddb2f21af87972767edf5`）。

设备管理器里还是旧的版本号，这是正常的。

## 2. 旧驱动的备份

- 电脑上：`build/windows-triad-r7/card-sd-1/before/`，驱动、INF、CAT 三个文件。写卡前从卡上读出，和早先留的那份（`build/windows-triad-r7/sd-reset-fix-1/card/`）逐字节相同。
- 卡上：Windows 的驱动库里那份旧驱动没有动。

## 3. 在平板上怎么试

一次只变一样，每次之后都从开始菜单正常关机。

1. **第一次启动，什么都不改。** 能进桌面、用起来和以前一样，就算通过。
2. **打开提速**：此电脑 → C 盘 → `MochaSd`，双击 `SPEED-1`。窗口变绿、写着 `DONE` 就是改好了，从开始菜单重启后生效。用一阵没问题，再依次试 `SPEED-2`、`SPEED-3`，每一档都单独重启一次。
   - 窗口变黄：跳档了，没有改，要先试上一档。
   - 窗口变红：没有改成，按住文件，选“以管理员身份运行”。

   这四个文件 2026-12-27 20:05 放进卡里（机主说“加上”），回执 `triad-r7/2026-12-27T200506+0800-card-sd-speed-1-switch.json`（`ead16a23f0737b66b6d8db71ce171435be71ac5b238349b56779eb14306f9a6b`）。内容都是 `SPEED.cmd`，按文件名末尾的数字设档位；在电脑上用 Wine 试过【离线】，没有在 Windows 里试过。

   不用脚本的话，用管理员身份打开命令提示符，输入：

```bat
reg add HKLM\SYSTEM\CurrentControlSet\Services\mochasd3 /v Speed /t REG_DWORD /d 1 /f
```

3. 卡插回电脑后，读出真实的速度和有没有降档（只读）：

```bash
python3 -B triad-r7/sd-card-1/card.py results --device /dev/sdX
```

开机本来就一次约 1 分钟、一次 2 分多钟地交替，比较快慢时要拿慢的比慢的、快的比快的。

**Windows 能进，但打开提速后不对劲**：双击 `SPEED-0`，重启。

## 4. 退回旧驱动

卡插到电脑上。上次是从开始菜单正常关机的，或者 Windows 根本没启动起来（刚开始就报错）：

```bash
python3 -B triad-r7/sd-card-1/card.py restore --device /dev/sdX --owner-said-restore
```

如果提示“Windows was not shut down completely”，说明 Windows 是被强制关掉的，用这一条：

```bash
python3 -B triad-r7/sd-card-1/card.py restore --device /dev/sdX --owner-said-restore --after-forced-off
```

退回只换这一个文件，不碰注册表。`Speed` 留在注册表里也没有关系，旧驱动不认识它。这两条在电脑上用临时文件夹试过，没有在卡上试过。

## 5. 文件

`sign.py` 和 `sign-receipt.json` 管签名，`card.py` 管写卡、退回和读结果。`look` 和 `check` 只读。`SPEED.cmd` 是换档脚本，`switch.py` 把它放进卡里，`switch.py remove` 拿掉。

```bash
python3 -B triad-r7/sd-card-1/sign.py --verify
```
