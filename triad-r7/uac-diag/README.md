# uac-diag：带盾牌的程序打不开（"The parameter is incorrect."）

**状态：原因未定位。范围已缩小到"提权服务在弹出任何提示之前就拒绝请求"。**

## 现象【真机】

任务管理器、设备管理器（`mmc.exe`）等需要提权的程序打不开，报"The parameter is incorrect."。`cmd`、设置、资源管理器正常。R6 单核固件下相同（机主说明），与四核和关机修复无关。

## 运行时诊断【真机，2026-12-21 19:37 那次启动】

`diag.cmd`（`58a12af286e7d796`，写卡记录 `../2026-12-21T1945+0800-card-diag-script.json`）。机主在平板上把输出路径改到用户目录后运行（运行的那份在卡上 `C:\Users\<user>\diag.cmd`，没有取回；卡根目录那份未改，副本 `diag-as-run-on-card-root.cmd`）。输出 `C:\Users\<user>\diag-out.txt`，9,475 字节，SHA-256 `37f01cdb0a41422698266549c12f37eb215b4043d64475270994b20482c68790`，只读取回，仅存本机 `/var/tmp/mocha-uac-look/run1/`（含账户标识，未入项目）。平板时钟显示 2026/11/27，不是真实日期。

| 项目 | 结果 |
|---|---|
| 账户令牌 | 管理员组为"仅用于拒绝"，完整性级别中：正常的 UAC 拆分令牌 |
| `appinfo` 服务 | 运行中，测试前后都是 |
| `ShellExecute` 启动 `Taskmgr.exe`（自动提权） | The parameter is incorrect. |
| `ShellExecute` 以 `runas` 启动 `cmd.exe`（普通提权，应弹提示） | The parameter is incorrect. |
| `ShellExecute` 启动 `mmc.exe` | The parameter is incorrect. |
| 测试后 `consent.exe` 进程 | 没有 |
| 不经外壳直接创建进程的两项（A、B） | **没测成**：PowerShell 处于受限语言模式，脚本里的对象创建被拒绝 |
| `luafv` 服务 | 不存在（1060） |
| `NUMBER_OF_PROCESSORS` | 4 |

读法：自动提权和普通提权同样失败，测试后没有 `consent.exe`，所以失败发生在提权服务处理请求的早期，不是提示界面的问题，也不是任务管理器自身的问题。PowerShell 的受限语言模式说明这个 ARM32 版本开着用户态代码完整性一类的锁定（Windows RT 一脉的做法）；它与提权失败是否有关未知。

## 已排除【卡，只读】

- 账户、管理员组、首次开机向导状态、UAC 策略值：正常（见 `../cpu-ap-desk4/README.md` §6.4）。
- `appinfo.dll` 按名字查询或延迟加载的可选组件（`ext-ms-win-security-appinfoext`、`ext-ms-win-desktopappx`、`ext-ms-win-com-psmregister`、`ext-ms-win-appmodel-daxcore`、`ext-ms-win-rtcore-ntuser-sysparams`）：组件映射表里都有实现文件，文件都在。
- 卡上没有额外的代码完整性策略文件（`CodeIntegrity` 目录里只有 `driver.stl`）。

## 静态分析【离线】2026-12-21 晚

对卡上的 `appinfo.dll`（ARM32，114,688 字节，只读取出到本机 `/var/tmp/mocha-uac-look/bin/`）做了反汇编，没有符号。

- 接口分发表在 `0x10001438`，7 个方法，第 0 个（`0x1000b6c0`）是普通提权入口；另一张表（`0x10001208`）的第 0 个（`0x1000dc30`，日志字样 `[LaunchProcess]`）是带应用包身份的启动，不是这条路。
- 入口的顺序：参数检查 → `CheckElevationEnabled` → 取调用方进程和令牌（`0x1000bc44`）→ 模拟调用方并 `CreateFileW` 打开目标程序 → `CheckElevation` → `0x1000f744` → `0x1000ffa8`（自动批准判断）→ 弹提示或直接启动。提示进程 `consent.exe` 和最终的提权进程都由同一个函数 `0x1000bda8` 创建：设置父进程等 5 类进程属性后调用 `CreateProcessAsUserW`。
- 入口里直接写死的"参数错误"只对应：程序路径和命令行都为空、长度超过 32767、`mmc` 的命令行引号不配对。都不符合现象。
- 因此这个错误是某一步系统调用返回的，被原样带回。候选：取调用方令牌那几步（内核状态码转换）、`CheckElevation`、创建进程（属性列表或 `CreateProcessAsUserW`）。**静态分析分不出是哪一步。**

## 第二次取证【真机】2026-12-21 20:05 启动

