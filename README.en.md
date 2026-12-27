<div align="center">

# Mocha-UEFI

**Windows 10 on the first Xiaomi Mi Pad, a tablet from 2014**

[![Build](../../actions/workflows/build.yml/badge.svg)](../../actions/workflows/build.yml)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
![Status](https://img.shields.io/badge/status-unfinished-orange)

[简体中文](README.md) | English

</div>

The Mi Pad 1 (code name mocha) has an NVIDIA Tegra K1, a 32-bit ARM chip, and shipped with Android only.
This project adds UEFI firmware and a set of Windows drivers, so that it can start desktop Windows 10 from a memory card. Android keeps working.

> [!WARNING]
> **This is unfinished and has run on one tablet only, the author's.** Some parts are missing, and Windows may crash. Do not rely on it, and do not try it on the only tablet you have.

Most documents in this repository are in Chinese.

## What works

As of 27 December 2026. ✅ and 🚧 were seen on the real tablet.

| | Part | Notes |
| :-: | --- | --- |
| ✅ | CPU and memory | All four cores at 1.02 GHz; 1.94 GB of memory |
| ✅ | Screen | 1536 × 2048, resolution can be changed |
| ✅ | Touch and buttons | Touch screen, volume, power, the three touch keys and their lights |
| ✅ | Sound | Both speakers |
| ✅ | Battery level | Shown by Windows |
| ✅ | Memory card | Windows runs from it |
| 🚧 | Wi-Fi | Works, but only when the firmware is started from a computer; a rare crash was fixed recently and is being watched |
| 🚧 | GPU | Test programs draw with Direct3D 11; the desktop and ordinary programs are not accelerated yet |
| 🚧 | Internal storage | Read only |
| 🚧 | x86 programs | Through [x86run](x86run), written for this project; opens some programs, with stutter and crashes |
| 🧪 | CPU frequency scaling, USB host, faster charging | Written, never tried on the tablet |
| ❌ | Camera, Bluetooth | No drivers |

✅ works　🚧 works in part　🧪 not tried on the tablet　❌ missing

## How it starts

```mermaid
flowchart LR
    A["Power on"] --> B{"Boot menu"}
    B -->|"no key for 5 s"| C["Android"]
    B -->|"Windows"| D["UEFI firmware"]
    P["Computer: fastboot boot"] -->|"one time"| D
    D --> E["Wake all four cores"]
    E --> F["Windows on the memory card"]
    F --> G["Drivers of this project"]
```

The firmware is based on [U-Boot](https://www.u-boot.org/) and runs after Xiaomi's own boot loader. It can be started once with `fastboot boot`, which changes nothing on the tablet, or be flashed to the boot partition together with a menu.

## Download

The [release page](https://github.com/H2Omeow/Mocha-UEFI/releases) has the **flash tool** for Windows (10 version 1703 or later, 64-bit) and Linux. It writes a prepared system package to a memory card and reads every file back.

> [!IMPORTANT]
> **The tool alone does not give you Windows.** Two more things are needed. They contain other people's files and cannot be published here:
>
> - the **system package**, with Microsoft's Windows and firmware from NVIDIA and Broadcom;
> - the **firmware with the boot menu**, with Xiaomi's Android kernel.
>
> For now this repository is for people who want to read the source and join in, not a ready-made installer.

The tool **erases the whole card**.

## Build

GitHub builds every push; the results are on the [Actions](../../actions) page.

| Part | Command |
| --- | --- |
| Flash tool for Windows | `flash-tool\windows\build.cmd` (uses the compiler that comes with Windows) |
| Base UEFI firmware | `make -j4 mocha` (packages: see the [workflow](.github/workflows/build.yml)) |
| Programs for the tablet | `python3 github/ci/programs.py out` (clang-18, lld-18, llvm-18) |

The latest firmware and the Windows drivers **cannot be built from this repository alone**. Their scripts need Microsoft's driver kit, vendor firmware and files from the author's computer.

## Source

| Folder | Contents |
| --- | --- |
| [`flash-tool/`](flash-tool) | Flash tool |
| [`patches/`](patches) and the top folder | Base UEFI firmware |
| [`triad-r7/`](triad-r7) | Every later step, one folder each |
| [`wifi/`](wifi) [`wifi-ndis/`](wifi-ndis) [`touch/`](touch) [`audio-windows/`](audio-windows) | First parts of the Wi-Fi, touch and sound drivers |
| [`control-center/`](control-center) | Device manager for the tablet |
| [`x86run/`](x86run) | Runs x86 programs on ARM32 Windows |

To find a driver, start with [docs/SOURCES.md](docs/SOURCES.md) (Chinese, but the table is easy to follow).

## Contributing

Issues and pull requests are welcome, in Chinese or English. Help is needed most with GPU acceleration for the desktop, Wi-Fi signal and stability, and the camera and Bluetooth.
Please do not ask for or share Windows images. Remove serial numbers, network names and account names from logs before posting them.

## License

[MIT](LICENSE). Files that say GPL-2.0 at the top are under GPL-2.0; they are based on U-Boot and Linux.
Not affiliated with Xiaomi, Microsoft or NVIDIA. Use at your own risk.
