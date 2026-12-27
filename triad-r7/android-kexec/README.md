# 平板安卓内一键临时启动 Windows（android-kexec）

状态：**v3【离线】已实现并复验通过；v3 上板一次（2026-12-14 18:38–18:40）：CPU 探测通过，App 启动后黑屏，判据未达到。** 目标不变：从平板的安卓里直接启动 TF 卡上已经装好的 Windows（R6 固件），不需要电脑。

**v3 上板（[field-3.json](field-3.json)，SHA-256 `76e54693d7f6ee4fc6029dc0d9423534363be3eee6e869796e2919148164466f`）：**
- 【真机】v3 覆盖安装成功，三个哈希一致；`--check` 通过，平板上有 `/sys/kernel/cluster/active`，读出 `G`。
- 【真机】`--cpu-probe` 通过（rc 0）：临时打开驱动（`enable`=1、`no_lp`=1）后，CPU1–3 全部下线，簇为 `G`；回滚后 4 个核全部回来，`enable`=0、`no_lp`=0、`runnable` 都恢复。内核日志先后出现驱动 enabled 和 disabled。
- 【真机】在 App 里按“启动”后，安卓结束，屏幕和背光立即熄灭，之后没有任何文字或画面；电脑上 adb 和 fastboot 都看不到平板。判据“进入卡上 Windows 桌面”未达到。
- 【未知】这份记录分辨不出内核有没有走到跳转、固件有没有运行。可能的原因（安卓关机时关掉了屏幕、固件没运行、固件在运行但没有显示）都还没有区分。
- 【离线】随后查了 R6 的点屏路径，见 [display-path.md](display-path.md)：R6 会从头初始化显示控制器、DSI、面板供电和背光，不沿用原厂引导程序留下的显示状态；背光是最后一步。光读源码分辨不出这次黑屏的原因，需要一个不依赖屏幕的信号。
- 离线回执：[receipt.json](receipt.json)，SHA-256 `e4fff966365e0e646f87b90cea8649a3f46baab2ee967d2ed664d111e6479d05`。
- v1、v2 的源码、回执和产物原样归档在 [v1/](v1/)、[v2/](v2/) 和 `build/android-kexec/v1/`、`build/android-kexec/v2/`，哈希和各自的回执一致。

**v2 上板（2026-12-14 18:20）在 CPU 探测这一步停下，没有跳转。** 记录见 [field-2.json](field-2.json)（SHA-256 `d228faa4785a23dffc2d9c376e27cf261d4a46889f8b31ac077d090137b5a6b9`）：
- 【真机】v2 App 覆盖安装成功，R6 镜像读回哈希一致。`--check` 通过：TF 卡在 mmcblk1，类型 SD，没有被挂载；R6 段 `0x80a00000`/`0x142000` 落在 System RAM 内。
- 【真机】`--cpu-probe` 失败（rc 4）：写 `cpuN/cpuquiet/active` 为 0 没有报错，但 5 秒后 CPU1–3 仍在线。内核日志是 `Tegra cpuquiet initialized: disabled`，`tegra_cpuquiet/enable` 为 0（由 `init.t124.rc` 和 `init.tn8_common.rc` 设置）。
- 小程序完整回滚：`active` 恢复为 1，调速器改回 `runnable`，安卓照常运行。没有在 App 里启动，判据“进入卡上 Windows 桌面”未达到。
- 平板上留着 v2 App 和 `Download/Mocha-kexec/` 下的两个镜像（R6 和 audio-live-1），可以随时删除。

**v1 第一次上板（2026-12-14 17:41–17:44）没有走到跳转。** 记录见 [field-1.json](field-1.json)（SHA-256 `7b684f3377e06c00bfb14cf7392257a3e3cbacc95a5321c4fde0ce9aff3ac85c`）：
- 【真机】这几步都成功了：
  - 静态小程序能在 3.10 内核上运行；
  - App 能通过 Magisk 拿到 su；
  - `kexec_load` 接受了 `0x80a00000` 处的整段镜像（LOADED）。