脚本 `diag2.cmd`（`1d761ff8…`，卡上 `C:\diag2.cmd`）。记录 `../2026-12-21-ap-desk4-reset-1-field-4.json`。
写卡记录的文件名写成了 `T2110`，实际写卡时间约 20:00。

| 项 | 结果 | 说明 |
|---|---|---|
| 直接启动任务管理器 | Access is denied | `cmd` 对失败的外壳回退给出的文字 |
| 同上，加 `RunAsInvoker` | Access is denied（`mmc` 相同） | 兼容层绕不开 |
| 对 System32 外的 `cmd` 副本请求提权 | The parameter is incorrect. | 与目标程序、路径无关 |
| 对记事本请求提权 | The parameter is incorrect. | 同上 |
| 计划任务在本会话启动进程 | 成功 | 服务在会话里建进程本身可行 |
| WMI 创建任务管理器 | 返回 8；UAC 日志"未处理 ERROR_ELEVATION_REQUIRED" | 内核侧"需要提权"的判定正常 |
| 日志 | 提权服务和提示程序都没有留下事件 | 代码完整性只有 3085 |

静态补充【离线】：从入口可达的 57 个函数里，写死的"参数错误"只有入口的空值/长度检查和 `mmc` 命令行检查。
其余全是系统调用的返回值（取调用方进程和令牌、令牌复制与设置、读注册表策略、启动 `consent.exe` 并校验其映像、
最终 `CreateProcessAsUserW`）。提示进程经 `0x1000f194 → 0x10008138 → 0x1000bda8` 启动。**仍未定位到具体一步。**

## 卡上的改动【离线】2026-12-21 晚

机主同意后，把 `ConsentPromptBehaviorAdmin` 从 5 改为 0（管理员提权不再提示；UAC 仍开）。原地改 4 个字节，回读一致。
记录见 `../*-card-consent-prompt.json`。目的两个：跳过"启动提示程序"那一段看故障是否消失；能用的话就是临时办法。
**尚未上板验证。** 恢复：改回 5。

## 改值后的上板结果【真机】2026-12-21 20:21 启动

机主报告"还是参数错误"。记录 `../2026-12-21-ap-desk4-reset-1-field-5.json`。

**更正【离线】**：改值前我假定该值为 0 时服务会跳过启动 `consent.exe`，这是错的。事后读 `0x10008138`：
策略值由 `0x100089ec` 读出后只是填进传给 `consent.exe` 的结构（`[r6+8]`），`consent.exe` 无论取值都会被启动，
由它自己决定是否显示界面。所以这次结果**不能**把故障范围减半，这个改动既不是有效的诊断也不是有效的临时办法，应改回 5。

【推断，未核对】记忆中公开的 ARM32 15035 安装教程把"关闭 UAC（`EnableLUA=0`）"列为装机后的固定步骤，
理由是这个版本的提权本身不可用。若属实，这是系统版本自身的缺陷，与本项目固件无关。未联网核对。

## 第二次改卡未写成【离线】2026-12-21 20:28

机主同意把 `EnableLUA` 改 0、`ConsentPromptBehaviorAdmin` 改回 5。读写挂载被拒：内核报分区为脏
（`ntfs3: volume is dirty and "force" flag is not set`）。**卡上未写入任何内容**；只读挂载正常，
`SOFTWARE` 为 `0124e468…`，头部干净（序号 32675/32675）。机主说明：上一次是系统还在运行时把卡直接拔出的。
没有强制挂载，也没有用工具清标记。计划：上板让 Windows 正常启动并正常关机一次，再重试。
改好的本机副本：`/var/tmp/mocha-uac-look/pre-lua/SOFTWARE.new`（`96f7103f…`，仅当卡上文件仍为 `0124e468…` 时可用）。

## 关闭 UAC【离线】2026-12-21 21 时许

Windows 正常启动并关机一次（21:14 启动）后，分区可读写挂载，内核不再报脏。
已写：`EnableLUA` 1→0，`ConsentPromptBehaviorAdmin` 0→5（恢复原值）。原地改 8 个字节，回读一致。
记录 `../*-card-enablelua.json`。【真机】21:21 启动，机主报告任务管理器、设备管理器、开始菜单、"设置""都能打开"（口头，无照片；`../2026-12-21-ap-desk4-reset-1-field-6.json`）。
这是绕开，不是修复：提权失败的原因仍未定位。恢复：`EnableLUA` 改回 1。

## 没做的

- 没有反汇编 `appinfo.dll` 去找返回这个错误的位置。
- 没有内核调试器，没有进程创建审计（开审计需要管理员权限，而现在拿不到）。
