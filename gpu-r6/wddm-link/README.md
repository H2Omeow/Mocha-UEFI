# Mocha R6：ARM32 显示 miniport 离线链接核验

**有公开的静态链接路径。没有证据表明探针可加载或 GK20A 已获支持。** 原版 15035 的 dxgkrnl 没有两个注册函数的同名导出，这不构成链接障碍：在实际使用的 17763 ARM（非 ARM64）EWDK 中，两者都是静态支持库里的函数定义。下表中的 RVA 是开发探针自身的相对地址，不是内核地址。

| 分别独立链接的公开 DDI | 定义所在 COFF 节（序号） | 产物大小 | 本地 DDI 地址 | 15035 普通导入核对 |
|---|---|---:|---:|---|
| [DxgkInitializeDisplayOnlyDriver](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/dispmprt/nf-dispmprt-dxgkinitializedisplayonlydriver) | displib.obj / .text$mn (120) | 6,144 B | 0x15c4 | 12/12 个 ntoskrnl.exe 非转发导出 |
| [DxgkInitialize](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/dispmprt/nf-dispmprt-dxgkinitialize) | displib.obj / .text$mn (118) | 6,656 B | 0x1614 | 12/12 个 ntoskrnl.exe 非转发导出 |

证据见[机器报告](report.json)。DOD 的单独一项是 ObfDereferenceObject；full 的单独一项是 RtlGetVersion，两者并集 13 项。二者均无延迟导入、无导出、无 TLS 入口，亦无 dxgkrnl 导入。报告同时记录了原版 BasicDisplay 的导入提供者：ntoskrnl、KSR API 合约和 watchdog；这只是系统样本的比较记录，不表示它由本探针、此套件或同一套回调构建。

## 链接证据链

1. 从工作区既有 17763 EWDK 缓存实际使用了 49 份头文件（全部按编译依赖列表对照本地 kit 清单哈希）。该缓存原本没有显示库；从[同版微软 EWDK 原始 ISO](https://download.microsoft.com/download/9/F/9/9F9F709B-C0E6-4B89-90C2-CDE3059C61CF/EWDK_rs5_release_svc_prod2_17763_190129-1747.iso) 的 UDF 目录定位 `Program Files/Windows Kits/10/Lib/10.0.17763.0/km/arm/displib.lib`。它是 665,474 B，SHA-256 为 `ff8a73dfdaeb2e2c0375e035c14af6a0103e304a00b28a77ca07946af117201c`。两个普通 COFF 成员是 libsup.obj 和 displib.obj，均为 0x01c4 ARMNT。库索引及定义者符号表将两个公开入口都指向 displib.obj 内的可执行代码节，不是目标 OS 需要提供的同名 import。
2. [探针源码](probe.c) 选用公开 Win8/WDDM 1.2 接口值 0x300e 和真实的 KMDDOD_INITIALIZATION_DATA 或 DRIVER_INITIALIZATION_DATA；目标预处理 NTDDI 为 0x0a000003。不手写 DDI 声明、不用 DEF 合成导入库。两种表在 ARM32 下分别占 164 / 332 B，只填版本和一个总是拒绝的 AddDevice；不是可供运行时使用的回调表。每个 ARM 调用方对象各自确有对应未定义引用。单独移除 displib.lib 必须只报该 DDI 未定义；加回后链接成功。
3. [核对脚本](verify.py) 从 PE32 头取实际入口，并结合 map 及最终字节验证：Thumb 入口 RVA 0x1001 是本探针的 DriverEntry。三条指令直接返回 STATUS_NOT_SUPPORTED (0xc00000bb)，不写入 DriverObject、不调用注册函数。由链接器 /include 单独保留的不导出函数在 RVA 0x1008，把相应表地址传入并直接跳至上表所列的本地代码。仅检查我们自己生成的指令；不分析微软库、内核或驱动的私有实现。PE 的嵌入签名目录为空；没有 INF/CAT、设备 ID、服务配置或安装流程。
4. [构建脚本](build.py) 先校验原版 Enterprise ARM32 [install.wim](../../.deps/windows-media/15035-arm32/sources/install.wim) SHA-256 `527e6fa915058247ff3e3bf886dc74fff1132044e574a92fcf5b7463fca5b178`，再只读提取索引 1 的 PE 到内存。普通导入逐名对 ARMNT ntoskrnl.exe 10.0.15035.0 的非零、非转发导出；列表同时用原始 ILT/IAT 验证。库带来通常规内核导入不表示执行过这些调用。原版 dxgkrnl 的确无两个同名命名导出。重复两个变体的干净构建，最终 PE 和 map 都逐字节一致。

## 复现

在已有项目布局和获授权的原版介质上执行。本目录不分发微软头、库、系统文件或已链接 PE。依赖 /usr/bin/python3、pefile 2023.2.7、Capstone 5.0.7、工作区自带的 clang/LLD 18.1.3、wimlib 1.14.4 及 17763 热修版 EWDK。编译器使用真实 WDK 头及库；LLD 缺少 MS LINK 在没有动态值重定位表时提供的绝对符号，因此只对该 PE load-config 元数据定义零，最终检查该字段为零；它不是内核入口或 DDI 替身。

~~~sh
cd mocha-uefi/gpu-r6/wddm-link
# 默认从微软 ISO 核验并读取 ARM displib 的范围；若须使用配置的代理，去掉 --direct。
/usr/bin/python3 -B build.py --direct
# 已拥有完全相同 SHA-256 的微软原版库时，可完全离线：
/usr/bin/python3 -B build.py --displib /path/to/licensed/km/arm/displib.lib
# 可选：在本目录一个全新子目录中保留本机开发用的 PE/map 对，便于独立复查；勿分发或安装。
/usr/bin/python3 -B build.py --direct --keep local-inspection
~~~

默认只创建本目录内的临时工作目录，不覆盖已公布的报告；结束时逐字节比对 report.json，清除临时文件。使用 keep 时输出 local-inspection/{dod,full}.link-only.pe 及同名 .map。所有模式都只做交叉编译、静态文件核对；不启动 Windows、旧 VM 或硬件，不改 R6 镜像、原卡、原包或签名策略。

**边界和下一步。** 使用的是 17763 的公开支持库，不是 15035 同版库；符号存在不能证明两个版本的运行时协议相容。没有运行加载器、注册 DDI、接管扫描输出或提交 GPU 命令，full 也只是所选注册入口的简称，不是完整 KMD/UMD 或 3D 驱动。[既有板级证据](../board/README.md) 中仍缺发版 R6 下获分配资源的 GK20A devnode，普通导入检查不能消除这个障碍。合法的下一步是从获授权的、与 15035 匹配或更接近的微软 ARM32 WDK 取得同名公开库和头，独立重复这两组离线对照，比较 DDI 版本、表大小和实际导入；没有合适套件就保留版本差异，不猜私有内核接口。