- 【真机】把 cpu3 写成离线时返回 `Permission denied`。原因是这个 ROM 把 cpu2、cpu3 的 `online` 文件设成了 0444（只读）。
- 小程序随即完整回滚：撤销已装入的镜像，CPU 恢复为 `0-3`，调速器改回 `runnable`。安卓没有重启。
- 平板上留着 v1 App 和 `Download/Mocha-kexec/` 下的 audio-live-1 镜像。

方案见 [PLAN.md](PLAN.md)，平板只读结果见 [field-0.json](field-0.json)。

## 0. v3 改了什么

只改了“下线 CPU1–3”和“回滚”这两步，其余和 v2 相同。

| 改动 | 原因 |
|---|---|
| 有 `tegra_cpuquiet` 目录时，下线前先把 `no_lp` 设为 1，再把 `enable` 设为 1，并逐项读回确认；原值都记下来 | field-2：驱动处于关闭状态时，写 `active` 不起作用。`init.ussrd.rc` 把这两个文件开放成 `system` 可写，是 ROM 自己的接口 |
| `no_lp` 设为 1，禁止驱动把 CPU0 切到 LP 小核 | 驱动打开后，只剩一个核时可能切到 LP 小核；固件应当在主核簇上接手 |
| 下线后，如果 `/sys/kernel/cluster/active` 存在，它必须读出 `G`，跳转前再查一次；这个文件不存在时输出 `cluster=unknown` 并继续。只读，从不写 | 多一道保险 |
| 回滚顺序：先把核要回来，**最多等 5 秒，等它们真的回到在线**；然后依次恢复 `enable`、`no_lp`、调速器，最后撤销装入 | 驱动关掉后不会再响应 `active` 请求，所以要先等核回来。等不到时报 `ROLLBACK INCOMPLETE`（rc 6），正常重启就能恢复 |
| versionCode 改为 3，签名密钥不变 | 可以直接覆盖安装 v2 |

`--check` 现在还会输出 `tegra_cpuquiet_enable=… no_lp=…`，只读。

## 1. v2 改了什么（v3 仍保留）

| 改动 | 原因 |
|---|---|
| CPU1–3 改用 cpuquiet 的每核 `cpuN/cpuquiet/active` 文件下线（调速器先切到 `userspace`），然后每 100 ms 查一次 `cpu/online`，最多等 5 秒 | v1 上板时 `online` 文件只读；field-1 记录到 `active` 文件是 `system system 0664` |
| 新增 `--cpu-probe` 模式：只下线 CPU1–3，确认只剩 CPU0，再全部恢复；不装入、不跳转 | 用来单独验证下线这一步 |
| 允许名单加入 R6 桌面固件 `mocha-tf-r6.img` | 用户要求从平板里直接启动 TF 卡上已装好的 Windows |
| 新增 TF 卡规则（见下） | R6 要从卡上启动；内存镜像要求卡不在 |
| App 增加镜像选择，默认选 R6；“检查”通过后只对同一个镜像开放“启动” | 两个镜像 |
| versionCode 改为 2，签名密钥不变 | 可以直接覆盖安装 v1 |

**TF 卡规则**（`--check` 和 `--go` 都会检查）：
- 安卓在 `/mnt/media_rw/` 下挂着任何外部存储时，一律拒绝，提示先到“设置 → 存储”里弹出 TF 卡。这样跳转前安卓不会再持有卡上的文件系统。
- R6 要求卡在槽里：`/sys/block/mmcblkN/device/type` 里要有 `SD`。
- audio-live-1 内存镜像要求卡不在槽里，和它当初 fastboot 启动时的条件一致。

**允许名单两项：**

| 镜像 | SHA-256 | kernel 段 | TF 卡 | 真机依据 |
|---|---|---|---|---|
| `mocha-tf-r6.img` | `c56fa2f65b9c1478d840f90a4bb10f1b0240c88857c381c0bfdfe4e0a8d9947c` | `0x141dc5`（段 `0x142000`） | 必须在 | 2026-11-29 fastboot boot 进入卡上的 Windows 桌面，`build/windows-touch-15035-0.2.1.0-r6/physical-acceptance.json` 的 `original_tf_desktop` |
| `mocha-triad-passive-audio-live-1.img` | `95a10beb0191a88a612728b3847c22c90784f9a116efc8ad4de3fa10cf305d89` | `0x101083d5`（段 `0x10109000`） | 必须不在 | 2026-12-09 fastboot 启动记录 `2026-12-09T132337+0800-audio-live-1-boot.json` |

