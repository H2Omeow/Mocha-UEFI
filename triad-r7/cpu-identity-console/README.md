# Mocha：在独立 RAM 会话里查看 Windows 读到的 CPU 名称

这份[被动 CPU 名称镜像](<../../build/windows-triad-r7/ram-passive-cpu-identity-console-1/mocha-triad-passive-cpu-identity-console-1.img>)让 Windows 15035 的实际读数能显示在平板的数字菜单里。它沿用[上一份候选的 CPU0 固件](<../cpu-smbios-identity/README.md>)，不放行 CPU1–3，也不改变 GK20A 或扬声器驱动。**还没有在平板上启动本镜像；当前真机证据仍只有 CPU0 的绑定运算。**

大小：269,516,800 字节。整镜像 SHA-256：

~~~text
8bef76116173e3aa9d299a98ed89c033dc58455de6b1f9449a2b71264bca66df
~~~

## 下次自愿测 CPU 时

1. 当前 PE 不会自行更新。若还需要当前会话的 RAM 日志，先保留现场，不要重启。只在机主确认原 TF 卡已取出、唯一目标是 Mocha 且整镜像散列相符时，才从原厂 fastboot 做一次临时 RAM 启动。目标不唯一、访问被拒或现有策略拒绝时停止。不写分区、不安装、不改安全策略。
2. 在主菜单按 **4 + Enter**（Details），再按 **1 + Enter**（CPU）。记录同一页的 `cpu.arch=… active_logical=…`、`cpu.windows_name=…` **或** `cpu.windows_name_status=…`，以及 `cpu.native_level=… native_revision=…`。原菜单 9 和早先的 CPU 身份镜像都没有能输出名称的读取器，重复它们不能补回这行。
3. 报告每七行暂停，先拍首屏；需要后续行时按 Enter，提示处按 **0 + Enter** 返回主菜单。同一会话可从 **7 Logs** 再看 CPU 清单；重跑同一检查会覆盖其 RAM 日志。此项不需要运行声音或 GPU 菜单。

| 屏上结果 | 判读 |
| --- | --- |
| `cpu.windows_name=NVIDIA Tegra K1 (ARM Cortex-A15)` | 若真机实际显示，说明当次 Windows 注册表的型号与固件预期一致。不是四核已上线的证据。 |
| 其他名称、空名称、`Not Available` 或 `cpu.windows_name_status=…` | 原样记录，不以固件字符串补齐。状态 2 是找不到键或值，5 是拒绝访问，234 是缓冲区不足。|
| `inventory.cpu=0 display=2`，同时有 `dxgi.unavailable=1` 和 `probe.exit=2` | CPU 清单步骤返回 0；合并退出码 2 来自显示检查。它既不否定已输出的 CPU 读数，也不证明型号或 GPU 绘制通过。若没有这些行，不单凭退出码判断。 |
| 菜单报告校验失败、`[triad] native_exit=NA` 或没有 CPU 行 | 没有可用的 CPU 名称结果。记录屏幕的原始提示；不跳过散列校验。 |

主菜单 **1 CPU cores** 是另一项：它会执行绑定运算而不读取型号。即使结果是 `cpu.scheduled_logical=1 all_windows_active=yes`，意义也只是一个 Windows 活动核通过。四核验收仍需同一次真机启动中 CPU0、1、2、3 各自执行并通过绑定工作负载。

## 已核对的范围

- [成品读回](<../../build/windows-triad-r7/ram-passive-cpu-identity-console-1/verification.json>)与上一份 CPU 身份候选比较：固件逐字节相同；12,536 个 WIM 文件中，有 12,534 个内容相同，只换了读取器与菜单。新旧菜单均从汇编重链得到原字节；编译输出中仅 CPU 读取器的 SHA-256 字符串及其符号名不同。18 条校验记录的路径、组和表项位置不变。没有改启动配置、存储策略、触摸或声卡签名包。
- [读取器](<../../cpu-gpu-check/cpu.c#L59>)在 inventory 模式下以只读方式查询中央处理器 0 的 `ProcessorNameString`，另外输出 Windows 返回的级别和修订号。不把型号写入注册表，也不按固件声明推算活动核数。[13 项原有及 9 项针对性测试](<reader-proof.json>)覆盖正常名称、占位符、缺失、拒绝、缓冲区不足，以及活动核数与固件声明不同的情况。
- [四次从 ARMNT 程序入口到退出的测试](<cli-proof.json>)使用同一读取器二进制、模拟 Windows 接口。三个 CPU0 清单用例（名称存在、缺失、拒绝）都先输出名称或错误、再输出级别与修订号；模拟缺少 DXGI 时均以 2 退出。独立的 CPU0 绑定用例以 0 退出。记录的是进程输出，不是真机名称、核数或听测。
- [21 组固件到控制台输出的离线对照](<../cpu-name-flow/README.md>)进一步检查了名称来自哪里：对同一读取器，现场固件不设置型号，候选固件可使 15035 写入完整型号供它读出。已有旧值、写入被拒和读取被拒的结果不同。主机测试不能替代现场屏幕。

从 Mocha 项目根目录可只读复核成品及这些测试，不需要连接设备：

~~~sh
/usr/bin/python3 -B triad-r7/cpu-identity-console/build.py --verify 8bef76116173e3aa9d299a98ed89c033dc58455de6b1f9449a2b71264bca66df
/usr/bin/python3 -B triad-r7/cpu-identity-console/reader_test.py --verify
/usr/bin/python3 -B triad-r7/cpu-identity-console/cli_test.py --verify
/usr/bin/python3 -B triad-r7/cpu-name-flow/check.py --verify
~~~
