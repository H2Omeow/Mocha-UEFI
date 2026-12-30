# 源码在哪、什么没有公开

2026-12-27 从作者的电脑整份导出，用的是 [github/export.py](<../github/export.py>)。

## Windows 驱动

| 驱动 | 用处 | 源码 |
| --- | --- | --- |
| MochaAud | 声卡 | [audio-windows](<../audio-windows>)，之后的改动在 [triad-r7/audio-*](<../triad-r7>)，最后一步是 [audio-fifo](<../triad-r7/audio-fifo>) |
| MochaTouchVhf | 触摸屏、按键、电量 | [touch/vhf](<../touch/vhf>)、[keys-2](<../triad-r7/keys-2>)、[battery-1](<../triad-r7/battery-1>) |
| mochawifi、MochaWlan、MochaSdio | 无线 | [wifi](<../wifi>)、[wifi-ndis](<../wifi-ndis>)，之后的改动在 [triad-r7/wifi-*](<../triad-r7>)，最后一步是 [wifi-once](<../triad-r7/wifi-once>) |
| mochasd3 | 内存卡 | [windows-desktop/sdmmc3-driver](<../windows-desktop/sdmmc3-driver>)、[sd-reset-fix](<../triad-r7/sd-reset-fix>)、[sd-speed-1](<../triad-r7/sd-speed-1>)、[sd-once-1](<../triad-r7/sd-once-1>) |
| mochadisp | 换分辨率 | [display-modes-3](<../triad-r7/display-modes-3>) |
| mochagpu | 显卡 | 最新：内核部分 [gpu-windows-driver-10](<../triad-r7/gpu-windows-driver-10>)，Direct3D 部分 [gpu-direct3d](<../triad-r7/gpu-direct3d>)（第十版）。测试：[gpu-speed-2](<../triad-r7/gpu-speed-2>)、[gpu-window-test-3](<../triad-r7/gpu-window-test-3>)。最早的两版：[gpu-windows-driver](<../triad-r7/gpu-windows-driver>)、[gpu-windows-driver-2](<../triad-r7/gpu-windows-driver-2>)；第 3 到第 9 版没有放进来 |
| mochacpu | 处理器温度和频率 | [cpu-dvfs-1](<../triad-r7/cpu-dvfs-1>)；自动调频 [cpu-dvfs-2](<../triad-r7/cpu-dvfs-2>) 还没用过 |
| SdhciEmmc | 内部存储，只能读 | [emmc-3](<../triad-r7/emmc-3>) |
| USB 和 5 V 供电 | OTG | [usb-otg-1](<../triad-r7/usb-otg-1>)，还没用过 |

## 固件

固件是一步步改出来的，每一步一个目录。说明见 [R7-DESK4.md](<../R7-DESK4.md>)。
之后加了无线（[wifi-desk4](<../triad-r7/wifi-desk4>)）和启动菜单（[boot-menu](<../triad-r7/boot-menu>)、[boot-merge-6](<../triad-r7/boot-merge-6>)）。

刷系统工具里的启动固件（[flash-tool/made/boot.img](<../flash-tool/made/boot.img>)）在 wifi-desk4 之后又改了两步：

1. [boot-logo-2](<../triad-r7/boot-logo-2>)：只有启动 Windows 时才显示 Windows LOGO。
2. [touch-any-1](<../triad-r7/touch-any-1>)：三种触摸芯片都会认，认不出也照样启动。

## 没有公开的

- 微软的文件：Windows、驱动开发包、调试符号。
- 厂商固件：NVIDIA 显卡、Broadcom 无线。
- 编译好的驱动和固件镜像，签名用的证书和私钥。
- 作者平板和内存卡的记录（JSON、日志、照片），其中有设备和网络的信息。因此很多脚本的 `--verify` 在这里不能通过。
- 别人源码的副本（Linux、Mesa、QEMU 等）。出处写在各目录的说明里。
- 对小米原厂固件的研究笔记。
- 设备管理软件首页的插图。

## 许可证

除非文件开头另有说明，都是 [MIT](<../LICENSE>)。文件开头写着 `GPL-2.0` 的，按 GPL-2.0，因为它们参考或改自 U-Boot 和 Linux。
