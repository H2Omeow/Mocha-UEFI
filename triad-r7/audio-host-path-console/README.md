# 菜单 9：Windows PE 控制台回显修订

这是针对“已进入 PE，按 9 + 回车后没有可见输出”的独立 RAM 候选，不是新的音频驱动。平板上原来那次没有取得退出码或日志，不能把它判为输入丢失、声卡故障或查询超时。[现场步骤](<../PASSIVE-FIELD.md#L33>)。

## 按键到报告

- [叠加构建](<overlay.py>)保留原版来源并校验其摘要，只在临时树里生成新版。启动停在控制台；主菜单和 Details 的 9 进入同一处理函数，菜单 7 仍可主动打开日志。其他子进程使用原来的等待方式。
- [控制台处理](<menu.h>)先输出 `[9] Accepted: host path.`，再检查 RAM 条件和日志。启动原生读取器前另有提示；单次子进程等待拆为 5 秒一段，最多 30 秒。只有超时未返回的等待段才报进度。读取器自己报告的 `AUPATH TIMEOUT rc=23` 和外层的 `[9] STOP stage=reader_deadline` 不是同一种结果，后者没有原生报告。
- 只有新建的单链接 RAM 日志、程序哈希、实际退出码、原生正文/末行、启动器页脚写入均通过检查，才将原始字节直接显示在控制台。报告缓存独立于菜单的共用哈希缓冲区；再次选择重显同一份内容，不再采样。不提交旧文件、截断输出或报错时的部分数据。失败显示阶段，只在取得有效系统错误时附 `win32=`。

## 产物与复核

[新镜像](<../../build/windows-triad-r7/ram-passive-audio-host-path-2/mocha-triad-passive-audio-host-path-2.img>)：269,516,800 字节；SHA-256 `79aba4c268166f93c5be8091edf71b562d126641827d1041c29a4df8a653e3ff`。[核验回执](<../../build/windows-triad-r7/ram-passive-audio-host-path-2/verification.json>)。对原菜单 9 和新版逐文件解包比对：12,536 个 WIM 文件中只有菜单有变化。新菜单 SHA-256 `8ea27c65155b4517de37223b5f7db3f7ea9b431d7b57208c0b75cc78175810b0`；原音频读取器 SHA-256 `c36bf0708e4b3434227f721e3d55dbce891471d9ff207e3718c4808eac639ffb`。EFI、BCD、固件、签名驱动、注册表和存储保护不变。

[回显与等待回归](<test_console.py>)用主机编译的实际处理函数、输出函数和启动器，模拟 Windows 句柄、文件及等待。77 组均含两次菜单选择；其中 12 份原生输出由同一 ARM32 读取器在受控输入下生成，逐字节核对控制台正文、退出码和再次显示。覆盖无等待、等待进度、原生超时、外层超时、启动失败、旧日志、截断、短写、最大报告等。不是 Windows 实机或发声测试。

[输入与菜单回归](<test_dispatch.py>)把同一套触摸键盘和两版菜单的实际代码分别运行 6 组用例。原版读到 9 后至采集前没有控制台输出；v2 在检查 RAM 环境前就回显。它也检查 Details 中的 9、无效输入、原有菜单和读取失败。Windows 行输入与采集是模拟的，不能据此认定当时平板的焦点或停顿位置。

在项目根目录（mocha-uefi）复核，不启动平板或虚拟机：

~~~sh
/usr/bin/python3 -B triad-r7/audio-host-path-console/test_dispatch.py
/usr/bin/python3 -B triad-r7/audio-host-path-console/test_console.py --native
/usr/bin/python3 -B triad-r7/audio-host-path-console/build.py --verify \
  --expected-menu-sha256 8ea27c65155b4517de37223b5f7db3f7ea9b431d7b57208c0b75cc78175810b0 \
  --expected-sha256 79aba4c268166f93c5be8091edf71b562d126641827d1041c29a4df8a653e3ff
~~~
