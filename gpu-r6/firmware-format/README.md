# Mocha GK20A：原厂固件的 ARM32 读取与内存组装

这是给驱动开发者的代码，不是平板上的安装包。已在原厂四份文件上验证两件事：Windows ARM32 目标代码能按固定版 Linux 的格式读取它们；其中两颗图形控制器 FECS、GPCCS 的六段启动数据可以在普通内存中组装。**没有加载或执行 GPU 固件，也没有得到 Windows 设备、显示或 3D 加速。** 平板用户仍从[原桌面只读检查](<../../windows-desktop/CPU-GPU-15035-R6.md>)开始。

## 输入与适用范围

[取证脚本](<get_inputs.py>)按 Git blob 核对 [MiPadLinux 固定提交](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/tree/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/gpu/nvgpu/gk20a) 的七份源码。对 [MIUI 中国版 V9.2.4.0.KXFCNEK 恢复包](https://cdnorg.d.miui.com/V9.2.4.0.KXFCNEK/miui_MIPAD_V9.2.4.0.KXFCNEK_97354839c6_4.4.zip) 中四个成员，逐个核对 ZIP CRC、签名清单所列摘要以及另行固定的 SHA-256。该版本用公有 AOSP 测试证书，签名不能单独证明小米独占签发。本次按范围取成员，**没有把分段下载当成整包哈希验证**。用完整本地 ROM 时脚本还会核对整包 SHA-256。原件只在本地依赖缓存，不随代码或桌面包分发。[逐文件证据](<verified.json>)。

[纯 C 解析器](<mocha_fw.c>)按小端字节读取，不要求字段或区域地址四字节对齐。只承诺已验证的 Mocha 格式，不是通用 NVIDIA 固件加载器，也不替调用方鉴别内容。输入和输出须为互不重叠的普通缓冲区。格式或容量检查失败时，保留调用方原输出。

- **NETB**：54,913 字节、21 个区域、网表号 15。FECS 指令为 15,255 字节，GPCCS 指令为 8,058 字节。[固定版读取规则](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/gpu/nvgpu/gk20a/gr_ctx_gk20a.c#L28-L37)是计数向上取整、只复制实际字节；从清零的存储读回时，末尾分别补 1、2 个零，不借用下一段的字节。其余表按 8 或 12 字节记录、或单个 32 位标量读取。
- **两份启动文件**：各 272 字节，去掉 16 字节头后还有 256 字节。描述符均声明 133 字节，但[固定版复制](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/gpu/nvgpu/gk20a/gr_gk20a.c#L1857-L1879)的是文件中的前 **136** 字节。这与 NETB 指令尾部补零不同。
- **PMU**：38,284 字节。文件给出的描述符长度为 652 字节，不等于 C 结构已知前缀长度；[下游代码](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/gpu/nvgpu/gk20a/pmu_gk20a.c#L1578-L1582)以该长度定位随后的 37,632 字节镜像。应用版本 17997577，17 个 overlay。只报告、校验描述符和区段边界，PMU **不**拼入下表。

## 六段缓存

[组装函数](<surface.c>)照[下游启动段顺序](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/gpu/nvgpu/gk20a/gr_gk20a.c#L1921-L1931)先 FECS 后 GPCCS，每段起点对齐 256 字节。该路径是下游[使用 gPMU 时的分支](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/gpu/nvgpu/gk20a/gr_gk20a.c#L2174-L2187)。本实现把段间以及最后的对齐空隙显式写零；这是便于复核的约定，不是从实机显存读回的数据。

| 顺序 | 缓存偏移（字节） | 从原件复制（字节） | 补到完整字后（字节） |
|---|---:|---:|---:|
| FECS 启动 / 指令 / 数据 | 0 / 256 / 15,616 | 136 / 15,255 / 1,916 | 136 / 15,256 / 1,916 |
| GPCCS 启动 / 指令 / 数据 | 17,664 / 17,920 / 26,112 | 136 / 8,058 / 1,796 | 136 / 8,060 / 1,796 |

总长 **28,160 字节**，SHA-256 为 `945be595a4afa03497bc2158ac43f2827d269eb85f4d3b44d54bd4af9565bfdf`。测试只记哈希和偏移，不保存或发布这份缓存。[六段机器报告](<surface.json>)。

## 复验

已有依赖缓存时，全程离线，从本目录在 Bash 中运行：

~~~sh
set -o pipefail
/usr/bin/python3 -B verify.py | cmp - verified.json
/usr/bin/python3 -B test_surface.py
~~~

首次准备输入时，可用 `/usr/bin/python3 -B get_inputs.py --fetch` 从固定源补齐；有对应的本地整包则加 `--rom /path/to/rom.zip`。构建沿用工程的 clang/LLD 18、ARM32 头文件、宿主 gcc 和 Python 的 pefile、Unicorn。两个目标库都是临时生成、无入口、零导入的开发工件，无 INF、无启动指令，无需 Windows、原卡或平板。

[解析测试](<verify.py>)在宿主原生代码和 Unicorn 中的 Windows ARMNT Thumb 代码上各调用 6,818 次，包含 6,757 个微码字的独立比对和 46 个格式拒绝用例。[六段组装测试](<test_surface.py>)在两种架构上各执行 22 例（5 正、17 负）；成功时对照固定原件切片逐字节比较整个输出、前后哨兵和额外容量，失败时检查输出未改。覆盖截断、角色互换、入口不符、容量差一字节，以及用非零哨兵区分“启动段复制 136 字节”和“指令尾部补零”。两个 Windows 目标均分别经独立重建，结果一致。

进入硬件阶段前仍缺[原 R6 上获分配资源的 GPU 设备、电源与 DMA 归属](<../board/README.md>)，以及适配 15035 的显示内核/用户态驱动。[显示注册函数的静态链接核验](<../wddm-link/README.md>)是另一项检查，不会把这段普通内存变成可用的 GPU，也不构成安装许可。
