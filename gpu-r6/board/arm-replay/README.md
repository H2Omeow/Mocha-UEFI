# MochaPnP.exe：冻结 ARMNT 程序的离线回放

[回放器](replay.py) 从原 PE 入口执行 [MochaPnP.exe](../out/MochaPnP.exe) 的 Thumb 指令，不重新编译它，也不将 [C 枚举器](../pnp.c) 编译为宿主程序。只接受 5,632 字节、SHA-256 为 `2bb8f82093ffc729204652c2cffd446a7065f2e5e887072e7bbd60402f6734e8` 的输入。

**边界：执行的是实际 EXE；虚拟的是 ConfigMgr、输出和退出。** 所有设备、allocated log conf、资源描述符、状态码、竞争及短写都是脚本输入。不加载 Windows DLL，不连接设备，不使用 Windows PnP、HAL、GPU、VM，也不修改固件、系统设置或已冻归档。正例只说明探针在该组输入下报告“资源形状相符”，不说明 R6 公布了 GPU、绑定了驱动或拥有可用 3D。

## 结果

[原始 EXE 报告](raw.json) 校验了 11 个场景、12 个不同的导入、374 次模拟 API 调用，合计执行 78,098 条冻结 .text 指令（动态计数，排除模拟导入的返回指令）。每例独立初始化地址空间，从 `ImageBase 0x400000 + entry RVA 0x1001` 进入，直至真正调用 `ExitProcess`；逐条检查 Thumb 状态。所有应取得的 11 个 log conf 和 40 个资源描述符句柄都在同一次调用链中正确释放。

| 输入 | EXE 实际行为（逐字节核验输出） |
|---|---|
| 同一设备拥有两窗口及两个不同的 level IRQ | 退出 0，1 个候选。窗口为包含端点的 0x57000000..0x57ffffff、0x58000000..0x58ffffff；43/71 是测试用运行时编号，不是板级 GSI 189/190。 |
| 两台设备各有一窗口、一 IRQ | 退出 0，两个独立 devnode，0 个候选，未跨设备拼接。 |
| 读 allocated log conf 或第二个资源被拒绝 | 两例均如实输出对应 API 和 0x33，退出 2，不把部分信息当成成功。 |
| 实例 ID 内含 CR/LF、TAB、DEL、U+0085、U+2028 和代理对 | 原 ID 交给 Locate；日志转义各 UTF-16 单元，伪造的 RESULT 文本仍在原 DEV 行内，未产生新行。 |
| 每次最多写 13 字节 | 跨过 1,024 字节缓冲边界，103 次 WriteFile 输出完整 1,327 字节，退出 0；每次短写重试指针和长度均检查。 |
| 首次写入 13 字节后失败；或第一次成功但零进度 | 退出 3，分别只有 13 和 0 字节被接受，没有自旋或虚报完整日志。 |
| present 列表先增长后稳定；连续四次增长 | 前者两次列表请求后成功；后者第四次停止，退出 2，未定位设备。 |
| 高于 4 GiB 的 MEM_LARGE，含 group/edge 位的 IRQ | 完整打印 64 位地址及 flags/group 原字，0 个候选，未截断或误认。 |

## ABI 与数据

加载器在首选基址映射各原始 PE 节；代码 RX，常量 R，静态数据和独立栈 RW。只改**内存中的 IAT**以接通 9 个 ConfigMgr、3 个 Kernel32 模型。每次调用检查 SP 8 字节对齐、Thumb 返回地址、32 位 R0..R3，以及五参函数的第五参 `[SP]`；模型在返回前覆写可破坏的 R1..R3/R12，并核对实际输入指针、长度、标志、设备归属和句柄释放。使用 [SDK 的 MEM_DES](../references/cfgmgr32.h#L259)、[IRQ_DES_32](../references/cfgmgr32.h#L494)、[五参资源迭代 ABI](../references/cfgmgr32.h#L3325)。设备列表长度按 WCHAR，而非字节；读写按小端 32 位 Windows ABI。下发给模型的输出来自 guest 缓冲区，逐字节与独立预期对照，不靠子串匹配。报告保留首例各 API 的实际参数、各例调用计数、输出字节/散列及调用轨迹摘要。本回放不检验 Windows 的真实装载、权限、设备描述符或调用时序。

## 复现

从本目录运行。实测 `/usr/bin/python3`、Unicorn 2.1.4、pefile 2023.2.7。脚本不安装依赖、不需要管理员权限。所有命令只读目标 EXE/ZIP；`--out` 仅创建新文件，不覆盖报告，不填则写标准输出。

~~~sh
work=$(mktemp -d ./recheck-XXXXXX)
/usr/bin/python3 -B replay.py --exe ../out/MochaPnP.exe --out "$work/raw.json"
cmp raw.json "$work/raw.json"
/usr/bin/python3 -B verify_inputs.py --exe ../out/MochaPnP.exe --out "$work/inputs.json"
cmp inputs.json "$work/inputs.json"
~~~

[输入复验](verify_inputs.py) 与[回执](inputs.json)：冻结 raw 报告可逐字节复现；临时 ZIP 的实际解压成员与 raw 得到完全相同的执行证据，仅来源不同。缺失/重复成员及同大小但改变一字节的 raw 或 ZIP 成员会在执行前被拒绝，已存在的输出也不能被覆盖。临时 ZIP 仅为读取器对照，**不是**正式发布物。

核验正式桌面包时，直接读指定根成员，无须提取或运行主机上的 EXE；报告的 `input` 会记录实际容器的 SHA-256 和成员全名。命令以同一个新建 `work` 目录为例：

~~~sh
/usr/bin/python3 -B replay.py \
  --exe ../../../build/windows-cpu-gpu-15035-r6/desktop/Mocha-R6-Desktop-Check.zip \
  --member MochaPnP.exe --out "$work/desktop-member.json"
~~~
