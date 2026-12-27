# GK20A 命令队列：已核对字节，尚未提交给 GPU

Windows 15035 的最近一次[真机记录](<../2026-12-05-passive-state-origin-gpu.json#L21>)只有一个 `ACPI\MOCH0016` 设备，Code 28，没有驱动、服务或已分配资源，未测试绘制。本验证只在宿主普通内存中运行，不是显示驱动，不生成上板镜像，也不需要重跑现场菜单。

## 两个不同的问题

- [暂存私有条目](<gpfifo.c#L45>)把每段命令的 GPU 虚拟地址和字数写成一个 8 字节的小端条目。整批检查通过才改动影子队列，返回下一写入位置和剩余槽数；任一条无效，队列、输出计划均不变。它不读取硬件游标，不修改传入的游标，也不通知 GPU。
- [判断能否接收用户提交](<gpfifo.c#L34>)回答另一个问题。环形队列一直空出一槽区分空与满；[固定版 Linux 的通用提交路径](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/gpu/nvgpu/gk20a/channel_gk20a.c#L1456-L1514)在此基础上还要求容得下用户条数加两项同步开销。单独的私有等待空闲（WFI）条目只需要一个可用槽。于是当前只剩两个可用槽时，能暂存一项私有命令，却不能接收含一项用户命令的提交。容量判断不预订空间，也不验证用户命令内容。
- [回绕实例](<receipt.json#L72>)：8 槽队列，读位置 4、写位置 6，三项写入槽 6、7、0；下一写位置是 1，还剩 2 个可用槽。即使第二或第三项错误，也不会留下半批条目。

## 字段、分配与映射

[硬件条目](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/gpu/nvgpu/gk20a/hw_pbdma_gk20a.h#L57-L68)能表示 40 位地址及 21 位 DWORD 数。[这版 Linux 的私有记录](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/gpu/nvgpu/gk20a/mm_gk20a.h#L201-L221)只有 16 位字数；实际 WFI 产生 6 个字。通道地址空间是 35 位；供私有队列使用的 4 KiB 页分配器只取低半部，并跳过最初的 128 MiB。见[通道地址范围](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/gpu/nvgpu/gk20a/mm_gk20a.c#L2168-L2237)。

因此[暂存接口](<gpfifo.h#L20>)只接受按 4 字节对齐、整段落在 `[0x08000000, 1 << 34)`、长度 1 至 65,535 个字的输入。这些是本实现主动检查的**必要条件**。65,535 只测字段上界，不是可分配的命令：上游[私有缓冲区分配器](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/gpu/nvgpu/gk20a/channel_gk20a.c#L965-L985)还受队列容量、尾部回绕和空余量限制。落在范围内亦不证明此 Windows 通道拥有对应映射。

## 复验证据

| 比较对象 | 结果 |
| --- | --- |
| 宿主 GCC 与 Cortex-A15 ARMNT Thumb | 两次干净构建的 ARMNT 对象及测试 PE 相同；每种架构 2,621 组暂存、4,690 组接收判断。逐字节比对含保护区的整个输出页，检查输入不变。[行为记录](<receipt.json#L2>) |
| 固定版 MiPadLinux 原写入函数 | [8 个完整 Git 对象、SHA-256 与 9 段原文](<source-proof.json#L2>)经核实。对相同输入，11,639 个条目字节、11,639 次游标更新、2,554 次空槽数对照一致。原函数的 BAR1 与同步回调用普通内存替代，不证明硬件可见性或完成。[源码对照](<reference.py#L71>) |
| 独立的 Smoke 社区恢复内核 | [固定散列的 A32 提交函数片段](<recovery.py#L26>)对 4,680 组正常输入给出相同的判断：总容量不可能 1,016 组、当前余量不足 2,084 组、能接收 1,580 组。前置、后置两个私有写入路径各 32 组也匹配。没有启动该内核；它不是小米原厂内核，也不是 Windows。 |

从项目根目录运行，临时编译产物不会放入启动镜像：

```sh
/usr/bin/python3 -B triad-r7/gpu-gpfifo/check.py --verify
/usr/bin/python3 -B triad-r7/gpu-gpfifo/check.py --verify --sources "$MOCHA_KERNEL_TREE"
```

第一条使用保留的源码片段、固定清单及本机已有的[恢复内核输入](<../cpu-os-owner/README.md>)；它不会重新验证上游全文件。第二条另需将 `MOCHA_KERNEL_TREE` 指向含八个完整固定源文件的目录，再逐文件、逐片段比对并核对[完整源码记录](<source-proof.json>)。两种模式均已复跑通过。

[Windows 物理提交范围的后续核验](<../gpu-submit-span/README.md>)用已有独立通道映射换算字节区间，并把结果交给同一个私有条目暂存函数。映射不存在或已过期时，不从物理地址猜测 GPU 地址。

## 真机还缺什么

现场的 `ACPI\MOCH0016` 仍缺管理 GPU 电源、时钟、复位的 Windows 板级驱动，以及能配套加载的 ARM32 内核显示驱动和用户态 Direct3D 驱动。[两份 15035 驱动仓库及板级接口核查](<../gpu-target-providers/README.md>)

复核供应商原文时，NVIDIA 的 TK1 发布明确面向 Jetson TK1 和 Linux 3.10.40。另一份提及小米平板的开发包提供 Android SDK/NDK。Toradex 在 NVIDIA 论坛介绍的 Windows 10 IoT Core 演示使用的是 Tegra 3。[NVIDIA Linux 发布](https://developer.nvidia.com/embedded/linux-tegra-rel-21) · [NVIDIA Android 开发包](https://developer.nvidia.com/content/tegra-android-development-pack-3_0r2-released-start-developing-nvidia-shield-tablet-now) · [Toradex 的平台说明](https://forums.developer.nvidia.com/t/way-that-install-windows-10-in-jetson-tk1/44539/3)

12 月 5 日，Microsoft Update Catalog 对 `ACPI\MOCH0016`、`GK20A`、`Tegra124`、`Tegra K1` 和 `Tegra` 均明确返回零项。同次用 `NVIDIA` 得到超过 1,000 个匹配，`KB4474419` 得到 9 项。本次检索范围限于这些公开目录词条，历史 OEM 板级支持包仍待取得。[板载硬件 ID](https://www.catalog.update.microsoft.com/Search.aspx?q=ACPI%5CMOCH0016) · [GK20A](https://www.catalog.update.microsoft.com/Search.aspx?q=GK20A) · [Tegra K1](https://www.catalog.update.microsoft.com/Search.aspx?q=Tegra%20K1) · [NVIDIA 对照](https://www.catalog.update.microsoft.com/Search.aspx?q=NVIDIA) · [KB 对照](https://www.catalog.update.microsoft.com/Search.aspx?q=KB4474419)

真正有用的下一项输入是注明 Tegra124、NT ARM32、适用板型及系统版本的成套驱动清单和板级依赖。能启动后，仍须在独立 RAM 环境把绘制适配器的 LUID [归属到同一个板载 PnP 设备](<../gpu-identity/README.md>)，用它实际绘制并读回预期像素。软件渲染、另一块 NVIDIA 适配器、被识别的 ACPI 节点或本页的测试通过，都不满足该条件。
