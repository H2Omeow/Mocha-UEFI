# GK20A：把一次 WDDM 启动的适配器标识与资源配对

**现在有了符合 WDK 类型的 ARM32 启动回调。它能接收同一次启动的完整 LUID 和系统实际交付的资源，但还不能启动 GPU。** 在 ARM 指令回放中，即使设备与资源完全匹配，回调也返回 `STATUS_DEVICE_NOT_READY`。没有生成或安装驱动包，没有启动 Windows 或操作平板。[最近一次真机清单](<../2026-12-05-passive-state-origin-gpu.json#L21>)仍是一个精确匹配的设备，Code 28，无 INF、服务或已分配资源。

## 如何配对

1. [AddDevice](<../qemu-gpu-lab/adapter.c#L16>)核对 ACPI 枚举器和完整硬件 ID `ACPI\MOCH0016`，并在返回的私有上下文中持有物理设备对象（PDO）的引用。调用者必须遵守 PnP 生命周期，串行执行启动与移除。
2. 准备函数要求接口版本至少为 Windows 8，本移植还要求 LUID 的两半不同时为零。适配器将 `AddDevice` 的私有上下文及其持有的 PDO 一起交给收集器。收集器只用这次接口的 `DeviceHandle` 查询一次设备信息，在读属性前分别比较上下文指针和 PDO，随后重新核对 ACPI 身份、解码同一份答复里的翻译资源。[准备函数](<start_handoff.c#L27>) · [适配器入口](<../qemu-gpu-lab/adapter.c#L35>) · [查询与比较](<../gpu-start-resources/start_resources.c#L162>)
3. 只有以上各项通过，[输出记录](<start_handoff.h#L6>)才按值保存完整 LUID、适配器 GUID、系统要求的 DMA 队列条目数、两个 16 MiB 窗口和两条翻译后的中断记录。LUID 属于本次内核调用；GUID 不是 LUID，队列需求不是测得的 GPFIFO 深度，中断向量也不是固件 GSI 或 stall/nonstall 角色。这份记录不含指针、操作硬件的权限或跨启动身份；重试必须重新取得。失败会清除给定输出。
4. [StartDevice](<start_handoff.c#L50>)清零调用者提供的显示源、子设备计数，检查两个输出槽都有效且不同，并传播前述失败。准备成功后仍返回 `STATUS_DEVICE_NOT_READY`：没有板级驱动接管供电、时钟和复位。失败时的两个零不代表“支持零输出渲染”，不会向图形内核报告启动成功。

构建使用 WDK 17763，选择 `0x300e` 接口。ARM32 启动结构为 28 字节，DMA 队列条目数、GUID、LUID 的偏移依次为 0、4、20，LUID 高半部从 24 开始。启动回调的第四参数是显示源计数，第五参数是子设备计数，二者各占一个 `ULONG` 输出槽。回放编译期还核对了设备信息的大小、三个输出字段和接口中两个输入槽的偏移。[WDK 启动信息](<../../.deps/wdk-rs5/Include/10.0.17763.0/km/dispmprt.h#L1493>) · [回调声明](<../../.deps/wdk-rs5/Include/10.0.17763.0/km/dispmprt.h#L1847>) · [ARM32 布局断言](<context_fixture.c#L4>)

## 复测

从 Mocha 项目根目录执行：

~~~sh
/usr/bin/python3 -B triad-r7/gpu-start-handoff/check.py --verify
~~~

[验证程序](<check.py>)使用两次独立构建，比较四个 ARMNT 对象与两个无入口测试 PE。使用真实导入库的链接只需要五个已有内核导入，均存在于固定哈希的 15035 ARM32 内核；新回调对象只依赖资源收集函数。第二种链接使用相同的三个被测对象，加上普通内存中的测试替身；Unicorn 执行已链接的 Thumb 指令，不启动操作系统或加载驱动。原有收集器仅在临时目录应用已有的[符号链接性调整](<../qemu-gpu-lab/shared-identity.patch>)。

[回放](<fixture.c#L130>)和[复测记录](<receipt.json>)：49 次调用，181 项检查；其中 22 次直接调用准备函数，21 次从 WDK 槽调用启动回调。四次有效启动调用都因缺少板级后端返回未就绪。另有三种回包故障：已写全字段却返回 `STATUS_ACCESS_DENIED`、已写全字段却返回 `STATUS_PENDING`、返回成功但漏写翻译资源列表。前两种分别传播拒绝访问和归一化为 `STATUS_UNSUCCESSFUL`；第三种返回 `STATUS_DEVICE_CONFIGURATION_ERROR`。每种都先取得一次有效准备结果，再验证失败清除整个旧输出、Start 计数归零，并在恢复正常回调后重新验证成功。两个独立设备交换资源时，两边都拒绝并擦除上一轮结果；同设备重分配后只返回新 LUID 和中断。两次分配对应两次释放，两次取得 PDO 引用对应两次归还。五个导入的静态存在和这些回放结果都不等于真实装载、绑定或硬件执行。

## 15035 如何关联上下文、句柄和 PDO

**在所查的 15035 ARM32 PnP 启动路径上，设备信息中的 `MiniportDeviceContext` 等于同一适配器成功 Add 返回的指针，也等于 Start 的第一参数。** 系统另外提供本次启动的查询句柄，信息回调由该句柄找到设备扩展。候选只将句柄交回系统，只比较回包中的两个指针，所有私有偏移都限于离线核对。

依据是本项目 Enterprise 15035 的本地 WIM、索引 1、ARMNT 文件版本 `10.0.15035.0`。其中 `dxgkrnl.sys` 的 SHA-256 为 `26cee683a97911b07ba46e9026847930a5a6f7a59c0b52358654d7936b327538`。已归档现场 WIM 的同一成员逐字节相同。WDK 17763 把查询声明为 `(HANDLE DeviceHandle, PDXGK_DEVICE_INFO DeviceInfo)`，下表的 RVA 来自本地 15035 文件。RS2 公共套件的既有记录对应 15063。[本地镜像](<../../.deps/windows-media/15035-arm32/sources/install.wim>) · [成员提取及散列](<../gpu-inbox-scope/check.py#L70>) · [现场字节比对](<../gpu-inbox-scope/field_compare.json#L196>) · [WDK 声明](<../../.deps/wdk-rs5/Include/10.0.17763.0/km/dispmprt.h#L1328>) · [15063 核对范围](<../gpu-rs2-kit/README.md>)

| 15035 路径 | 实际参数和数据来源 |
| --- | --- |
| 注册与 Add | 表偏移 `+4/+8` 的 Add/Start 被复制到内部 `+0x58/+0x5c`。在 `0xa3bb2` 准备 PDO 和栈上输出槽，`0xa4910` 调用 Add。成功后 `0xa3d20/0xa3d26` 将槽里的指针存到设备扩展 `+0x1c`，`0xa3d42/0xa3d44` 将原 PDO 存到 `+0x58`。[逐条核验](<stock_context.py#L32>) |
| Start | `0xa548c` 通过设备句柄取扩展。选择 `0x300e` 时接口长度为 `0x84`，`0xa558a/0xa5592` 写入同一句柄及信息回调。`0xa56b2` 读取扩展 `+0x1c`，分派器在 `0xbaa60` 以它为第一参数，另传 StartInfo、接口、两个不同的计数槽。LUID 的两半从扩展另行复制到 StartInfo。[接口构造及分派](<stock_context.py#L48>) |
| GetDeviceInformation | 接口槽 `+0x10` 的 Thumb 指针落在代码 RVA `0xb84e4`。成功路径由入参句柄 `+0x28` 取同一扩展，`0xb852e–0xb853c` 将扩展 `+0x1c/+0x58/+0x2a4` 分别写入输出 `+0/+4/+0x10`，即私有上下文、PDO、翻译资源列表。[回填写入](<stock_context.py#L72>) |
| 收件箱调用者 | 同版本 BasicDisplay 在 `0x61a4` 起将接口复制到其上下文 `+4`，随后从副本取句柄和函数，`0x61ca` 发起查询。其对象分配值和接口句柄各有独立来源。[调用者核验](<stock_context.py#L80>) |

### 交叉句柄回归

在修复前的候选（启动测试 PE 的 SHA-256 为 `dc94cb33ebd27cca7ed5931ef5089ca7bfff174906818dd3736a519edb92a9a0`）上，给同一个模拟 PDO 做两次正常 Add，取得两个不同的存活上下文。每个接口的句柄固定返回自己的上下文、该 PDO 和各自的资源列表。只交换接口，两方向的 Prepare 都实际返回了成功，输出将调用方的 LUID 配上另一句柄的中断。这里向候选注入了错误参数组合。上表的系统正常调用点从同一扩展组装参数。现场仅观察到一个尚未选中 INF 的节点。[现场清单](<../2026-12-05-passive-state-origin-gpu.json#L21>)

修复后的两个匹配组合仍完整交付自己的资源，Start 仍返回 `STATUS_DEVICE_NOT_READY`。两个交换组合在设备属性查询前返回 `STATUS_NO_SUCH_DEVICE`，清除了刚成功使用过的整个 handoff 和所有计数输出。另外 16 组组合覆盖异 PDO、异上下文、显式 NULL 和未写字段，只有同一上下文且同一 PDO 的组合能进入资源解码。合计 20 组、40 次查询、192 项检查，4 次获得和释放 PDO 引用。此检查能关联回包与存活 Add 对象。LUID、GUID 和队列需求仍依赖 Start 调用者传入同次 StartInfo。[回放入口](<context_fixture.c#L56>) · [两句柄同 PDO](<context_fixture.c#L119>) · [实测记录](<context-comparison.json>)

用以下命令从项目根目录复验目标字节、原有成功场景及交叉用例。

~~~sh
/usr/bin/python3 -B -W error triad-r7/gpu-start-handoff/context_compare.py --verify
~~~

## 上板条件

主机上可继续实现 I²C5 控制器连接记录的发布与撤销，验证与两端 D0 退出、采样及关闭的并发顺序。这是 Windows 后续取得 TPS65913 的 SMPS45 供电引用、协调 CAR 时钟和复位所需的一环。GPU 仍缺能按现行策略绑定 `ACPI\MOCH0016` 并调度这些资源的 ARM32 显示小端口。现场验证最终还需将设备启动、硬件完成通知以及 16 个像素的读回关联到同一设备实例和 LUID。[板级资源缺口](<../gpu-target-providers/README.md#L12>) · [连接生命周期](<../gpu-spb-route/README.md#L24>) · [绘制判据](<../gpu-identity/README.md#L9>)
