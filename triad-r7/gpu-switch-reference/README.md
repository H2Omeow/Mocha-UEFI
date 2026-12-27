# Switch WoA 图形驱动：Mocha 可以借哪一层？

**借 Windows 图形接口的分工、通用 Mesa 的 Kepler 路径和实机回读方法，不移植 Switch 的二进制包。** 参照固定在 [tgd3d-vulkan 的 f5327b6f](https://github.com/ruje0504-2/mesa-switch-woa/tree/f5327b6fd6222b4ef9ddec3d9e4d5621a2185047)。下文将作者的 Switch Lite 实测、Mocha 的现场记录和本机离线测量分开。

## 硬件和软件边界

| 层次 | 可借用的部分 | 为什么不能照搬 |
| --- | --- | --- |
| GPU 类选择 | [通用 Gallium/nvc0](https://github.com/ruje0504-2/mesa-switch-woa/blob/f5327b6fd6222b4ef9ddec3d9e4d5621a2185047/src/gallium/drivers/nouveau/nvc0/nvc0_screen.c#L1462-L1488)会在通道支持的图形类中选择，包括 NVEA；[通用 NVK](https://github.com/ruje0504-2/mesa-switch-woa/blob/f5327b6fd6222b4ef9ddec3d9e4d5621a2185047/src/nouveau/vulkan/nvk_physical_device.c#L80-L125)也区分 Kepler 和 Maxwell。两者是不同的用户态实现。 | Mocha 的[芯片选择](<../gpu-upstream/boot0.c#L3-L11>)和[原厂内核类定义](<../gpu-upstream/reference/drivers/gpu/nvgpu/gk20a/gk20a.h#L526-L534>)对应 GK20A：芯片键 0xEA、3D 0xA297、计算 0xA0C0。这是源代码所支持的身份，不是本轮真机读数。通用 NVK 源码也明确不把 Tegra SoC 计入其一致性结果。 |
| Windows 用户态和内核态 | [用户态选择](https://github.com/ruje0504-2/mesa-switch-woa/blob/f5327b6fd6222b4ef9ddec3d9e4d5621a2185047/src/nouveau/vulkan/nvkmd/windows/kmt.c#L11-L20)把 Windows 的 LUID 与内核返回的身份核对；[内核查询](https://github.com/ruje0504-2/mesa-switch-woa/blob/f5327b6fd6222b4ef9ddec3d9e4d5621a2185047/tegra-x1-wddm/windows/query.c#L254-L274)区分“已识别适配器”和“已准备提交”。这个区分值得保留。 | 双方都只接受 GM20B 的 0x12B/0x12E，SM 5.3、3D 0xB197；[用户态设备描述](https://github.com/ruje0504-2/mesa-switch-woa/blob/f5327b6fd6222b4ef9ddec3d9e4d5621a2185047/src/nouveau/vulkan/nvkmd/windows/nvkmd_windows.c#L613-L621)还固定了计算、复制、通道类和拓扑。更换 INF 设备 ID、增加一个匹配分支或重编 DLL 都不会获得 Kepler 驱动。 |
| 分配、提交、完成 | [原生 KMT 后端](https://github.com/ruje0504-2/mesa-switch-woa/blob/f5327b6fd6222b4ef9ddec3d9e4d5621a2185047/src/nouveau/vulkan/nvkmd/windows/kmt_native.c)通过 VidMm 管理内存、GPU 虚拟地址、上下文和同步对象，再交给 KMD。 | Mocha 的[映射持有测试](<../gpu-submit-lifetime/README.md>)只在普通内存中验证寿命；没有真实的驻留、硬件栅栏或完成中断。Switch 的 512 MiB 是该实现的预算，不是给 Mocha 预留内存的依据。 |
| 板级启动 | 可参照从板级供电到命令完成分别验收的方式。 | Mocha 要求自己的供电、时钟、复位、IOMMU/DMA 和 GK20A 固件；参见[板级供电证据](<../gpu-stock-supply/README.md>)及[原厂固件格式](<../../gpu-r6/firmware-format/verified.json>)。不能用 T210/T214 的电源控制、Maxwell 方法或固件替代。Windows NVK 传输层与板级代码的[许可证按文件区分](https://github.com/ruje0504-2/mesa-switch-woa/blob/f5327b6fd6222b4ef9ddec3d9e4d5621a2185047/tegra-x1-wddm/LICENSE.md)。 |

## 15035 上的第一个可重现差异

[Switch 扫描函数](https://github.com/ruje0504-2/mesa-switch-woa/blob/f5327b6fd6222b4ef9ddec3d9e4d5621a2185047/src/nouveau/vulkan/nvkmd/windows/kmt.c#L81-L98)从系统 GDI 动态查找三个名字，缺任意一个就以不支持结束。我们从 SHA-256 固定的 15035 Enterprise ARM32 桌面 WIM（索引 1）直接读取 PE 导出和导入表，未执行 Windows：

- 有 `D3DKMTEnumAdapters`、`D3DKMTEnumAdapters2`、`D3DKMTQueryAdapterInfo`、`D3DKMTCloseAdapter`，没有 `D3DKMTEnumAdapters3`。Enum2 的 Thumb 入口 RVA 为 0x55D1，转入名为 NtGdiDdDDIEnumAdapters2 的 API-set 导入。[测量记录](<comparison.json#L46-L70>)
- Switch 原生 KMT 源文件中 31 个不同的直接 D3DKMT 调用名在目标 GDI 全部有同名导出。这只证明名字存在，不证明参数布局、驱动协商、提交或同步在 15035 可用。[导出明细](<comparison.json#L9-L45>)
- [ARM32 Enum2 选择器](<../gpu-enum2-compat/selector.c#L53-L92>)采用真实的 Enum2 布局，不把带过滤标记的 Enum3 结构强转成旧结构。输入必须是从板卡归属核对获得的完整 LUID；只选择有显示源的唯一匹配项。只渲染、没有显示源的设备可能不符合这个选择规则，不能据此判定 GPU 不存在。选择器不产生 LUID、不注册适配器，也不是可加载驱动。

从 Mocha 项目根目录复查，读取保留的公共源码和本机原始桌面镜像，不需要连接平板：

~~~sh
/usr/bin/python3 -B triad-r7/gpu-switch-reference/check.py --verify
~~~

可用 `--source` 指向同一提交的另一份源码树。[检查器](<check.py#L16-L31>)固定八个 Git blob；没有从 Switch 包加载或运行任何代码。

## 实机验收标准

Switch Lite 不是只靠 Code 0 证明渲染：作者的[早期 Vulkan 测试](https://github.com/ruje0504-2/mesa-switch-woa/blob/f5327b6fd6222b4ef9ddec3d9e4d5621a2185047/tegra-x1-wddm/docs/VKCUBE_ACCEPTANCE_20261116.md#L18-L31)把 NVK 与内核适配器的 LUID 对上，[DXVK 离屏与屏幕对照](https://github.com/ruje0504-2/mesa-switch-woa/blob/f5327b6fd6222b4ef9ddec3d9e4d5621a2185047/tegra-x1-wddm/docs/DXVK_GAMES.md#L8-L30)还比较了读回的像素。相反，在[具体的 D3D12 测试](https://github.com/ruje0504-2/mesa-switch-woa/blob/f5327b6fd6222b4ef9ddec3d9e4d5621a2185047/tegra-x1-wddm/docs/D3D12_DEVICE_CREATION_20261118.json#L40-L67)中，成功的是 WARP 软件设备，不是 GM20B。测试结果属于各自的板卡和驱动版本；[所选 .161 基线的记录](https://github.com/ruje0504-2/mesa-switch-woa/blob/f5327b6fd6222b4ef9ddec3d9e4d5621a2185047/tegra-x1-wddm/docs/owner-baseline-20261204/qualification.json#L203-L225)没有重跑整套像素和游戏测试。

Mocha 的[真机清单](<../2026-12-05-passive-state-origin-gpu.json#L21-L38>)仍是一个 ACPI\MOCH0016，Code 28，无选中的 INF、服务或已分配资源。先要有目标策略能接受的 ARM32 miniport，使该节点能启动、拿到资源并报告真实身份；再实现有效的 Kepler 映射、提交和 GPU 完成。准备好用户态运行库后，首个渲染判据是[绘制前后绑定到同一 Mocha 节点和完整 LUID](<../gpu-identity/README.md#L7-L15>)，排除软件与远程适配器，并[核对全部 16 个预期像素](<../../cpu-gpu-check/display.c#L24-L58>)。Vulkan、OpenGL 或 D3D 的一个通过不能代替另一 API 的验证。[已审查的现场 PE](<../gpu-inbox-scope/README.md#L3-L11>)缺少现有 D3D 测试所需的三个运行库。

本项没有制作启动包、改写信任库或操作设备。待有能区分上述阶段的独立 RAM 候选和清楚的预期结果后，再通知用户配合。
