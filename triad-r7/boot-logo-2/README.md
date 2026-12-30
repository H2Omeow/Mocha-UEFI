# boot-logo-2：只有启动 Windows 才显示 Windows LOGO

**状态（2026-12-30）：在平板上通过一次【真机】：00:53 临时启动，用户：“都正常，进桌面了”（`../2026-12-30a-ap-desk4-logo-2-field.json`）。“别的系统看不到 LOGO”只有模拟结果【离线】。没有刷写。公开的固件从 2026-12-30 起是 `../touch-any-1`，这个改动也在里面。**

用户，2026-12-30：“我希望他识别是Windows启动才显示LOGO，而不是写死进去,不是Windows就不能显示该LOGO”。

## 1. 原来错在哪里

固件启动卡上的 `\EFI\BOOT\BOOTARM.EFI` 之前，不管它是什么系统，都做三件事：

1. 把固件里存着的 Windows LOGO 画到屏幕上；
2. 把同一张图登记进 ACPI 的 `BGRT` 表。Linux 等系统会读这张表，把图当成“厂商 LOGO”再画出来；
3. 把文字输出改到串口，所以别的引导程序（例如 GRUB）的文字在屏幕上看不见。

源码是 `../../build/mocha15035-storage/pio-1m/boot-logo/boot_logo.c`。它是 2026-11-26 加的，因为 Windows 自己在这台平板上只显示转圈，不显示 LOGO。

## 2. 现在怎样做

固件先看刚装进内存的程序的版本信息。两条都对，才算 Windows：

| 名称 | 值 |
|---|---|
| `CompanyName` | `Microsoft Corporation` |
| `InternalName` | `bootmgr.exe` |

| 启动的是 | 屏幕 | `BGRT` 表 | 文字输出 |
|---|---|---|---|
| Windows | LOGO | 有 | 串口，和以前一样 |
| 其他系统 | 清空，不画 | 没有，设备表一个字节都不改 | 留在屏幕上 |

LOGO 改成用几行代码画（四块斜边色块），固件里不再存从 Windows 取出来的那张图片。和原图相比，只有斜边上一圈像素的深浅不同，最多差 58（满分 255），不到四分之一个像素。

## 3. 检查了什么【离线】

`build.py` 以公开版固件 `../wifi-desk4` 为底，只换 `boot_logo.o` 这一个部件，再把链接好的代码放进处理器模拟器里跑。数字都在 `receipt.json`。

- 不换部件重做一遍，和 `../wifi-desk4` 的固件逐字节相同。
- 换了以后，部件以外的每个字都相同，或者只是地址跟着搬了家；另有三个字是固件长度。
- 15035 的两个 `bootmgr`（`efi/boot/bootarm.efi`、`bootmgr.efi`）：有 LOGO，表里的图和屏幕上的一样，各张表的校验和正确。
- 其他程序，包括微软自己的 `cdboot.efi`、只对一条的、字符串只在代码里的、64 位的：都没有 LOGO，也没有表。
- 故意弄坏的程序头和版本信息：不当成 Windows，也不会读到程序外面去。
- 内存不够等服务失败：照常启动，只是没有 LOGO，不会留下一半。
- 故意改错代码九处，检查全都发现了。

```bash
python3 -B triad-r7/boot-logo-2/build.py --verify
```

## 4. 镜像和平板测试

镜像：`../../build/windows-triad-r7/tf-ap-desk4-logo-2/mocha-tf-ap-desk4-logo-2.img`，1,095,680 字节，`53ebbead68fe5ef6197d1194dc3ad73b7228f342832655eeb4c71cf71150354f`。头和设备树与公开版（`d12bf10d…`）相同，只有长度不同；从镜像里读回的代码又跑了一遍第 3 节的全部启动。微软原图的 55 种像素行，旧镜像里全有，新镜像里一行都没有。

```bash
python3 -B triad-r7/boot-logo-2/pack.py --verify
```

```bash
python3 -B triad-r7/boot-logo-2/fieldboot.py --check
```

临时启动一次，不刷写。每次测试都要用户先说“可以开始本次测试”。

- **通过**：Windows LOGO 和以前一样（天蓝色、居中，下面有转圈），然后进桌面。
- **不通过**：LOGO 的位置是黑的或者留着我们自己的文字；或者进不了 Windows。
- 卡上没有别的系统，所以“别的系统看不到 LOGO”这一半只有模拟结果。

## 5. 管不到的情况

- 先启动别的引导程序（例如 GRUB），再由它启动 Windows：固件不画 LOGO。
- 先启动 Windows 的 `bootmgr`，再从它的菜单进别的系统：那个系统还是会在表里看到 LOGO。
- 别的程序如果带着一模一样的两条版本信息，会被当成 Windows。

## 6. 还没做的

- 有条件的话，在平板上启动一次别的系统。
- 2026-12-30 `刷机包/` 和公开仓库的 `flash-tool/made/boot.img` 已换成 `../touch-any-1` 的固件，它以这一份为底。旧的公开固件里存着微软的 LOGO 图片，新的没有；发布页面上的 `v0.2.0` 里还是旧固件。
- 启动菜单那一版（`../boot-merge-*`）用的是同一个旧部件，下次合并时换成这里的 `boot_logo.c`。
- 处理器采样中断的修复（`../pmu-gsiv-1`）不在这一份里。
