# Mocha 15035 扬声器端点现场采集

这次独立 RAM 启动用来捕捉 Windows 建立本板扬声器播放端点时报告的失败码。上次真机上的端点状态是 4，按名称查询历史日志在读取第一条记录前返回错误 50。本次启动器在调用 WPEINIT 前打开 ETW，等驱动加载及两条 `net start` 命令返回后读取跟踪。[上次现场照片记录](<../2026-12-05-passive-cpu-mp-channel-history.json>) · [采集起止位置](<launcher.py#L63>)

使用 **269,520,896 字节**的 R7 独立 RAM 镜像，SHA-256 为 `95a10beb0191a88a612728b3847c22c90784f9a116efc8ad4de3fa10cf305d89`。主机已逐文件回读，12,537 个文件中只更新了采集启动器。签名驱动包和 BCD 与现场版本相同，继承该 RAM 版本已有的测试签名设置。存储策略为 `SanPolicy=3` 和 `NoAutoMount=1`。12 月 9 日 13:23，机主确认原 TF 已取出，电脑通过 Fastboot 临时引导了这份镜像，板端返回 `Booting OKAY`。平板上另存的 R6 脚本用于原 TF 完整桌面。[R7 实验镜像](<../../build/windows-triad-r7/ram-passive-audio-live-1/mocha-triad-passive-audio-live-1.img>) · [成品回读记录](<../../build/windows-triad-r7/ram-passive-audio-live-1/verification.json>) · [实机传输回执](<../2026-12-09T132337+0800-audio-live-1-boot.json>)

## 12 月 9 日实机结果

Windows 15035 进入菜单，声卡驱动加载成功。原生日志中两个音频服务都返回 “The requested service has already been started.”（2182）。同一板载播放端点的公共状态和注册表 DWORD 都为 `4`（NOTPRESENT）；活动播放端点为 0，播放检查在打开音频流前返回 `rc=13 / NO_BOUND_ENDPOINT`。对本次镜像的启动前主注册表逐项查询，同一 GUID 的本地 Render 键不存在。[两张照片的转录与主注册表核对](<../2026-12-09-audio-live-1-field.json>)

本次 ETL 为 32,768 字节，写入 1 个缓冲区，停止、打开、处理、关闭均成功，两处丢失计数均为 0。目标提供程序交付 0 条记录，因此缺少能与板载端点对应的创建失败码。另一路历史查询在枚举前返回 50。首次写入状态 4 的时间和调用者仍待确定。[现场记录](<../2026-12-09-audio-live-1-field.json>) · [15035 的状态写入路径](<../audio-state-origin/README.md>)

从本次 WIM 中提取的系统库还包含同一提供程序的 `DeviceInfo` 事件。它使用级别 4、关键字 `0x0000800000000000`；本次开启的 `DeviceCreationFailure` 使用级别 3、关键字 `0x0000400000000000`。若在驱动对照实验中采到 `DeviceInfo`，完整 `endpointID` 与同次 `board_render_id` 相同即可确认该端点进入了软件设备创建回调的后段。要判断端点能否播放，仍需查询状态并做左右声道实听。[实机镜像里的事件门限与调用点](<provider_scope.py#L45>)

12 月 4 日真机上的 `Wave0` 拒绝 64 字节 PCM 能力查询，接受 104 字节双声道 48 kHz 格式。现有四套已核验的签名包均未覆盖修正这一行为的候选驱动。下一次驱动对照可在一次 RAM 启动内核对实际绑定、两种格式及同一播放端点的 `ACTIVE` 状态，最后实听机身左右声道。[真机格式基线](<../2026-12-04-passive-audio-host-path.json#L87>) · [修正版驱动与板表核对](<../audio-stream-close/README.md#L50>)

## 复现现场采集

1. 到达 Windows 菜单后进 **4 Details → 3 startup** 看启动记录。每个数字后按回车，分页处按回车继续，`0` 加回车可退出。拍下 `ETW session=`、`StartTraceW`、`EnableTraceEx2` 的状态及 `ETW armed`。保留同页或相邻页的 `AUDIO`、`AudioEndpointBuilder` 和 `Audiosrv` 状态。[启动日志和分页](<../media/triad.c#L81>)
2. 在同一份记录里找 `DeviceCreationFailure HR=`。看到 `PROVIDER` 或 `BOARD` 都拍下这一条的完整 `endpointId`、`endpointInstanceId` 和 `HWID`，包括所有 `+=` 续行。另拍末尾的 `ControlTraceW(STOP)`、`OpenTraceW`、`ProcessTrace`、`CloseTrace` 状态、丢失计数、分类计数和 `ETW END reader.`。如果采集提前结束，拍下第一个报错和最后一行即可。[输出字段与显示上限](<monitor.c#L265>) · [结束状态](<monitor.c#L364>)
3. 回主菜单进 **4 Details → 8 Audio state origin**。记录这次启动的完整 `board_render_id`、`public_GetState`、`registry_DeviceState` 以及末行返回码。读数由同一读者在历史查询前后两次核对，端点或状态发生变化时它会丢弃报告。若历史查询再次报 50，仍可使用这次成功核对并显示的端点 ID 和状态。[板级拓扑与两次状态核对](<../audio-state-origin/reader.c#L21>)

## 怎样判读

| 这次看到什么 | 可以记下的结果 |
| --- | --- |
| 事件中的完整 `endpointId` 与同次拓扑确认的 `board_render_id` 相同 | 原样记录**该条**事件的 HRESULT。若 HRESULT 的最高位为 1，可将它归为本板播放端点创建阶段的失败码。首次把状态写为 4 的代码位置仍待查。 |
| 只有 `board events=0`，或者事件标为 `PROVIDER … board=unknown` | 继续比对该事件的 `endpointId`。15035 的创建回调传入软件设备实例，其 `endpointInstanceId` 可以与声卡的 ACPI 实例不同。屏上的 `BOARD` 计数只按实例文本分类。 |
| 没有可配对的完整 ID、采集报错，或读者报告端点变化 | 保存屏幕和本次镜像摘要，至此结束采集。每类最多展开 4 条，单个字段最多显示 160 个 UTF-16 单元。零条可归属事件、丢失或截断均不能排除端点曾创建失败。 |
| 同次核对的板载播放端点为 `ACTIVE (1)` | 本次授权包含试音时，拔下耳机，用主菜单 **3 Speakers**。只在机身左右分别实际听到对应声道时记录播放通过。若为 `NOTPRESENT (4)`，记录状态后结束本次实验。 |

照片与电脑本次 RAM 传输的镜像摘要对齐。日志保存在 RAM 中，离开这次启动前完成拍摄。[15035 事件字段](<../audio-channel-backend/trace-scope.json#L118>) · [板载播放入口](<../media/triad.c#L113>)

## 为后续驱动对照准备的采集器

主机已完整回读另一份 269,520,896 字节的 RAM 成品，SHA-256 为 `6a9ef23c147509c7d5db39394645b985d225e62320af9dff40efb1192e0ab00a`。它在读取关闭的 ETL 前取得本次已提交的板载播放端点报告，对每条记录比较完整的 `endpointId`，再应用屏幕每类四条的显示上限。摘要另保留首个匹配的失败 HRESULT。主机回归覆盖了目标事件排第五条、前四条已匹配事件均为成功码、ID 只出现在其他字段，以及报告缺失和截断。这份成品仅完成主机验证。本次实机交付给采集器的提供程序记录数为 0，改进匹配无法从这份跟踪中恢复失败码。[主机成品回读](<../../build/windows-triad-r7/ram-passive-audio-endpoint-1/verification.json>) · [采集器](<monitor.c#L226>) · [回归夹具](<endpoint_monitor_test.h>)
