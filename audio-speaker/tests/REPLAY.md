# Mocha Windows 15035 ARM32 扬声器回放

在项目根目录执行以下命令。此次复验使用本机 Python 3.12.3、Unicorn 2.1.4 和 pefile 2023.2.7。入口校验交付件和同次链接映射的 SHA-256，九个场景分别加载一份新的驱动映像。所有断言通过后生成 JSON 和双声道 WAV。[未签驱动](../../build/windows-avwifi-15035/audio-windows/unsigned/MochaAud.sys) · [链接映射](../../build/windows-avwifi-15035/audio-windows/MochaAud.map) · [回放入口](replay_audio.py)

```sh
python3 -B audio-speaker/tests/replay_audio.py
sha256sum build/windows-avwifi-15035/audio/arm-audio-{replay.json,i2s0.wav}
```

驱动 SHA-256 为 `b501a517850c0210c6cdfb81f52f3c519bbc5fb65d1abd235af940717ce8c253`。程序从 PE 的 `AddressOfEntryPoint`（Thumb 地址 `0x0040a001`）进入 `GsDriverEntry`，经实际注册的 AddDevice、StartDevice 和 WaveRT 虚表调用。它从 Wave 公布的渲染引脚取得数据范围，创建通知流并向其 HAL 公共缓冲区写入 PCM。ARM 代码负责启动外设、提交描述符、读取游标、服务中断和发送通知。每个被观察函数的实际地址及命中次数见报告的 `arm_entries`。[加载器与 Windows 接口模型](arm_audio_host.py) · [WDK PortCls 虚表](../../.deps/wdk-rs5/Include/10.0.17763.0/km/portcls.h#L2538) · [执行报告](../../build/windows-avwifi-15035/audio/arm-audio-replay.json)

## 本次执行

| 场景 | ARM 代码返回值 | 观察结果 |
| --- | --- | --- |
| 正常资源、身份与 DMA | `0x00000000` | Topology、Wave 注册，13 个重排资源按翻译地址映射。48 kHz、S16LE、双声道流进入 RUN。另测到 44.1 kHz 格式、第二个并发流和分配缓冲区前的 RUN 各自被拒绝。 |
| 原始 IRQ 137（要求 136） | `0xc0000182` | StartDevice 退出，映射与端口数均为零。 |
| 持有 I²C1 命名事件，或已有使用者启用 CH0、APBIF0、I2S0 | 四次均为 `0x80000011` | 各夹具独立执行，音频数据块写入和 I²C 数据包均为零，原有外设启用位保持。 |
| 右 TFA 身份低字节改为 `0x81` | `0xc0000059` | 身份检查拒绝，两个地址均未收到功放编程写入。 |
| 右 TFA 身份寄存器读取 NACK | `0xc000000e` | 包控制器置 NACK 位，RUN 退出，零帧、零通知。 |
| CH0 正常接受配置但设备请求无进展 | `0xc00000b5` | 在 5 ms 后取基线，再观察 12 次 2 ms；缓冲区读取、I²S 帧、通知均为零。两颗功放均未开输出，分别确认 PWDN 后才关闭 RT 串行时钟。 |

- 成功场景在 12,288 字节环内放置 3,072 个帧，左声道为正、右声道为负，各自以不同步长变化。驱动传入的 HAL 逻辑地址解析到同一环的实际 guest 内存。模型按驱动编程的 CH0 地址以 16 字节突发取数，向 `0x7030000c` 写入 8,904 个双声道帧。I²S0 输出 8,894 个帧，STOP 前 FIFO 留存 10 帧。按顺序拼接 I²S 输出和 FIFO 尾部，逐字节等于 APBIF 输入。
- 右、左身份夹具使用不同高字节，按总线顺序读到 RT `10ec/5671`、左 `0x34:0180`、右 `0x37:0280`。两颗 TFA 在各自地址收到 OEM boot 与 ROM patch 的 1 和 28 条写事务。每侧四组参数按实际地址、模块及参数索引逐字节核对，并观察回读。扬声器模型及预置分左右，两个厂 EQ 文件内容相同。[固件摘要](../profiles.py#L9) · [原厂扬声器路由](../../build/windows-avwifi-15035/audio/ref/audio.mocha.xml#L53)
- RT 的 AIF1 → DAC2 → 单声道混音器 → AIF2 路由和 TFA 的 DATAI1、CHS12、CHSA 按寄存器解码。左 `I2SREG=0x88ab`、右 `0x8893`，分别选 slot 1、2（CHS12 编码）。模型逐帧检查了两个启用窗口内每侧全部 8,222 个输入样本。首组为左 `6621, 6730, 6839` 和右 `−22322, −22573, −22824`。WAV 保存的是 I²S0 在功放处理前的全部数字帧。[I²S0 捕获](../../build/windows-avwifi-15035/audio/arm-audio-i2s0.wav)
- 八个完成段的环偏移依次为 `0, 4096, 8192, 0, 4096, 8192, 0, 4096`。八次硬件 EOC 各进入一次注册的 ISR、DPC 和 WaveRT 通知。第一次 EOC 挂起和送达后读得相同的播放/写入游标 `4056/4112` 字节。两次回绕后为 `4856/4912`，暂停 50 ms 期间游标、帧和通知数保持，恢复后为 `6200/6256`。STOP 后为 `0/0`，两个 TFA 的 SYS_CTRL 为 `0x8265`，静音打开。左、右 PWDN 回读分别出现在第 440、445 个 I²C 包，RT 串行时钟在第 446 个包关闭。

## 模型依据与边界

- Windows 侧提供原始与翻译 CM 资源列表、公共缓冲区和 MDL、PortCls 外部方法、命名事件及可控的 IRQ/DPC 投递。驱动在 guest 中运行，代码段取自交付 PE。IRQ、锁和 DPC 在单线程中按指定顺序执行。这项回放覆盖所列状态切换，真实 Windows 15035 的 PnP、HAL/IOMMU 映射、缓存一致性、抢占和中断延迟仍需系统验证。[ARM 宿主](arm_audio_host.py) · [ACPI 资源](../AUD0.asl#L12)
- Tegra 模型实现 CH0 当前/下一传输段、WCOUNT/residue、W1C EOC、暂停、AHB/APB 宽度、PACK16、FIFO 和 XBAR。请求阈值取驱动写入值，FIFO 深度选 16 个 32 位字，突发在一个模型步内完成。I²S 以立体声时隙记录，物理线上的 BCLK 边沿、亚突发竞争及 FIFO 延迟并未测量。[外设模型](speaker_model.py) · [APBDMA 双缓冲](../../build/windows-avwifi-15035/audio/ref/tegra20-apb-dma.c#L448) · [APBIF 格式](../../build/windows-avwifi-15035/audio/ref/tegra30_ahub.h#L144) · [I²S 播放 CIF](../../build/windows-avwifi-15035/audio/ref/tegra30_i2s.c#L626)
- I²C1 模型消费三个包头、长度、方向、重复 START、FIFO 和完成/NACK 状态。两颗 TFA 独立保存寄存器和 DSP 参数，确认、时钟就绪和正常电源状态由模型生成。ROM 指纹及 MTP 校准有效位是夹具输入。模型核验线上补丁字节和 RPC 写入/回读顺序，CoolFlux 补丁执行、EQ、保护算法、模拟增益及实际扬声器响度和左右接线须由实机确认。[Tegra I²C 包](../../build/u-boot-src/drivers/i2c/tegra_i2c.c#L144) · [厂侧 RPC](../../build/windows-avwifi-15035/audio/ref/tfa98xx.c#L421) · [功放时隙位](../../build/windows-avwifi-15035/audio/ref/tfa98xx.h#L607) · [板上三颗器件连接](../../build/windows-avwifi-15035/audio/ref/tegra_rt5671.c#L490)
- 夹具采用 13 MHz 振荡器，按 RT5671 PLL 和两个接口的分频寄存器计算得到 48004.150390625 Hz。样本调度和 WAV 标签采用标称 48000 Hz。该数值是寄存器推算，实机晶振、PLL 锁定、串行频率和持续正常出声尚待测量。[Tegra 音频时钟](../../build/windows-avwifi-15035/audio/ref/tegra12_clocks.c#L6846) · [RT5671 PLL](../../build/windows-avwifi-15035/audio/ref/rt5671.c#L3640) · [接口分频](../../build/windows-avwifi-15035/audio/ref/rt5671.c#L3389)

单次运行只写上述两个证据文件。回放代码、寄存器模型和本文集中在本测试目录，所有设备地址均由 Unicorn 映射到进程内。
