# Windows 15035 ARM32 普通桌面：活动显示路径只读检查

**使用：** 下载 [用户 ZIP](<DisplayPath-15035-arm32.zip>)，全部解压到可写、未同步到云端的本地文件夹，在本机交互式桌面双击 [Run-DisplayPath.cmd](<Run-DisplayPath.cmd>)。结果是同目录的 `DisplayPath.txt`；已有文件时启动器提示先改名。也可在命令提示符中直接运行 [DisplayPath.exe](<DisplayPath.exe>)，它只写标准输出。无管理员权限要求；策略不允许未签名 ARM32 桌面程序时请停止，不改策略。用户 [简明中文说明](<README-zh-CN.txt>) 随 ZIP 提供。

| 已验证产物 | 字节 | SHA-256 |
|---|---:|---|
| 用户 ZIP（三项：EXE、CMD、中文说明） | 8,313 | `f6e397ddb988bbd5eb1b46b77cdb4d70f3235049641a7855992c5a1d7e3d70d1` |
| 独立 EXE，ARMNT / PE32 / Thumb-2 / console | 5,120 | `eb119c5b6806a3ff128aa2f0f3c641e374a27472670f71c8adc2459704370082` |

[源码和复验包](<DisplayPath-15035-arm32-source.zip>) 包含 [探针源码](<probe.c>)、用户三项、构建/回放/打包脚本和三份 JSON 证据；不含微软头文件、DLL、镜像或测试采集的个人数据。[SHA256SUMS](<SHA256SUMS>) 包含两个 ZIP、EXE、回放报告的散列。

## 报告怎样读

- 仅向 USER32 两次 API 传 `QDC_ONLY_ACTIVE_PATHS=2`，拓扑输出指针为 NULL。一次成功查询的 path/mode 快照才能互相索引；普通索引或明确置位的虚拟模式分割索引都检查无效标记、返回数量、类型、端点与适配器。ID/LUID 仅在内存校验，绝不输出。按每次返回的路径顺序编号，不等同于独立显示器数。
- `source.mode`：`desktop_px` 是该源的桌面像素大小，不是整个多屏桌面的外接矩形或逻辑 DPI 尺寸。`pixel_format_enum` 是颜色位宽枚举，8/16/24/32bpp、非 GDI 或未知；不确定任何颜色通道顺序。
- `target.*`：连接技术枚举（含间接有线/虚拟）、路径旋转、路径扫描与路径刷新率；若 target mode 通过校验，另给活动信号像素、信号扫描与垂直同步频率。两组率都是 API 原始分子/分母；分母 0 不计算。缩放、旋转、间接目标可使两种尺寸不同。这里没有读取面板首选/原生模式，也不把间接目标当物理面板。
- 摆动拓扑导致 `ERROR_INSUFFICIENT_BUFFER=122` 时从尺寸查询重新开始，至多四轮。固定容量为 1,024 条路径、3,072 条 mode，超限明确返回，不截断。尺寸估计为 0 也使用非空缓冲区再查询；仅成功返回空路径才报 `no-active-paths`。
- 退出码 0：完整或无活动路径；1：部分（mode 缺失、不匹配或返回了非活动项）；2：查询失败、持续竞争、数量不一致或超限；3：标准输出不可用/写入失败（启动器自身失败也用 3）。未知数值照枚举报告，不进行换算；这里“完整”只指成功获得可校验的 mode，不表示测到了硬件。没有其他 API 和虚构分辨率的回退。

## 三种证据

