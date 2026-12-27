# 右声道无声：声道路由离线核对（2026-12-22）

状态：【离线】只读核对，没有改任何源码或构建。结论：**纸面上没有找到左右不对称的地方，原因未定位。**

## 起因

【真机】`../2026-12-22-audio-amp-cold-field.json`：机主听到左扬声器有声、右扬声器无声（播放的是系统提示音）；两颗功放状态寄存器相同（`0xd05f`），输出级开、软静音关。

## 对照的原厂资料

| 文件 | SHA-256 |
|---|---|
| `build/windows-avwifi-15035/audio/ref/audio.mocha.xml` | 4a21ff208c2c65e65d17372f4e052d442e54dbf927c82a7e0fb321786d49f44c |
| `build/windows-avwifi-15035/audio/ref/rt5671.c` | dd8b29f80d1b17776cd9011eb6a3467509ce7a5fd14549a494c3cf2478fb3263 |
| `build/windows-avwifi-15035/audio/ref/rt5671.h` | 8698e323431260c38c1c2a3f8b31918c5fa6ae0bf0f0b3e4ff703c4671a052ef |
| `build/windows-avwifi-15035/audio/ref/tfa98xx.c` | f1edc87f3e242e27c44dc81abb56c51f7eaa302ffb4bc0141784243016132921 |

驱动侧是带全部补丁的暂存源码 `audio-speaker/codec.c` 的 `RealtekOn` 和 `PrepareAmp`（由 `../audio-amp-cold/build.py` 的 `stage()` 生成）。

## 逐项结果

XML 的 `speaker` / `on` 通路要求的控件，和驱动写的寄存器：

| XML 控件 | 寄存器位（rt5671.h） | 驱动 | 左右是否对称 |
|---|---|---|---|
| DAC L2 / R2 Mux = IF1 DAC | `0x1b` 位 6:4、2:0 = 0（默认 `0x0011`） | `Change16(0x1b, 0x77, 0)` | 是 |
| IF1_DAC2 时隙 | `0x79` = `0x0101`（init_list，"enable IF1_DAC2"） | init 表里有 `{0x79,0x0101}` | 是（L←时隙 0，R←时隙 1） |
| DAC2 Playback Volume = 175 | `0x1a` = `0xafaf` | `Put16(0x1a, 0xafaf)` | 是 |
| Mono DAC MIXL DAC L2 = 1；MIXR DAC R2 = 1；MIXR DAC L2 = 0 | `0x2b` 位 12、4 清零；位 2 保持 1（默认 `0x5454`） | `Change16(0x2b, 0x1050, 0x0040)` | 是 |
| Mono ADC L1/R1 Mux = Mono DAC MIXL/R；MIXL/R ADC1 Switch = 1 | `0x28` 位 12、4 = 0；位 14、6 清零 | `Change16(0x28, 0x5050, 0)` | 是 |
| 单声道 ADC 混音器上电时解除静音（rt5671_mono_adcl/r_event） | `0x1d` 位 15、7 清零 | `Change16(0x1d, 0x8080, 0)` | 是 |
| IF2 ADC Mux = IF_ADC2 | `0x2f` 位 14:12 = 1，位 9:8 = 0 | `Change16(0x2f, 0x7300, 0x1000)` | 是 |
| 电源 | `0x61` I2S1、I2S2、DAC_L2、DAC_R2；`0x62` ADC_MF_L/R、DAC_MF_L/R | `0x61` 置 `0xc0c0`，`0x62` 置 `0x6600`；真机读回 `0xc0c0`、`0x6601` | 是 |
| Left/Right Spk Input Channel Mux = Left / Right | 功放寄存器 4 位 4:3（tfa98xx.c：Left=1，Right=2） | 左 `0x88ab`（01），右 `0x8893`（10）；真机读回相同 | 各取一声道，符合 XML |

Tegra 侧真机读回：APBIF 和 I²S0 的 CIF 都是 2 声道 16 位（`0x00113300`、`0x00113304`）。

## 没有核对或不能确定的

- 编解码器的路由寄存器（`0x1b 0x1d 0x28 0x2b 0x2f 0x79`）没有在真机上读回过，只知道写入没有报错。
- XML 里两颗功放之间还有"增益声道"互连（Left Spk Gain Channel Mux = Right，Right = Left，Output Channel Mux 各不相同）。驱动的寄存器 4、`0x0a` 取值与读回一致，但这条互连在硬件上怎么走、对右侧出声有没有影响，我不清楚。
- 播放内容本身是否两个声道都有信号，没有验证。
- 右扬声器或其连接是否完好，没有验证（安卓下是否正常，机主没有说）。

## 能区分原因的下一步

1. 机主在 Windows 声音设置里用扬声器"测试"（先左后右各响一声），并播放一段连续音乐：
   - 右声道的测试音两边都不响：右功放或右喇叭这一侧不出声。
   - 右声道的测试音从左喇叭出来：声道被混到了一起。
2. 下一版记录里读回上面那几个编解码器路由寄存器，并记录每次启动的耗时和启动/恢复次数（卡顿的线索）。
