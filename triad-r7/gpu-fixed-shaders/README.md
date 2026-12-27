# 不在平板上编译着色器的 GK20A 绘图检查

**去掉的是测试程序对着色器编译器的依赖，不是 GPU 对驱动的依赖。** 这份独立 ARM32 检查程序使用预编译的顶点和像素着色器，不再加载 D3DCompiler。它仍要通过 DXGI 找到适配器，通过 D3D11 创建设备，并在绘制前后都确认设备属于板上的 GPU。[12 月 5 日真机记录](<../2026-12-05-passive-state-origin-gpu.json#L21>)仍是 Code 28，未启动，也没有渲染结果。

## 两个版本怎样比较

[独立补丁](<fixed.patch>)只换掉着色器的来源和相应的资源释放，不改选卡、提交绘制、读回像素或[两次板卡归属检查](<../gpu-render-interface/README.md#L9>)。主机用同一份 HLSL 源码生成两个 Shader Model 4.0 容器；[编译与独立字节码检查](<bytecode/README.md>)核对了顶点 0、1、2 的位置和像素着色器输出的不透明红色。编译器不需要出现在现场镜像中。

[成对构建](<verify_pair.py#L128>)对每版各链接两次。旧版与先前实测的诊断程序逐字节相同；新版为 14,848 字节，SHA-256 为 `bce19c84afe9a941aa2353c893d8174d8fb0f32626baabaff00f866d7e1412d0`。检查器确认顶点着色器（700 字节）和像素着色器（400 字节）都完整且唯一地位于[只读、不可执行的数据段](<pair.json#L1434>)，创建着色器时传入的指针、长度和字节均匹配。

## 缺少组件时发生什么

| ARM32 离线对照 | 旧版 | 预编译版 |
| --- | --- | --- |
| 两个运行库和编译器都可用，板卡与像素均正确 | 通过 | 通过 |
| [没有编译器](<pair.json#L789>)，或有编译器但没有编译入口 | 返回 2，未绘制 | 返回 0，通过模型的板卡和 16 个像素检查 |
| 没有 DXGI 或 D3D11，或没有相应的设备/工厂创建入口 | 返回 2 | 返回 2 |
| 创建着色器失败、读回失败、像素错误或设备被移除 | 返回 4，不报告成功 | 返回 4，不报告成功 |

[180 次执行](<pair.json#L29>)包括每版 77 个板卡用例，另加 13 组两两对照的运行时条件。在 77 个板卡用例中，旧版尝试加载和查询编译器各 43 次，新版均为 0；两版各有 40 次模型绘制，只有 3 次同时通过设备归属和全部 16 个像素检查。两版各有 68 次成功取得 KMT 句柄，也都对它们各发起一次关闭。着色器被拒、仅清屏的图像、最后一个像素的透明度错误和板卡身份变化都不能算成功。

## 两个绘制库的静态导入

固定版直接调用 `dxgi.dll!CreateDXGIFactory1` 和 `d3d11.dll!D3D11CreateDevice`。静态审计把这两个 ARM32 桌面 DLL 读入内存，逐项检查其普通和延迟导入。其他提供方全部取自下表的现场 WIM。审计按实际导入者解析 API-set，沿 PE 转发查到最终的名称或序号导出。[审计源码](<audit_imports.py>) · [绘制程序的调用清单](<pair.json#L1470>)

| 输入（均为 index 1） | 日期与用途 | WIM SHA-256 |
| --- | --- | --- |
| [Enterprise ARM32 15035 桌面安装镜像](<../../.deps/windows-media/15035-arm32/verification.json#L59>) | 桌面 WIM 索引创建于 2017-02-10 12:31:13 UTC，提供两份 `10.0.15035.0` 绘制库 | `527e6fa915058247ff3e3bf886dc74fff1132044e574a92fcf5b7463fca5b178` |
| [Mocha ARM32 15035 WinRE 现场镜像](<../gpu-inbox-scope/field_compare.json#L65>) | 2026-12-05 真机启动并记录 GPU PnP 的 RAM 镜像，提供现场 System32 与 API-set | `c2e1b28d067d9f5e04259a5951035bbaeed9c6c21790d06a4a5c9769ec4aa07e` |

| 桌面提供方 | 普通导入 | 延迟导入 |
| --- | --- | --- |
| DXGI | 172/172 个槽解析到 Thumb 代码，含 `gdi32.dll!#1004` | 87/90 个槽解析到代码 |
| D3D11 | 217 个 Thumb 代码导出和 1 个数据导出，代码导出包括 DXGI 的 `CreateDXGIFactory2` | 22/34 个槽解析到代码 |

D3D11 导入的 `msvcrt.dll!__mb_cur_max` 是序号 132 的数据导出，RVA `0x700c4` 位于可读写的 `.data` 段。原有解析器对该槽返回 `Not a Thumb code export`，审计单列其导出地址与段属性。两库的 390 个普通导入均有对应导出。余下 15 个延迟槽中，3 个指向现场缺少的 `dcomp.dll`，6 个指向缺少的 `d3dscache.dll`，6 个通过 `ext-ms-mf-pal-l2-1-0.dll` 查不到适用宿主。这些分支是否在离屏绘制时触发仍待实测。[导出解析逻辑](<../../cpu-gpu-check/build.py#L162>)

另对 2026-12-09 扬声器实测 RAM 镜像中的 WIM 做了只读哈希核对，234,755,017 字节，SHA-256 为 `2c1094ebb5de29f41d0a6f1c9472d25c914c5819ba89236897bf7b7aab768100`。本节图形导出统计仅适用于 12 月 5 日的 234,749,947 字节现场 WIM。[12 月 9 日扬声器会话记录](<../2026-12-09-audio-live-1-field.json#L2>)

## 复核与真机前提

从 Mocha 项目根目录运行，下列检查不需要平板或 Windows 虚拟机：

~~~sh
/usr/bin/python3 -B triad-r7/gpu-fixed-shaders/bytecode/generate.py
/usr/bin/python3 -B triad-r7/gpu-fixed-shaders/bytecode/verify.py
/usr/bin/python3 -B triad-r7/gpu-fixed-shaders/verify_pair.py --verify
/usr/bin/python3 -B triad-r7/gpu-fixed-shaders/audit_imports.py
/usr/bin/python3 -B triad-r7/gpu-fixed-shaders/audit_imports.py --slots | sha256sum
~~~

静态导入审计默认输出两库的普通与延迟导入计数。`--slots` 将含每个 IAT 槽、解析路径、未解析原因和提供方哈希的 JSON 写到标准输出。本机 `pefile 2023.2.7` 两次独立运行的逐槽清单 SHA-256 均为 `2689469d6f315aea26944df456fc4723533dbafe08453a3f036444347543fb07`。运行时使用 `/dev/shm` 临时容纳约 224 MiB 的 12 月 5 日 WIM。Windows 实际装载和硬件绘制仍待测。

[完整记录](<pair.json>) SHA-256：`b3b2ed00266e7e59d56ca0e250cf8b2dca6a267d62bb2d40f2dbc381252dd223`。独立重建和回放与记录逐字节吻合。ARM 指令是真实链接程序的指令；Windows 调用、D3D 绘制和像素读回由模型提供，未在 GK20A 上运行着色器。

[12 月 5 日 GPU 会话镜像的文件核对](<../gpu-inbox-scope/README.md#L3>)仍未找到 DXGI 和 D3D11。它们是这份检查直接使用的组件，不代表完整的驱动或运行库清单。下一步先核对板载设备能否由匹配驱动启动并提供真实的渲染接口；补库或通过离线检查都不能消除 Code 28。没有修改启动镜像，现在不需要接设备。
