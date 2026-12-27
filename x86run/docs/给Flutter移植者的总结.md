# x86run 技术总结（给 Dart/Flutter 移植者）

系统：Windows 10 ARM32 15035。除标【真机】的，都只在 QEMU 虚拟机测过。

1. **指令集**：只生成 Thumb-2（含 NEON）。系统函数入口都是 Thumb，微软文档也只允许 Thumb-2。普通 ARM 指令**没测过**，不能说稳定。据我所知 Dart 的 ARM32 后端输出普通 ARM 指令，请先单独试长循环、被中断、抛异常。
2. **范围**：只支持 32 位 x86，不支持 x64。酷狗、MultiMC（Qt 5）、CreateBlocksLauncher（.NET 8）能到主界面，扫雷能玩。出声、联网、多核没测。
3. **可执行内存**：`VirtualAlloc` 保留 64 MB 可读写执行区，每次提交 256 KB，系统没拦。攒最多 24 块代码，调一次 `FlushInstructionCache` 再启用。改跳转只改数据字，不用刷。
4. **异常和展开**：向量化异常处理先接手，改 PC（带 Thumb 位）跳回汇编入口。动态代码没登记展开信息，`RtlAddFunctionTable` 没测；调系统函数经静态汇编桩，由 `.seh_*` 描述栈帧。
5. **显卡**：只试过 D3D9 读适配器信息（软件渲染）；D3D11、ANGLE 没测，系统没有 OpenGL。平板显卡内核驱动自测通过【真机】，缺用户态部分，D3D 没有硬件加速。**声音**【真机】：只有左扬声器响，杂音重，已搁置。
6. **工具链**：clang/LLD 18.1.3，`armv7-pc-windows-msvc -mthumb`，不用 CRT 和 SDK。
7. **坑**：`.seh_*` 要和序言指令长度逐条对应；ARM 内存序弱，x86 线程只好固定在一个核心；酷狗“最近播放”弹空白窗，原因不明。
8. **源码**：`x86run/src/jit/`、`x86run/src/win/run.c`、`entry.S`、`x86run/build.py`、`triad-r7/gpu-windows-driver/`、`triad-r7/audio-start/`
