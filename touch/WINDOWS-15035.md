# 小米平板 1 的 Windows 15035 触控

**修订 6 实机验收通过：这台小米平板 1 在内存 WinPE 和原 TF 卡的 Windows 10 ARM32 15035 桌面上，都能用手指轻点和拖动。** 2026-11-29，用户先在内存 PE 确认“已经能点击也可以拖动”，再从原卡启动桌面，确认“已进桌面，轻点和拖动都正常”。两次是独立的实机测试，面板型号未报告。[原卡安装、临时启动与实指验收记录](<../build/windows-touch-15035-0.2.1.0-r6/physical-acceptance.json>) · [修订 6 内存 PE](<../build/windows-touch-15035-0.2.1.0-r6/board/mocha-pe-r6.img>) · [修订 5 实机读数](<#修订-5-实机读数>)

## 修订 6 内存 WinPE 实指测试

1. 以下步骤供复现或排错；已确认成功的这台平板不必重测或补图。在主机的 `mocha-uefi` 目录核对镜像 SHA-256。把序列号 `YOUR_SERIAL` 的平板置于 Fastboot，执行下面两条命令。`boot` 从 RAM 临时运行这份 PE，现有 TF 卡可以取出保存。

   ~~~sh
   sha256sum build/windows-touch-15035-0.2.1.0-r6/board/mocha-pe-r6.img
   fastboot -s YOUR_SERIAL boot build/windows-touch-15035-0.2.1.0-r6/board/mocha-pe-r6.img
   ~~~

2. 等待 `Touch check R6` 自动打开并显示固件和 Windows 读数。先拍一张完整窗口，保留 `Firmware`、`I2C boot`、`Before`、`After`、控制器地址和轮询计数。若显示 `platform failed` 或 `probe failed`，这张图就记录了这次停点。遇到 `I2C boot record unavailable` 时也保留同一行的 Win32 错误号。

3. 若显示 `controller ready`，在窗口内用单指轻点后抬起，再按住并横划一段距离后抬起。拍第二张完整窗口。成功的轻点、拖动会分别增加 `Completed taps` 和 `Completed drags`，窗口留下连续轨迹，`Mocha PT_TOUCH D/M/U` 记录按下、移动、抬起。如果计数没动，也保留第二张图，用 `EFI polls/new/errors`、`VHF sent/fail` 和 `Mocha raw HID` 定位触点到达的层级。[窗口的手势统计](<check/touch_check.c#L143>)

`I2C boot` 的 `stage/rc` 是整次启动结果，`addr/queued/result` 对应固件保留的事务。`queued 1` 表示已提交包头。`Before` 和 `After` 显示包状态 `P58`、FIFO 状态 `F60`、原始 `GPIO` 和中断状态 `IRQ`。`SCL/SDA` 从 GPIO 位 4/5 解出。读数为启动时的快照。`no sample` 表示该侧没有采样。初始化在发包前失败时，可能只读到回滚前的 `Before`。[界面字段](<check/firmware.c#L19>) · [R6 发包与完成条件](<../touch-efi/README.md#revision-6-packet-completion>)

## 修订 6 文件与验证

| 用途 | 字节数 | SHA-256 |
| --- | ---: | --- |
| [内存 WinPE](<../build/windows-touch-15035-0.2.1.0-r6/board/mocha-pe-r6.img>) | 269,516,800 | `b89e6d015c1087e8614abe8317c105366a0b28f9cad2b7dca8bdb24157bb62fa` |
| [原 TF 卡的桌面启动固件](<../build/windows-touch-15035-0.2.1.0-r6/desktop/mocha-tf-r6.img>) | 1,320,960 | `c56fa2f65b9c1478d840f90a4bb10f1b0240c88857c381c0bfdfe4e0a8d9947c` |
| [WinPE WIM](<../build/windows-touch-15035-0.2.1.0-r6/serviced/boot-r6.wim>) | 225,965,372 | `c40746ec7567dddfeafeddf2c19f0cf9356f38039b06323a79f709a49c1fdad4` |
| [桌面离线增量 ZIP](<../build/touch-desktop-upgrade-r6-NIH1XyG6/Mocha-Touch-Desktop-0210-r6.zip>) | 64,322 | `ef610b407e750f378853dbec49cc11a57eb67245164bb47901d41aacea33933e` |

PE 和桌面包使用相同的 ARM32 `Touch check R6`，SHA-256 为 `ebcd830f033de37896300920e924ae2137cc6a1ed3e402dd058594b7537b0e77`。两者使用已签发的 Windows 触控驱动 0.2.1.0。WIM 服务回执的 SHA-256 为 `fe71b3c5ded1e8d603a6653e97b9bc9ef85b021561885951b7160e5cc4912306`。[PE 打包回读](<../build/windows-touch-15035-0.2.1.0-r6/board/receipt.json>) · [桌面固件核验](<../build/windows-touch-15035-0.2.1.0-r6/desktop/verification.json>) · [WIM 服务回执](<../build/windows-touch-15035-0.2.1.0-r6/serviced/service.json>) · [桌面包成员比对](<../build/touch-desktop-upgrade-r6-NIH1XyG6/r6-comparison.json>)

**PE 和 TF 桌面固件各通过 63 组板级回放。** 在同一组输入中，复位后的 `P58=1` 保持到首个包头，`F60=0x80`。修订 5 停在 `stage 20 / rc -16`，向 TX FIFO 写入 0 次；修订 6 进入面板探测（`stage 14`），向 TX FIFO 写入 7 次，从模型地址 `0x20` 读回 `a5 5a 08 12 72`，事务返回 0。该笔 MTIB 的 `flags=0x27`；从 `Before` 到 `After`，`P58` 由 `0x00000001` 变为 `0x01020000`，`F60` 均为 `0x80`，`GPIO` 均为 `0x30`，`IRQ` 由 `0` 变为 `0xc0`。[PE 与修订 5 对照](<../build/touch-first-packet.cciFk6nI/verified-r6.json#L41-L123>) · [TF 同输入](<../build/touch-first-packet.cciFk6nI/verified-r6.json#L1859-L1883>) · [原始回放](<../build/touch-first-packet.cciFk6nI/r6-both.json>)

放宽首包检查没有把错误当作成功：组合读只收到前一个包的完成通知或缺少末包完成标志时，事务仍返回 `-110`（超时）。另用两份成品的 ARM 解码器回放 S7040 F12、LENS 1664T 原生 I²C 和 LENS 1066T HID，每型各产生按下、移动、抬起；两份成品也都通过了三种管脚状态的初始化回滚检查。以上是模拟寄存器和面板提供输入的结果，不是这台平板的实机触控结果。[异常完成用例](<../build/touch-first-packet.cciFk6nI/verified-r6.json#L264-L313>) · [三种面板与管脚回滚](<../build/windows-touch-15035-0.2.1.0-r6/panel-readback.json>)

## 修订 5 实机读数

修订 5 更换了 PE 和桌面板级固件，使用修订 4 的 Windows WIM、检查程序和 0.2.1.0 触控驱动。用户此前已用现有 TF 卡进入 Windows 桌面，原版桌面和修订 2 PE 均未响应手指。[修订 5 内存 WinPE](<../build/windows-touch-15035-0.2.1.0-r5/board/mocha-pe-r5.img>) · [上游设备树](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/arch/arm/boot/dts/tegra124-mocha.dts#L71-L137)

| 层级 | 约 14 秒时的屏幕读数 | 含义 |
| --- | --- | --- |
| 固件启动 | `stage 20 / rc -16` | 固件复位自己的 I²C4 控制器后，在 10 ms 等待截止时仍把包状态寄存器的位 0 判为 busy，返回 `-EBUSY`。 |
| 固件面板与轮询 | `none @00`、`EFI polls/new/errors 0/0/0` | 尚未选中面板，解码器完成了 0 次轮询，收到 0 个样本。 |
| Windows 设备 | `HID started 1/1`、`VHF D0` | Windows 启动了一个 HID 子设备，触控驱动处于 D0 电源状态。 |
| Windows 触控驱动 | `polls 35`、`errors 35`、`sent 0` | 驱动已尝试轮询固件 35 次，记录 35 个错误，成功提交的报告数为 0。 |

屏幕中的 EFI 计数来自固件解码器，Windows 计数来自驱动的固件读取。修订 4 的实机记录在约 21 秒处为 `stage 10 / rc -16`、`none @00`、`EFI polls 0`，Windows 显示 PnP `problem 0` 与 `HID started 1/1`。修订 5 将实机停点定位到包模式的等待分支。[EFI 计数](<check/firmware.c>) · [Windows 计数](<check/windows.c>)

| 修订 5 的 stage | rc | I²C4 检查停点 |
| --- | --- | --- |
| 18 | −110 | 发送和接收 FIFO 的清空请求未按时完成 |
| 19 | −110 | 主控制器影子配置的加载请求未按时完成 |
| 20 | −16 | 等待后，包状态寄存器仍报告 busy |
| 21 | −16 | 发送 FIFO 的空槽数未恢复到 8 |
| 22 | −16 | 接收 FIFO 仍有数据 |
| 23 | −16 | 发送和接收 FIFO 同时未就绪 |
| 24 | −5 | 包模式配置、时钟分频或中断屏蔽寄存器与预期不符 |

修订 5 先检查偏移 `0x58` 的 `PACKET_TRANSFER_STATUS[0]`，再按 FIFO 计数区分阶段 21–23。阶段 20 因此能定位最后一次空闲检查所走的分支，FIFO 原始值和 busy 的原因仍未知。[包状态和空 FIFO 的旧版回放](<../build/touch-controller-replay.SHuXXW9T/verified-r5.json#L44>) · [包状态和非空 FIFO 的旧版回放](<../build/touch-controller-replay.SHuXXW9T/verified-r5.json#L65>)

## 更新已经能启动的 TF 桌面

修订 6 的桌面固件从现有系统卡启动。要在桌面查看新的总线诊断，请使用修订 6 离线 ZIP，内含 0.2.1.0 驱动、R6 检查程序及还原到 0.2.0.0 的签包。**这次通过实测的原卡不用再安装驱动。** 下次冷启动时插着这张卡，直接执行第 2 步的 `fastboot boot` 命令，临时载入修订 6 桌面固件即可。以下安装步骤供触控仍为 0.2.0.0 的其他同版系统卡使用。不要把同为 0.2.1.0 的 SDMMC3 存储驱动当作触控驱动。无需重写整张卡。[桌面增量包](<../build/touch-desktop-upgrade-r6-NIH1XyG6/Mocha-Touch-Desktop-0210-r6.zip>) · [安装、查看状态和恢复说明](<../build/touch-desktop-upgrade-r6-NIH1XyG6/Mocha-Touch-Desktop-0210-r6/README.txt>)

1. 先备份重要资料。平板正常关机后，把 TF 卡接到 Windows 电脑并解压增量包。在解压目录打开管理员 Windows PowerShell 5.1。以下用 `E:` 表示卡上含 `Windows`、`Users` 和 `rtdeploy.id` 的分区，请代换为实际盘符。

   ~~~powershell
   .\Install-Touch.ps1 E:
   ~~~

2. 看到 `Queued touchscreen 0.2.1.0` 后安全弹出卡，插回平板，再从主机的 `mocha-uefi` 目录临时启动桌面固件。Windows 开机时执行排队的更新。到桌面后可直接试轻点和拖动。只有需要查看触点计数或总线读数时才需打开 `%ProgramFiles%\Mocha Touch 0.2.1.0-r6\TouchCheck.exe`。[修订 6 桌面固件](<../build/windows-touch-15035-0.2.1.0-r6/desktop/mocha-tf-r6.img>)

   ~~~sh
   fastboot -s YOUR_SERIAL boot build/windows-touch-15035-0.2.1.0-r6/desktop/mocha-tf-r6.img
   ~~~

3. 如需查看结果，正常关机后把卡再次接回电脑，运行 `.\Install-Touch.ps1 E: -Action Status`。检查 `Begin=0.2.1.0`、`DriverVersion=0.2.1.0` 和最后的 `Result=0x00000000`。需要恢复旧触控驱动时使用 `-Action Restore`，再启动一次。该增量包供本项目已经启用开发签名的 15035 系统使用。[原系统卡说明](<../windows-desktop/TF-15035-0.2.1.0.md>)

## 修订 5 的文件校验与模型验收

| 用途 | 字节数 | SHA-256 |
| --- | ---: | --- |
| [内存 WinPE](<../build/windows-touch-15035-0.2.1.0-r5/board/mocha-pe-r5.img>) | 269,516,800 | `39d909c0a736588fd4d9fed45c8eb807c4c647d609503694129be10c1634fba0` |
| [原 TF 卡的桌面启动固件](<../build/windows-touch-15035-0.2.1.0-r5/desktop/mocha-tf-r5.img>) | 1,320,960 | `0b8828e98e451a43e02a8808fcbda6f477837ef1c1ce4acb1ba608b37c3f0e93` |

两份镜像的实算摘要均与发布回执一致。PE 中的 GPT 磁盘和 Windows WIM 与修订 4 逐字节相同。WIM 的 SHA-256 为 `4bdb604bb9d67300bebaa7dca8d97cb829fbc1360a03cd32c3d341b4a61e84b5`，内置检查程序和 0.2.1.0 的 INF、SYS、CAT 摘要也与修订 4 相同。桌面增量 ZIP 的 SHA-256 为 `23958a8c0e4d9b2a7d7720b6d00ba979f2f5baaadb71933d2fee62d7e87490d7`。[PE 打包与回读](<../build/windows-touch-15035-0.2.1.0-r5/board/receipt.json>) · [桌面固件核验](<../build/windows-touch-15035-0.2.1.0-r5/desktop/verification.json>) · [桌面 ZIP 签包检验](<../build/touch-desktop-upgrade-2glgml2e/verified-r4.json>)

两份成品的 ARM 指令各回放了 38 组 I²C4 寄存器状态。板级固件复位自己的控制器后，如果普通模式 busy 位一直为 1、包模式 busy 位为 0、FIFO 为 `0x80`（发送空槽 8，接收条目 0），修订 4 返回 `stage 10 / rc -16`。同一输入下，修订 5 进入面板探测 `stage 14 / rc 0`，成功发包并读回模型提供的 5 字节。若包模式 busy 位一直为 1，修订 5 等待 10 ms，报告 `stage 20 / rc -16`。包忙位或 FIFO 在第 10,000 µs 恢复可通过，在第 10,001 µs 恢复则已超时。修订 5 实机命中了阶段 20。模型给出了完整输入，实机照片记录了分支结果。[修订 4 成品回放](<../build/touch-controller-replay.SHuXXW9T/verified-r4.json#L24>) · [修订 5 成品回放](<../build/touch-controller-replay.SHuXXW9T/verified-r5.json#L24>) · [截止时间用例](<../build/touch-controller-replay.SHuXXW9T/verified-r5.json#L251>)

主机另以 Synaptics S7040 F12、原生 I²C maXTouch 1664T 和 OEM HID maXTouch 1066T 三种模拟面板验证从寄存器到 HID 的报告链，三者均产生按下、移动和抬起。平台的寄存器、ARM 链接和设备树检查也已通过。修订 5 实机在这个报告链开始之前就停在阶段 20，面板型号仍未知。[三面板报告链测试](<tests/test_report_chain.py#L17>) · [平台验证程序](<../touch-platform/verify_platform.py>)

## 修订 4 的实机与模型记录

修订 4 实机照片给出了约 21 秒时的 `stage 10 / rc -16`。下列回放和 Windows 模型记录对应当时的 PE、桌面固件和签包。[修订 4 PE](<../build/windows-touch-15035-0.2.1.0-r4/board/mocha-pe-r4.img>) · [修订 4 PE 与内置 Windows 文件回执](<../build/windows-touch-15035-0.2.1.0-r4/board/receipt.json>) · [修订 4 桌面固件](<../build/windows-touch-15035-0.2.1.0-r4/desktop/mocha-tf-r4.img>) · [修订 4 桌面固件验收](<../build/windows-touch-15035-0.2.1.0-r4/desktop/verification.json>)

- 固件按 Mocha 的 DDC 引脚配置恢复 I²C4 两条线的接收位。两份成品均在板级模型中验证了正常接管、拒绝不兼容的锁定位，以及出错时恢复两页寄存器。[上游引脚配置](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/arch/arm/boot/dts/tegra124-platforms/tegra124-mocha-pinmux-e1780.dtsi#L567-L585) · [两份镜像的指令回放](<../build/windows-touch-15035-0.2.1.0-r4/panel-readback.json>)
- Synaptics S7040 自行复位时，固件恢复已识别的中断和报告设置。复位时若已有手指按下，先向 Windows 送出一次抬起，再接收后续触点。[RMI 解码](<mocha_touch_decoder.c>) · [寄存器恢复](<../touch-platform/mocha_touch_packet.c>)
- 对原生 I²C 和 OEM HID 两种 maXTouch 传输，固件识别小米 LENS 已验证的手势待机配置，恢复正常触点报告。旧桌面固件在相同状态下两种传输均无触点，修订 4 的两份成品均读到按下和抬起。[上游恢复流程](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/input/touchscreen/atmel_mxt_ts.c#L3846-L3905) · [旧版对照](<../build/mipadlinux-atmel-review/r3-desktop.json>) · [新版 PE](<../build/mipadlinux-atmel-review/r4-pe.json>) · [新版桌面固件](<../build/mipadlinux-atmel-review/r4-desktop.json>) · [两款面板的内核配置、寄存器写序与成品对照](<../build/mipadlinux-atmel-review/REVIEW.md>)

修订 4 的原生 ARM32 Windows 15035 WinPE 使用成品中相同的 WIM、驱动和检查程序，通过 S7040 寄存器模型冷启动。观察到两次无人操作的完整诊断页后才开始送入面板报告。48 个 F12 样本使窗口记录到 4 次轻点和 4 次拖动，VHF 成功提交 92 份报告，Windows 记录 8 次按下、76 次移动、8 次抬起。窗口的注入事件计数为零。板上的同版 PE 在诊断窗口显示了上文的阶段 10 停点。[无人操作的初屏](<../build/touch-pe-acceptance.RUiJPPpb/native-3qm4jtu9/idle-first.png>) · [手势后的诊断页](<../build/touch-pe-acceptance.RUiJPPpb/native-3qm4jtu9/post-registers.png>) · [同次原生记录](<../build/touch-pe-acceptance.RUiJPPpb/native-3qm4jtu9/result.json>)

桌面增量包另在隔离的 ARM32 WinPE 15035 内对已启动的设备执行一次升级和一次恢复。系统先选择 0.2.1.0 再恢复为 0.2.0.0，两次均启动 HID 设备，Windows 读回的驱动文件与对应签包一致。[升级和还原的 Windows 记录](<../build/touch-desktop-upgrade-2glgml2e/verified-r4.json>)

## 修订 2 的 Windows 15035 模型验证记录

S7040 寄存器模型在 I²C 上发出四组单指轻点和划动。QEMU 以 ARM 指令数推进来宾时钟（`-icount shift=0,align=off,sleep=off`）。修订 2 镜像内的 WinPE、已签名驱动和检查程序处理了这些输入，窗口显示 4 次点击、4 次拖动，最后一笔留下连续的斜线。原始窗口日志中，指针 2、4、6、8 各完成一次点击，指针 3、5、7、9 各以同一编号完成按下、移动和抬起。[Windows 窗口截图](<../build/touch-15035-window-trace/instruction-clock-20261128T111505785128Z/qemu-simulated-s7040-labelled.png>) · [同次窗口手势日志](<../build/touch-15035-window-trace/instruction-clock-20261128T111505785128Z/guest-memory-events.log>) · [复验参数与哈希](<../build/touch-15035-window-trace/instruction-clock-20261128T111505785128Z/report.json>) · [模型与解码器版本](<../build/touch-15035-panel-model/firmware.json>)

在普通 TCG 时钟的对照中，原始 HID 报告的扫描间隔中位数为 312.5 毫秒。Windows 在多数单点按下后约 109 毫秒就报告抬起，最终记录了 177 对按下和抬起，没有指针移动。平板上的持续拖动和实际报告间隔仍需用手指验证。[原始 HID 和窗口消息统计](<../build/touch-15035-window-trace/native-run/window-trace-summary.json>) · [驱动报告和 Windows 入队时间对照](<../build/touch-15035-native/submit-trace/window-clock-comparison.json>)

修订 2 内置的 WinPE 在 ARM32 来宾中从默认启动项自动进入检查窗口。WinPE 初始化、两个证书库导入、驱动加载和设备检查均返回 0。Windows 为 `ACPI\MCHA0001` 绑定了已签名的驱动，并启动了 HID 触摸屏子设备。在对照运行中，固件发送了来源编号 127 的测试样本，驱动按设计过滤，窗口的点击和拖动计数都停在 0。[自动安装画面](<../build/touch-15035-native/board-wim-r2-logs/console.png>) · [对照窗口](<../build/touch-15035-native/board-wim-r2-logs/gui.png>) · [Windows 原始日志](<../build/touch-15035-native/board-wim-r2-logs/guest-evidence.zip>)

同一发布签包在 ARM32 WinPE 的开发测试启动项中启动了触控源、VHF 和 HID 子设备，三层的设备问题码均为 0。系统枚举出一个触摸屏，HID 使用页 `0x0D`、用途 `0x04`，读取功能报告得到单指上限。相同签包在默认签名策略下返回设备问题码 52，虽然 `drvload` 也返回 0。原生微软 SignTool 也核验了 SYS 内嵌签名、CAT 签名和 INF、SYS 两个目录成员。[开发签名下的原生记录](<../build/touch-15035-native/development/report.json>) · [默认策略对照](<../build/touch-15035-native/stock/report.json>) · [Windows 信任策略](<package/NATIVE-WINTRUST.json>) · [微软 SignTool 的 SHA-256 校验记录](<package/WDK-SHA256-15035.json>)

## 0.2.1.0 的启动与触控回归

两款小米 LENS 面板的原厂配置都用 `0x20 0x09 0x19` 作为 T7 扫描参数。将三个字节初始化为零、给旧版和新版 ARM 解码器输入完全相同的手势时，旧版在原生 I²C 和 HID 两种传输上都收到了零个触点。新版按原厂恢复顺序写入缺失的参数，回读正确后，在两种传输上分别得到按下 (384, 2047)、移动 (1535, 512) 和抬起。已有有效扫描间隔的面板保留其配置。此项覆盖的是面板休眠这一种可复现的无输入状态。实机面板型号由检查窗口中的控制器地址和模式识别。[同条件 ARM 固件前后对照](<../build/touch-maxtouch-wake-r3/result.json>) · [回放程序](<../build/touch-maxtouch-wake-r3/compare.py>) · [寄存器到 Windows HID 报告的测试](<tests/test_report_chain.py>)

新版检查程序打开后自动刷新。先观察 `Firmware` 和 `EFI polls / new / errors`，再轻点和划动。`new` 随手指增长表示固件已读到新触点。`VHF sent/fail`、`Mocha raw HID`、`Mocha PT_TOUCH` 和顶部两项完成计数显示触点继续经过了哪些 Windows 层。如果完全没有反应，用手机拍下包含窗口标题和上述各行的整屏即可。[固件诊断字段](<check/firmware.c>) · [实际窗口事件与计数](<check/touch_check.c>)

## 硬件和实现

原版 Windows 15035 的 ARM32 HID 解析器在指令回放中接受了驱动的触摸屏描述符，并解析了按下、移动和抬起报告。板级寄存器模拟覆盖 S7040、maXTouch 原生与 HID 两种传输，均得到按下、移动、抬起三个连续序号及预期竖屏坐标。[Windows HID 解析回归](<vhf/tests/target_15035.py>) · [从板级寄存器到 HID 的回归](<tests/test_report_chain.py>)

平板有 Synaptics S7040（RMI4，I²C 地址 `0x20`）和 Atmel maXTouch（I²C 地址 `0x4a`）两种板级配置。固件在 Tegra124 I²C4 上识别控制器，解码坐标并按竖屏方向发布。Windows 驱动使用系统自带的 KMDF 1.21 和 VHF，在一次读取与上报结束后请求 20 毫秒的轮询延时，实际读取间隔取决于 Windows 调度。用户已在内存 PE 和原卡桌面分别确认实指轻点、拖动；没有报告这台平板的控制器型号。[控制器解码器](<mocha_touch_decoder.c>) · [板级接线与供电](<../touch-platform/README.md>) · [固件构建](<../windows-desktop/touch-board/build_firmware.py>)
