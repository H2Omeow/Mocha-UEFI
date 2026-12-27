# R6 固件的点屏路径【离线】

缘由：[field-3.json](field-3.json) 里，从 App 启动 R6 后，屏幕和背光立即熄灭，之后没有任何画面。用户要求“先离线查”R6 是怎么点亮屏幕的。本文只读源码和符号表，没有连接平板。

## 依据

| 来源 | SHA-256 |
|---|---|
| R6 符号表 `build/windows-touch-15035-0.2.1.0-r6/desktop/firmware.nm` | `a03de8430e772dd4134a69377b3d338a5d13c06abc5de809035f2de8ea4ddb18` |
| `mocha-chainload.config` | `d66ae162c02345d3f4b253be159b90834864d80ad2326dc189be99f36ace6453` |
| `build/u-boot-src/configs/mocha_defconfig` | `957f4095b62995c7666a05b52db6e0426057cb0308926e4acf20ddc4499167b4` |
| `build/u-boot-src/arch/arm/dts/tegra124-xiaomi-mocha.dts` | `817b165349a7242fafbd09e0ae4ed39ff39feccfc8ea27589ae388a384e6decb` |
| `build/u-boot-src/drivers/video/tegra/dc.c` | `3b8bf8e6cc377c1aa975b50bf4957e338e9dfc05115b02c8fe39506568bb356c` |
| `build/u-boot-src/drivers/video/tegra/dsi.c` | `50873cc37b41d4da224af1a8b47612a73838ed77f2ca271fbd8be40a054b9969` |
| `build/u-boot-src/drivers/video/tegra/host1x.c` | `848509a3c76be979c5351be854d76322c1350fe98222a31146274128a9bc2402` |
| `build/u-boot-src/drivers/video/sharp-lq079l1sx01.c` | `444aefd34b4b67d8b78559afd53fd12440cb55fa0694c568305e3f04b032ab01` |
| `build/u-boot-src/drivers/video/lp855x_backlight.c` | `e280ca2a1736d201a4061091c7c2ca3d94380b9fc7370e40a41499e1684c948c` |
| `build/u-boot-src/include/configs/tegra-common-post.h` | `6cab0a4bdb252ca9c2a3e101e7dc5f12a115c83a5b169c13a52613a573f64585` |

**限制：** `build/u-boot-src` 是源码树现在的状态，没有核对它和 R6 构建时是否逐字节相同。不过 R6 的符号表证实，下面提到的驱动都编进了 R6。

## 结论

**1. R6 自己从头点屏，不沿用原厂引导程序留下的显示状态。**

R6 符号表里有这些驱动：
- 显示控制器 `tegra_lcd_*`；
- 双路 DSI `tegra_dsi_*`；
- Sharp 面板 `sharp_lq079l1sx01_*`；
- LP8556 背光 `lp855x_backlight_*`；
- 引脚复用 `tegra_pinctrl_*`；
- 电源分区 `tegra_powergate_*`。

`stdout` 包含 `vidconsole`（见 `tegra-common-post.h:31,44`），所以启动时会探测并点亮屏幕。按源码，初始化顺序如下：

| 步骤 | 源码位置 | 做了什么 |
|---|---|---|
| host1x | `host1x.c` probe | 先复位，再设时钟，最后解除复位 |
| 显示控制器 | `dc.c:379-399` | T124 用 `tegra114_dc_soc_info`，`has_pgate=true`：先关掉 DIS/DISB 电源分区，再按顺序重新上电 |
| 像素时钟 | `dc.c:324-349`，`dsi.c:920-990` | DSI 按面板时序重新设定 PLLD，再开 DSI 时钟 |
| DSI 焊盘 | `dsi.c:489-562` | 焊盘逐项写入并校准 |
| 面板供电和复位 | `sharp-lq079l1sx01.c:187-243` | 依次打开 vddio、avdd、vsp、vsn 四路电源（中间等待 12/12/24 ms），再拉一次复位脚 |
| 面板初始化命令 | `sharp-lq079l1sx01.c:46-81` | 通过 DSI 发送初始化命令，其中等待 120 ms |
| 背光 | `lp855x_backlight.c:81-115`，`dc.c:450-459` | 先开背光芯片的两路电源，再经 I2C 写亮度和控制寄存器 |

这些步骤都是冷启动式的完整初始化。从源码看，没有一步依赖“原厂引导程序已经把屏幕点亮”。所以“安卓关机关掉了屏幕，R6 只是沿用状态，因此黑屏”这个猜测，在源码里**得不到支持**。

**2. 背光是整条点屏流程的最后一步。** `dc.c` 的 probe 依次做这几件事：

1. 处理电源分区；
2. 配置显示控制器；
3. 接上 DSI（这一步发送面板命令）；
4. 最后才设置背光亮度。

前面任何一步返回错误，探测就会中止。错误只记 `log_debug`，屏幕上不会有任何提示。

所以“黑屏且背光不亮”至少和三种情况都一致，现有记录分辨不出是哪一种：
- 固件根本没有运行，或者在点屏之前就停住了；
- 点屏流程中某一步失败，例如 DSI 命令发送超时，或背光芯片的 I2C 写入失败；
- 只有背光这一步失败了，屏幕其实在扫描，但没有背光就看不见。

**3. 两条路线交接状态的不同【推断】。** fastboot 路线是原厂引导程序冷启动后，把一个已经点亮的屏幕交给 R6。kexec 路线是 Linux 先执行关机流程：显示、背光、面板的驱动都会关掉各自的硬件，然后才跳转。

从源码看，下面这些 R6 都会重新设置：电源分区、时钟、复位、引脚复用、各路电源、面板复位脚。

有一项 R6 不处理：设备树里显示控制器带有 `iommus` 属性，安卓内核可能为显示控制器打开了内存地址转换，而 `drivers/video/tegra/` 里没有任何代码处理这一项。但这一项只会影响画面内容，不会让背光不亮，所以不足以解释这次看到的现象。

## 下一步需要的东西

光读源码，判断不出这次是哪一种情况。缺的是一个**不依赖屏幕**的信号，用来回答“跳转后 R6 到底有没有运行”。可选做法：

1. **诊断镜像**：R6 一启动 U-Boot 就立即执行 `reset`，让平板自己重启。判据只看“按下启动后，平板会不会在几秒内自己重启”：
   - 会重启，说明跳转成功、固件在运行，问题出在点屏；
   - 一直黑屏，说明问题在跳转本身或 U-Boot 的早期阶段。

   这需要打包新镜像（要“授权打包”）。按允许名单的规则，新镜像还要先用 fastboot 上板验证一次。
2. **只读检查 TF 卡**：在电脑上以只读方式查看卡里有没有 18:39 那次启动 Windows 的痕迹。缺点是没有这次测试之前的卡快照，Windows 的时钟也不一定准，所以结论可能不明确。需要你把卡拿到电脑上。
