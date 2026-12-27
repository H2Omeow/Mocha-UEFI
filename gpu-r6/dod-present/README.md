# Mocha R6：竖屏显示更新回调（仅开发验证）

已实现一个同步的 ARM32 WDDM 显示更新回调。在 1536×2048、32 位像素的两份**普通内存**图像上，它处理屏内移动和脏矩形重绘。63 个回放场景符合预期：16 个接受，47 个拒绝。它没有可供 Windows 加载的驱动入口，不会接管 BasicDisplay、写显存或驱动 GK20A。平板用户仍使用[原桌面只读检查](<../../windows-desktop/CPU-GPU-15035-R6.md>)，不用安装此模块。

## 实现与输入

- [固定版面板时序](<../board/references/kernel/arch/arm/boot/dts/panel-s-wqxga-7-9-x6.dtsi#L65>)给出 1536×2048；[Mocha 板级配置](<../board/references/kernel/arch/arm/boot/dts/tegra124-mocha.dts#L47>)指定 32 bpp。[构建脚本](<build.py>)核对两份文件与 MiPadLinux 提交 `8e2ed51f321777d3e1f21d9d72effaa9420ddd4e` 的 Git blob。此处使用相同顺序的 4 字节像素，只做原样复制，不从位深推断真实帧缓冲地址、格式或所有权。
- [回调](<present.c>)使用 17763 WDK 中公开的 [DXGKARG_PRESENT_DISPLAYONLY](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/d3dkmddi/ns-d3dkmddi-_dxgkarg_present_displayonly) 和 [DxgkDdiPresentDisplayOnly](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/d3dkmddi/nc-d3dkmddi-dxgkddi_presentdisplayonly) 类型。按列表顺序先完成每个屏内移动，再从源图复制每个脏矩形。移动的源是**当时的目标图**，可以使用上一个移动的结果；区域重叠时不因复制方向而覆盖尚未取走的像素。
- 仅处理源编号 0、原生竖屏、无旋转、4 字节像素和正的 4 字节对齐行距。源图与目标缓冲区独立。调用方须先取得源图、目标图、请求和矩形列表的内存访问权，确认实际容量，并保证从检查到复制结束地址有效、输入不变、目标独占。回调本身只检查指针对齐、算术范围、容量和已知重叠，不会锁定页面、捕获用户指针或验证映射；不能直接传入未经处理的 Windows 指针。一次最多 256 个矩形，总面积最多四帧；所有矩形先检查再执行。拒绝非支持模式不等于 Windows 本身不支持该模式。

## 实测内容

[回放](<replay.py>)从最终 PE 唯一导出的 164 字节 WDDM 1.2 表读取偏移 128 的回调指针，执行 RVA `0x1001` 的 Thumb 代码，不用 Python 代替回调。完整 PE 为 3,584 字节、无入口、无普通或延迟导入；两次干净构建逐字节一致，使用了 49 份按清单核对的 WDK 头文件。仅保留源码和[机器报告](<report.json>)，PE 在临时目录内生成。

| 对照 | 验证方式 |
|---|---|
| 整帧、边界像素、不同源和目标行距 | 源/目标行距分别取 6144/6144 和 6160/6176。逐字节比较整块目标（12,582,912 或 12,648,448 字节），包括行尾填充；源图只读。 |
| 滚屏、重叠与顺序 | 独立 Python 实现逐次快照移动源矩形。包含整屏向下滚动、水平和垂直双向重叠、连续依赖移动和随后重绘，以及确定种子的批量矩形。对照图明确区分倒序移动或先重绘的错误结果。 |
| 拒绝且不改写 | 47 个拒绝场景把目标内存设为只读，覆盖格式、行距、容量、计数、地址别名、末项坐标和工作量超限。尾项错误不会留下已更新的前几项；同值写入也会触发模型错误。 |

首次回放发现编译器把部分移动优化为 NEON 指令；最终构建为 Cortex-A15 Thumb 并显式使用 `-mfpu=none`。回放未启用浮点/NEON 状态，也未模拟图形设备。

## 离线复现

使用工作区已置备的 17763 WDK、clang/LLD 18，以及带 pefile、Unicorn 的宿主 Python。直接从工作区根目录运行：

~~~sh
/usr/bin/python3 -B mocha-uefi/gpu-r6/dod-present/replay.py
~~~

默认重新构建、执行并同报告逐字节核对，不覆盖报告。全程不需要 Windows、两台旧 AV 虚拟机、原卡或平板。

**到实机还差什么：** 需要在 15035 上验证注册和设备生命周期，协商出有效的 VidPN 模式，并从 Windows 正规取得、映射和归还扫描输出对象；不得把任意 RAM 或旧 GOP 地址当作 Windows 帧缓冲。这条回调是 CPU 的像素复制，不启动图形引擎。GK20A 的 ACPI 设备、资源、电源/DMA 所有权、KMD/UMD 及真机绘图属于[另一条证据链](<../board/README.md>)。另见[两种公开注册函数的链接核验](<../wddm-link/README.md>)。
