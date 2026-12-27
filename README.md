<div align="center">

# Mocha-UEFI

**让 2014 年的小米平板 1 运行 Windows 10**

[![构建](../../actions/workflows/build.yml/badge.svg)](../../actions/workflows/build.yml)
[![许可证](https://img.shields.io/badge/许可证-MIT-blue)](LICENSE)
![状态](https://img.shields.io/badge/状态-半成品-orange)

简体中文 | [English](README.en.md)

</div>

小米平板 1（代号 mocha）用的是 NVIDIA Tegra K1，一颗 32 位的 ARM 处理器，出厂只有安卓。
这个项目给它写了 UEFI 固件和一套 Windows 驱动，让它能从内存卡启动 Windows 10 桌面版，原来的安卓照常能用。

> [!WARNING]
> **这是半成品，只在作者自己的一台平板上试过。** 有些功能还没做完，用着可能会蓝屏。请不要拿它当日常系统，也不要用在唯一的一台平板上。

**目录**：[能做什么](#能做什么) · [怎么启动的](#怎么启动的) · [下载和使用](#下载和使用) · [自己编译](#自己编译) · [源码在哪](#源码在哪) · [常见问题](#常见问题) · [参与](#参与)

## 能做什么

更新于 2026 年 12 月 27 日。✅ 和 🚧 都是在真机上看到的结果。

| | 功能 | 说明 |
| :-: | --- | --- |
| ✅ | 处理器和内存 | 四个核心都能用，1.02 GHz；内存 1.94 GB |
| ✅ | 屏幕 | 1536 × 2048，可以换分辨率 |
| ✅ | 触摸和按键 | 触摸屏、音量键、电源键、三个触摸键和它们的背光 |
| ✅ | 声音 | 左右喇叭都响 |
| ✅ | 电量 | Windows 里能看到 |
| ✅ | 内存卡 | 系统就装在上面 |
| 🚧 | Wi-Fi | 能上网。目前要从电脑启动固件才有；偶尔蓝屏的问题刚修过，还在观察 |
| 🚧 | 显卡 | 测试程序能用 Direct3D 11 画图；桌面和普通程序还没有加速 |
| 🚧 | 平板的内部存储 | 只能读，不能写 |
| 🚧 | 运行 x86 程序 | 靠自己写的 [x86run](x86run)，能打开一部分，会卡，也会崩溃 |
| 🧪 | 自动调频、USB 接设备、更快的充电 | 代码写好了，还没在平板上试过 |
| ❌ | 相机、蓝牙 | 还没有驱动 |

✅ 能用　🚧 能用一部分　🧪 没在真机上试过　❌ 没有

## 怎么启动的

```mermaid
flowchart LR
    A["平板开机"] --> B{"启动菜单"}
    B -->|"5 秒不按键"| C["安卓"]
    B -->|"选 Windows"| D["UEFI 固件"]
    P["电脑 fastboot boot"] -->|"临时启动"| D
    D --> E["叫醒四个核心"]
    E --> F["内存卡上的 Windows"]
    F --> G["本项目的驱动"]
```

1. **固件**由 [U-Boot](https://www.u-boot.org/) 改成。它接在小米原来的引导程序后面运行，叫醒其余核心，再用 ACPI 表告诉 Windows 这台平板有哪些硬件。
2. **Windows** 整个装在内存卡上，不占用平板自己的存储。
3. **驱动**负责屏幕、触摸、声音、无线等硬件。这台平板从来没有过 Windows 驱动，都要自己写。

启动固件有两种办法：用电脑执行 `fastboot boot` 临时启动一次，不改动平板；或者把带菜单的固件刷进启动分区，以后不用电脑。

## 下载和使用

到 [发布页面](https://github.com/H2Omeow/Mocha-UEFI/releases) 下载**刷系统工具**。它把做好的系统包写进内存卡，写完再逐个文件读回来核对。

![刷系统工具的界面](docs/images/flash-tool.png)

| 你的电脑 | 下载 | 打开 |
| --- | --- | --- |
| Windows 10（1703）或更新，64 位 | `mocha-flash-tool-windows.zip` | 解压，双击“刷系统.exe” |
| Ubuntu 24.04 或类似的 Linux | `mocha-flash-tool-linux.zip` | 解压，运行“刷系统” |

> [!IMPORTANT]
> **只下载这个工具，还装不了 Windows。** 另外还需要两样东西，它们含有别人的文件，不能放在这里：
>
> - **系统包**：里面是微软的 Windows，以及 NVIDIA 和 Broadcom 的固件。
> - **带启动菜单的固件**：里面有小米的安卓内核。
>
> 所以目前这个仓库主要适合想看源码、一起研究的人，还不是拿来就能装的成品。

刷卡会**清空整张内存卡**，请先备份。卡至少要 16 GB，建议 64 GB。

## 自己编译

不想自己装环境的话，每次提交后 GitHub 都会自动编译，成品在 [Actions](../../actions) 页面下载。

<details>
<summary><b>刷系统工具</b></summary>

Windows 版用系统自带的编译器，什么都不用装：

```bat
flash-tool\windows\build.cmd
```

Linux 版是 Python 写的，不用编译。装好这些就能运行 `flash-tool/刷系统`：

```bash
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 ntfs-3g wimtools pkexec
```

</details>

<details>
<summary><b>基础版 UEFI 固件</b></summary>

这是最早的版本，能启动到 UEFI。四核、无线、启动菜单等是后来加的，见下面的说明。

```bash
sudo apt install build-essential bc bison flex swig curl gcc-arm-linux-gnueabihf device-tree-compiler python3-dev python3-setuptools python3-pyelftools libssl-dev libgnutls28-dev uuid-dev
make -j4 mocha
```

成品是 `build/mocha/u-boot-dtb.bin`。临时启动的方法见[早期记录](docs/EARLY-NOTES.md)。

</details>

<details>
<summary><b>平板上的软件（设备管理、x86run）</b></summary>

```bash
sudo apt install clang-18 lld-18 llvm-18
python3 github/ci/programs.py out
```

</details>

**现在还不能照着编译的**：最新的固件和 Windows 驱动。它们的脚本要用微软的驱动开发包、厂商固件和作者电脑上的中间文件，这些不在仓库里。源码都在，可以看，可以借用。

## 源码在哪

| 目录 | 内容 |
| --- | --- |
| [`flash-tool/`](flash-tool) | 刷系统工具 |
| [`patches/`](patches) 和根目录 | 基础版 UEFI 固件 |
| [`triad-r7/`](triad-r7) | 后来的每一步改进，一步一个目录，各有说明 |
| [`wifi/`](wifi) [`wifi-ndis/`](wifi-ndis) [`touch/`](touch) [`audio-windows/`](audio-windows) | 无线、触摸、声卡驱动最早的部分 |
| [`control-center/`](control-center) | 平板上的设备管理软件 |
| [`x86run/`](x86run) | 在 ARM32 版 Windows 上运行 x86 程序 |
| [`zh-cn/`](zh-cn) | 制作中文界面的脚本 |
| [`docs/`](docs) | 文档 |

`triad-r7/` 里有几百个目录，不要从头翻。**想找某个驱动，看 [docs/SOURCES.md](docs/SOURCES.md)**，里面写了每个驱动从哪里看起。

### 主要硬件

| 部件 | 型号 |
| --- | --- |
| 处理器 | NVIDIA Tegra K1（T124），四核 Cortex-A15 |
| 显卡 | GK20A（Kepler） |
| 触摸 | Atmel maXTouch 1664T |
| 无线 | Broadcom BCM4354（SDIO） |
| 声音 | RT5671，两个 TFA9890 功放 |
| 电源、充电、电量 | TPS65913、BQ24192、BQ27520 |

## 常见问题

<details>
<summary><b>哪里能下载 Windows？</b></summary>

这里不提供，也请不要在 Issues 里索要或分享。项目用的是 Windows 10 ARM32 的 15035 版，微软没有正式发布过这个桌面版。

</details>

<details>
<summary><b>别的平板能用吗？</b></summary>

不能直接用。引脚、供电、芯片接法都是照小米平板 1 写的，在别的设备上运行可能损坏硬件。
同样用 Tegra K1 的设备可以参考其中的驱动源码。

</details>

<details>
<summary><b>会不会把平板弄坏？</b></summary>

有风险。固件和驱动直接控制供电和时钟。用 `fastboot boot` 临时启动不改动平板的分区，重启就回到安卓；把固件刷进启动分区的风险更大，刷之前一定要备份原来的分区。

</details>

<details>
<summary><b>能装到平板内部存储里吗？</b></summary>

暂时不能。内部存储的驱动现在只能读，刷系统工具里这个选项也是关着的。

</details>

<details>
<summary><b>为什么有些脚本运行就报错？</b></summary>

很多脚本是作者自己用的，会核对特定的文件和那一台平板，缺一样就停下来。源码里的 `YOUR_SERIAL`、`<workspace>`、`<home>`、`<user>` 是占位符，原来是作者设备和电脑上的名字。

</details>

## 参与

欢迎提 Issue 和合并请求。现在最需要帮忙的是：

- 显卡：让桌面和普通程序用上加速
- Wi-Fi：信号偏弱，长时间使用是否稳定
- 相机和蓝牙：还没有人开始做

报告问题时，请写清楚从哪种方式启动、做了什么、看到了什么。蓝屏请拍下整个屏幕。**发日志前先去掉序列号、Wi-Fi 名称和账户名。**

## 致谢

固件基于 [U-Boot](https://www.u-boot.org/)。硬件资料参考了[小米公开的内核源码](https://github.com/MiCode/Xiaomi_Kernel_OpenSource)、Linux 和 nouveau。
显卡部分用到 [Mesa](https://www.mesa3d.org/)，刷系统工具的 Linux 版用到 [wimlib](https://wimlib.net/)，x86run 用到 [Wine](https://www.winehq.org/) 的资料。

## 许可证

[MIT](LICENSE)。文件开头写着 GPL-2.0 的，按 GPL-2.0，它们参考或改自 U-Boot 和 Linux。

本项目与小米、微软、NVIDIA 没有关系。使用的后果由使用者自己承担。
