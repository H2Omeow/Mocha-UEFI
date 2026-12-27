# Mocha R6：检查 Windows 启动显示描述（开发验证）

**本模块不启动显示设备。** 它用 WDDM 的实际 ARM32 回调类型，从模拟的 Windows 接口接收一份启动画面描述，区分“接口返回成功”“描述可用”和“设备可接管”。本轮只验证前两层。成品没有驱动入口、安装包或映射显存的代码，不要在平板上安装或替换 BasicDisplay。原卡用户使用[桌面检查](<../../windows-desktop/CPU-GPU-15035-R6.md>)即可。

## 验证结果

[逐例报告](<report.json>)共 **50 个用例：46 次 Start、4 次 StopRelease**。模拟系统的 Acquire 被调用 29 次；记录了 8 个格式和地址范围符合约束的描述。所有 Start 均未报设备启动成功，所有 StopRelease 均拒绝声称已归还显示。两次干净构建逐字节一致，临时生成的 ARMNT PE 为 2,560 字节，SHA-256 为 `44fac7318a66f23038ecc3d19cbd21286178ab6f7f0f382f7a855c9aff12f84b`。未访问原卡、面板或真实 GPU。

- [启动与停止回调](<post.c>)使用 17763 WDK 的 WDDM 1.2 表；[构建器](<../dod-present/build.py>)校验实际用到的 49 份头文件。[回放](<replay.py>)从成品只读表偏移 8 和 132 分发两个回调，偏移 112 是操作系统接口中的 Acquire。除这个模拟函数外不提供其他系统回调；检查栈、非易失寄存器、上下文和输出区边界。物理地址只是测试数据。
- 成功描述限定为固定板源的 1536×2048 竖屏和两种独立的 32 位颜色格式（X8R8G8B8、A8R8G8B8）。行距以**字节**计；末个可见像素所需跨度是 `(height - 1) * pitch + width * 4`，不能拿它证明这些页都分配给驱动。允许夹有行尾填充，也允许启动时未初始化的目标 ID 和为零的 ACPI ID。正地址、对齐、行距上限 65,536 等是此模块的保守条件，不是对所有 Windows 显示设备的规定。
- 接口本身报成功但宽度为零，表示没有可用的启动显示描述。回放覆盖了先成功记录、再收到零宽度或接口失败，确认旧地址不会留在有效上下文。还测试了短接口表、缺少函数、错格式、错行距和 64 位末地址溢出。即使记录了完整描述，也只保留字段，两个设备计数均不宣称可用；不返回屏幕仍连接或可见的结果。

公开接口：[DxgkCbAcquirePostDisplayOwnership](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/dispmprt/nc-dispmprt-dxgkcb_acquire_post_display_ownership)、[DXGK_DISPLAY_INFORMATION](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/d3dkmdt/ns-d3dkmdt-_dxgk_display_information)、[DxgkDdiStopDeviceAndReleasePostDisplayOwnership](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/dispmprt/nc-dispmprt-dxgkddi_stop_device_and_release_post_display_ownership)。停止归还还要求保持目标接通、可见及正确的线性显示模式；复制上次收到的描述不能代替这些操作。

## 复现与实机前提

在已置备工具的主机工作区根目录执行，默认只与已记录的报告比较：

~~~sh
/usr/bin/python3 -B mocha-uefi/gpu-r6/dod-post/replay.py
~~~

本模块不为[普通内存中的呈现回调](<../dod-present/README.md>)提供显存指针。要在 15035 真机接管扫描输出，还需验证驱动注册和启动、活动的 VidPN 目标、合法资源及每一段内存的访问权，以及能否保持模式并归还；不能从固件里的旧 GOP 描述或桌面分辨率推出这些条件。GK20A 枚举与硬件绘图仍需[单独验证](<../board/README.md>)。