1. **头文件与实际 PE。** [构建报告](<build-report.json>) 记录两份完整文件的 SHA、大小和微软 EWDK ISO 字节范围。对整个 `wingdi.h` / `winuser.h` 验证 SHA 后，提取 17763 原始 CCD 声明编译（不是手写等价结构），给出其余必要 Win32 基本类型和 SAL 空标注。ARM32 编译期断言：path 72 B、mode 64 B、signal 48 B 及已用字段偏移。clang/LLD 18.1.3，PE 时间戳 0，无 CRT 或延迟导入。独立重新取微软头文件再构建，EXE 与报告逐字节相同。
2. **原版系统具名导出。** [原版导出核验](<exports-15035.json>) 由 [核验脚本](<verify_exports.py>) 直接流读原版 ARM32 Enterprise 安装 WIM（索引 1，整体 SHA `527e6fa915058247ff3e3bf886dc74fff1132044e574a92fcf5b7463fca5b178`），不挂载/启动 Windows。两 DLL 的文件版本均为 `10.0.15035.0`。五个普通导入全部为具名直接导出：USER32 的 `GetDisplayConfigBufferSizes`、`QueryDisplayConfig`；KERNEL32 的 `GetStdHandle`、`WriteFile`、`ExitProcess`。不据导出存在断言某驱动一定可返回 mode。
3. **合成回放。** [22 项逐例结果](<arm-replay.json>) 来自 [回放脚本](<replay.py>)：校验固定 SHA，映射 EXE，Unicorn 执行其实际 Thumb 指令，只把上述五个导入接到模型。校验 ARM 参数（含栈上传递的第 5、6 参数）、读写容量、每一个 stdout 字节与退出码。覆盖桌面/信号尺寸不同、同源多目标乱序 mode、间接与虚拟、空/无效/交叉端点 mode、无屏、0 分母、122 后成功/四轮失败、无权限、无 WDDM、容量上限及短写/断写。该报告的数值全是测试样本，不是任何实机测量。可直接回放用户 ZIP 中的同一 EXE。未运行 Windows CMD 启动器或原生桌面。

## 复验（开发机 Linux，不是在 Windows 用户设备上）

工具：Python 3.11+（本次 3.12），`pefile 2023.2.7`、`unicorn 2.1.4`、clang/LLD 18.1.3；核原版导出另需只读原版 WIM、wimlib-imagex。用户运行不需要这些工具。工作区根目录执行：

~~~sh
cd mocha-uefi/gpu-r6/desktop-display-path
/usr/bin/python3 -B build.py --fetch-sdk                      # 只读比较 EXE / 构建报告
/usr/bin/python3 -B replay.py                                # 直接比较实际 PE 回放
/usr/bin/python3 -B release.py                               # 从明细重组比对两个 ZIP
/usr/bin/python3 -B replay.py --zip DisplayPath-15035-arm32.zip
/usr/bin/python3 -B verify_exports.py | cmp - exports-15035.json
sha256sum -c SHA256SUMS
~~~

独立源码包解压后进入其目录即可，无需旧桌面源码或启动器：用环境变量 `CLANG`、`LLD_LINK` 指定本机工具；离线提供 `build.py --sdk-um /path/to/Include/10.0.17763.0/um`，或明确使用 `--fetch-sdk` 只从微软下载确切范围并校验完整头文件。默认构建/回放只比对，`build.py --emit --fetch-sdk` 可重新生成 EXE 与报告。`release.py --emit` 会在当前项目重建两个 ZIP 和校验表（仅解压源码包时先执行该步再比较 ZIP）。自有原版资源可传 `verify_exports.py --wim /path/to/install.wim --wimlib /path/to/wimlib-imagex`。复验过程中不调用任何旧桌面或 VM 启动器。

**边界：** 只观察公开 API 提供的当前普通桌面活动路径；无名称、实例号、序列号、账户/计算机名、文件路径或网络上传。没有真实字节行距、物理地址、像素字节序、屏幕所有权、硬件绘图、硬件加速或面板实测的证据。未触碰旧 AV VM、原卡、固件、设备或安装策略。

微软参考：[QueryDisplayConfig](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-querydisplayconfig) · [GetDisplayConfigBufferSizes](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getdisplayconfigbuffersizes) · [source 索引规则](https://learn.microsoft.com/en-us/windows/win32/api/wingdi/ns-wingdi-displayconfig_path_source_info) · [目标时序字段](https://learn.microsoft.com/en-us/windows/win32/api/wingdi/ns-wingdi-displayconfig_video_signal_info)。