名单规则：每一项都要有对应的 fastboot 真机记录，TF 卡要求也要和记录一致；而且不能是以下任何一个：
- `EXPERIMENT-HOLDS.md` 里封存的哈希；
- 5 个 `ram-ap-*` 镜像；
- candidate-4。

R6 不含任何副核启动的字符串，只用单核。

## 2. R6 的入口【离线】

`check.py` 用同一套逐条指令的检查核对了 R6 的入口，结果和 audio-live-1 相同：
- `save_boot_params`（`0x80a04f6c`）只拿 r0 和 U-Boot 标记 `0x13578642` 比较一次，把结果存进一个标志字节（R6 里在 `0x80ae0340`）。
- 标记和标志地址在整个 R6 固件里都只作为字面量出现一次。
- r1 先写后读；在第一次函数调用前，r2 从来没被读过。

kexec 跳转时 r0 为 0【推断】，和 fastboot 路线走同一个分支。

## 3. 产物

| 部件 | 源文件 | 产物 |
|---|---|---|
| 平板端小程序 `mocha-kexec 3` | [helper/mocha_kexec.c](helper/mocha_kexec.c) | `build/android-kexec/mocha-kexec`：ARMv7 静态 ELF，265,684 B，SHA-256 `92bab0a00248c67f1ab4126374a5ee566b35b3658d0027316c6457bc18867caa` |
| App v3 | [app/AndroidManifest.xml](app/AndroidManifest.xml)、[MainActivity.java](app/src/org/mocha/kexec/MainActivity.java) | `build/android-kexec/mocha-kexec.apk`：168,218 B，SHA-256 `e335381a62bd5d3974aa62878b15a07599ba08d7a67ad63dbb66bbd4c4e5fce1` |
| 离线检查 | [check.py](check.py) | [receipt.json](receipt.json) |

**小程序模式：**
- `--check`：只读检查，不产生任何副作用。
- `--load`：只装入镜像。
- `--unload`：撤销已装入的镜像。
- `--cpu-probe`：下线 CPU1–3（含临时打开 Tegra 驱动），确认后全部恢复，不装入。
- `--go`：检查 → 装入 → 调速器切到 userspace → `no_lp`=1、`enable`=1 → 下线 CPU1–3 → 确认只剩 CPU0（且在 G 簇上，能读到时）→ `sync` → 再确认一次 → 跳转。
- `--list`：列出允许名单。

`--go` 或 `--cpu-probe` 中途任何一步失败，都会依次回滚：请求下线过的核重新上线并等它们回来，恢复 `enable`、`no_lp` 和调速器的原值，撤销已装入的镜像，然后退出。

**App：**
- 镜像从 `内部存储/Download/Mocha-kexec/` 读，App 会把完整路径传给小程序。
- 运行小程序前先核对它的 SHA-256。
- 不申请任何权限，只用 v2 签名方案。签名证书 SHA-256 是 `152ac558e66ea09e6596fb6f5683a1f3a20c5b330407c55e2d96a589f7bf1f62`，和 v1、v2 相同。
- App 的 Java 源码和 v2 相同，只是版本号和内嵌的小程序哈希变了。

## 4. 离线检查

运行方式（从 `mocha-uefi/` 目录）：

```bash
python3 -B "triad-r7/android-kexec/check.py" --verify
```

- 全程不联网，不访问平板，用时约 2 分钟。
- 每次都在 `/var/tmp/mocha-android-kexec-*` 里从头重建，和回执逐项比对；两件产物要和 `build/android-kexec/` 里存的逐字节相同。
- 本次复验输出：`OK: helper 92bab0a00248c67f, apk e335381a62bd5d39, 57 host + 54 ARM scenarios, 28 mutations rejected`，rc 0，没有遗留临时目录。

**场景测试。** 主机版 57 个场景，ARM 版（qemu）54 个。ARM 版不跑 3 个 audio-live-1 真镜像场景，因为在 qemu 下哈希 257 MiB 太慢；R6 镜像只有 1.3 MB，两版都跑。

每个场景核对四项：退出码、关键输出、副作用的完整顺序、最后的 sysfs 状态。

测试用的内核模型做了这些假设（是假设，不是 Tegra 驱动本身）：
- 有 `active` 文件的核，只有在 `tegra_cpuquiet/enable` 为 1 时才跟着 `active` 走；为 0 时请求不起作用，这和 field-2 看到的一样；
- “慢核”在请求后第 5 个模型步才下线或回来；
- “卡住的核”永远不下线；“回不来的核”下线后永远不回来；
- `no_lp` 为 0 时，只剩 CPU0 一个核后，簇文件会读出 `LP`。

假根目录里 `enable` 和 `no_lp` 的初值都是 0，取自 field-2 的真机读数。

| 类别 | 场景 |
|---|---|
| 正常路径 | `--check`、`--load`、`--unload`、`--go`。`--go` 另覆盖四种情况：核下线较慢、调速器已经是 userspace、cpu2 已下线、没有 cpuquiet（这时改走 `online` 文件） |
| `--cpu-probe` | 正常下线后恢复；有核回来得慢时等它回来；有核回不来时报 `ROLLBACK INCOMPLETE`（rc 6）；有核卡住时超时并恢复；写入被拒时恢复 |
| Tegra 驱动与簇（v3） | 打开驱动时写入被拒、设 `no_lp` 时写入被拒（都恢复已改的值）；驱动原本就开着（不改也不恢复）；簇读出 `LP` 时拒绝跳转并回滚；有簇文件、`no_lp` 为 0 时会切 LP 的模型下，仍停在 `G` 并跳转 |
| 失败与回滚 | cpu2 拒绝下线；cpu1 5 秒后仍在线；`kexec_load` 失败；跳转返回 |
| TF 卡 | 卡被挂载（R6 和内存镜像都拒绝）；R6 时卡不在；内存镜像时卡在；卡在 mmcblk2 上；SDIO 不算卡；读不到 `/proc/mounts` |
| R6 真镜像 | `--check`；按 App 传的完整路径 `--go`，装入段为 `0x80a00000`、`0x142000`、内容等于 kernel 段；卡不在时拒绝；卡被挂载时拒绝 |
| audio-live-1 真镜像（只在主机版跑） | `--check`；`--go`；卡在槽里时拒绝 |
| 拒绝的输入和环境 | 和 v1 相同（镜像头 5 种错误、名单外镜像、没有 kexec、RAM 范围、保留区重叠、内存不足、没有 userspace 调速器）；另加“在线的核没有 `active` 文件”“在线的核没有 `online` 文件” |

**变异测试。** 28 个变异全部被抓到。v1 的 12 个、v2 的 9 个仍在。

v3 新增 7 个：

| v3 新增变异 | 被谁抓到 |
|---|---|
| 不打开 Tegra 驱动 | go-good 等（核下不去） |
| 不禁止切 LP | go-good（副作用顺序不符）、go-cluster-g-lp-guard |
| 回滚不等核回来 | cpu-probe-slow-wake |
| 回滚不恢复 `enable` | cluster-lp、refuse-cpu2 等 |
| 回滚不恢复 `no_lp` | cluster-lp、tegra-enable-refused 等 |
| 不查簇 | cluster-lp |
| 核还没回来就先关掉驱动 | cluster-lp、refuse-cpu2 等 |

v2 新增的 9 个：

| v2 新增变异 | 被谁抓到 |
|---|---|
| 不等核下线（轮询次数改为 0） | go-slow-cpu |
| 有 cpuquiet 也写 `online` 文件 | go-good |
| `--cpu-probe` 结束后不恢复 | cpu-probe |
| 不管卡是否被挂载 | sd-mounted |
| R6 不要求卡在 | sd-required-missing |
| 内存镜像不要求卡不在 | sd-must-be-removed |
| 名单里 R6 标成“卡不在” | check-r6 |
| R6 的 kernel 长度差 1 | check-r6 |
| 名单里 audio-live-1 标成“卡在” | 名单规则 |

## 5. 限制

- 【离线】所有测试里，kexec 系统调用都是桩函数。
- 【真机】field-2：驱动关闭时，写 `active` 不起作用。
- 【真机·未测】临时打开驱动（`enable`=1、`no_lp`=1）后，核能不能真的下线，回滚后能不能回来，都不知道。`--cpu-probe` 只测这一步，测完会恢复；万一核没回来，正常重启即可恢复，因为这些 sysfs 值都不会保存。
- 【推断】平板内核有没有 `/sys/kernel/cluster/active` 不知道；没有时簇检查跳过（`cluster=unknown`），只靠 `no_lp`=1 防止切到 LP 小核。
- 测试里的 cpuquiet 和簇模型是假设，不是 Tegra 驱动本身。
- 【推断】这两条规则都没有在平板上读过：用 `/sys/block/mmcblkN/device/type` 判断卡在不在；“`/mnt/media_rw/` 下有挂载就是外部存储”。
- 【真机·未测】R6 的 U-Boot 能不能在安卓用过之后重新初始化 TF 卡和屏幕，只有上板才知道。
- 装入地址 `0x80A00000` 是从 U-Boot 的接力链接地址推出来的【推断】。跳转时 r0=0 来自 Linux 3.10 主线源码，没有核对 Smoke 内核。
- **启动 R6 会启动 TF 卡上装好的 Windows，Windows 运行时会照常写卡**，和 2026-11-29 用 fastboot 启动时一样。小程序本身不打开任何块设备或分区。
- 跳转前只做 `sync`，对安卓来说效果接近直接断电。

## 6. 文件与输入哈希

| 文件 | SHA-256 |
|---|---|
| `check.py` | `c1aee27d3b0f1c379b1c1d5eca6ce13c985f7195ba8ac53aa401d0086d996c23` |
| `receipt.json` | `e4fff966365e0e646f87b90cea8649a3f46baab2ee967d2ed664d111e6479d05` |
| `helper/mocha_kexec.c` | `f3abe5690484cf341769544159794d3bf9859b242ba974ae99cafea72b78b184` |
| `app/AndroidManifest.xml` | `1ff3cbed848a8737cc59d22e2bb97f0d93255acb18800fad5cf944f47a4032c1` |
| `app/src/org/mocha/kexec/MainActivity.java` | `8c696a6abece4d136989007229c5b9f6d0f927dbdd07fe5d452112624f37f34f` |
| `field-0.json` | `681654beb9b2c9e05fe5efa342f4391f31a41bdf6c56b9b31ebe30a73386dbd2` |
| `field-1.json` | `7b684f3377e06c00bfb14cf7392257a3e3cbacc95a5321c4fde0ce9aff3ac85c` |
| `field-2.json` | `d228faa4785a23dffc2d9c376e27cf261d4a46889f8b31ac077d090137b5a6b9` |
| `field-3.json`（不是回执输入） | `76e54693d7f6ee4fc6029dc0d9423534363be3eee6e869796e2919148164466f` |
| `triad-r7/EXPERIMENT-HOLDS.md`（只读引用） | `e0f0b2567e7ac744abc382cc20c817c542fdb85f7905388c16ad4815b6011380` |
| `build/windows-touch-15035-0.2.1.0-r6/physical-acceptance.json`（只读引用） | `dc95f177ac23b1ecd108c6ab68a78d0b8fda0637be9b2ed85657511e89299c5f` |
| v1 归档 `v1/receipt.json` | `22bcb5dc9ada8182b538cf2acb1835a2255d4a396a5d89687ddefbe8ad5e5333` |
| v2 归档 `v2/receipt.json` | `c13b267ff62e150896f87afecb6c2e962f0fea1f2ef072479424d8a93b223f29` |

工具：NDK 27.2.12479018（clang 18.0.3）、build-tools 36.0.0、android-34、javac 26.0.2、qemu-arm 8.2.2。
