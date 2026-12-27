# 板载扬声器：找到端点之后，状态 4 说明什么？

**12 月 5 日的两次 RAM 启动都找到了板载声卡的播放端点，但它不是活动端点。** 在[21:20 启动的记录](<../2026-12-05-passive-state-origin-history.json>)和[23:22 启动的记录](<../2026-12-05-passive-cpu-mp-channel-history.json>)中，读取器把端点归到 `ACPI\MOCH0002\0`，驱动版本 `0.2.0.0`、问题码 0。公共接口 `GetState` 返回 4（`NOTPRESENT`），独立的注册表查询也读到四字节的 `REG_DWORD` 值 4。两次采集均未取得状态变更事件，也没有开流或听测。

## 离线回放补上了哪一步

[此前的查找测试](<../audio-enumerator-lookup/README.md>)在打开 Render 键后、分配设备对象前停止。[本次查找测试](<lookup.py>)沿同一调用继续执行，使用 15035 系统库实际返回的 `IMMDevice`，没有替换它的 `GetState` 方法。会话、堆和注册表是主机提供的测试条件；使用的 GUID 不是平板端点 ID。

两种枚举器入口各测了五种查找条件：键存在时成功；键不存在、访问被拒或任一设备对象分配失败时均返回错误且不交付指针。随后在每条成功路径上，[状态测试](<state.py>)持有同一个对象连续调用 `GetState` 14 次。共 28 次，每次都重新打开对应的 Render 键；给出的值改变时，返回值也随之改变。

| 本次为系统库提供的注册表结果 | 公共状态 |
| --- | --- |
| DWORD 为 1、2、4 或 8 | 分别返回 1、2、4、8 |
| 找不到键或值，或访问被拒 | 仍返回 `S_OK`，状态为 4 |
| 值为四字节二进制而非 DWORD | 仍返回 `S_OK`，状态为 4 |
| 下一次再读到有效 DWORD 1 | 同一个端点返回 1，不沿用前一次的 4 |

[镜像比对](<field.py>)从两次已归档 RAM 启动镜像和回放使用的桌面安装镜像分别读取两份音频调用路径所用的系统库；三处的对应字节完全相同。但照片中的读取器在枚举得到的端点上调用 `GetState`，不是对平板 `GetDevice` 调用栈的跟踪。读取器为独立核对原值，只请求 `KEY_QUERY_VALUE`（`0x1`）；回放中的 Windows 方法请求 `0x20119`。前一个查询成功，不证明后一个查询在平板上也成功。

## 原生 OpenPropertyStore 的离线边界

新增的 [属性存储回放](<property_store.py>)从**同一原生 GetDevice 返回的 IMMDevice** 调用 Windows 15035 的原始 `OpenPropertyStore` vtable 方法，没有替换该方法。只在私有来宾缓冲区把合成 GUID 换成 12 月 9 日记录的端点 ID；注册表、堆和临界区由主机 fixture 提供，所以它不证明平板的注册表 ACL，也不是一次设备读写。现场打包的 AUSTATE.EXE 源码及二进制只使用 `STGM_READ`，以读取 `DEVPKEY_Device_InstanceId`；现场没有观测到读写模式调用。

回放逐一覆盖只读/读写模式的注册表拒绝访问、键不存在和成功；另验证失败后同一设备重试、暖缓存、非法模式、对象引用和清理。独立联测则在同一个原生 GetDevice 返回的 IMMDevice 上先调用只读 `OpenPropertyStore`，再调用原始 `GetState`；在 host fixture 提供 `REG_DWORD 4` 时返回 `S_OK`、状态 4。掩码分别是 `0x20119`（只读路径）和 `0x2011b`（读写路径）。这些均为主机 OS fixture 条件，不代表现场权限或状态调用结果。[机器记录](<property-store.json>)同时关联 Dec 9 RAM 传输镜像、内嵌 ARM 15035 WIM、端点和读取器来源。DLL 原始 WIM 文件哈希与 PE 映像哈希不同；记录分别保留两者，回放匹配的是装载后的 mapped-image hash，不宣称原始文件字节相同。复验：


```sh
/usr/bin/python3 -B -W error triad-r7/audio-device-state/property_store.py --verify
/usr/bin/python3 -B -W error triad-r7/audio-device-state/property_field.py
```

## 离线诊断停止点

结合 12 月 3–9 日现场快照、Builder/状态来源回放与当前同一 IMMDevice 的属性存储回放，现有离线材料没有能区分现场失败分支的新判据：现场 ETW 没有对应 provider 记录，历史通道文件缺失；多个创建、缓存写入和移除路径都能在模型中得到相同的状态 4。回放能确认原始 Windows 方法和字段形状，不能识别平板上首次写入状态 4 的主体、Builder HRESULT、实际属性 ACL、活动播放端点或功放输出。因此不再重复一般主机格式／播放模型测试，也不从 `NOTPRESENT` 推断唯一根因。

若机主之后明确授权一次独立 RAM 实验，最小判据应是同一次启动中记录策略接受的匹配音频 SYS 与拆分 DSDT 的实际加载身份／资源；随后对同一板载端点同时采集 `GetState`、原始 `DeviceState` DWORD 和按完整端点 ID 关联的 EndpointBuilder Audio/DeviceInfo、DeviceCreationFailure ETW。只有端点为 `ACTIVE` 后，才执行一次有左右声道判据的受控实听。授权前不连接或操作设备。

## 启动镜像是否预置了状态 4？

没有预置在这两份镜像的主注册表中。[只读检查](<staged_state.py>)按两次现场记录分别核对了实际传输的镜像、内含的启动 WIM 和索引 1（ARM 15035）。两个 WIM 不同，但其中的 `SOFTWARE` 和 `SYSTEM` 主注册表文件分别逐字节相同。

| 检查位置 | 两次启动的结果 |
| --- | --- |
| 启动前，`SOFTWARE` 的 `MMDevices\Audio` | 枚举父键与按名查找都只找到 `RemoteCapture` 和 `RemoteRender`，没有本地 `Render` 键，因此没有板载端点的 `DeviceState` 值。 |
| 启动前，`SYSTEM` 的当前控制集 | 有 `AudioEndpointBuilder` 和 `Audiosrv` 服务键，没有 `MochaAud` 服务键或 `Enum\ACPI\MOCH0002` 枚举键；这不等于镜像不含声卡驱动文件。 |
| 启动后，现场读取器 | 两次均将播放端点归到 `ACPI\MOCH0002\0`，读到 `GetState = 4`、`DeviceState = 4`（DWORD）。均未取得状态变更事件，也未播放。 |

[两次逐项结果](<staged-state.json>)只排除了“原样读出了主注册表里预置的板载状态 4”。检查没有重放注册表事务日志；启动配置也不是执行轨迹，不能据此确定创建者、首次写入时间或失败的 HRESULT。复验无需连接平板：

```sh
/usr/bin/python3 -B -W error triad-r7/audio-device-state/staged_state.py --verify
```

## 结论与下一步

现场有独立读到 DWORD 4 的证据；不能仅凭同一时刻附近的 `GetState = 4` 判断系统方法为何返回 4，更不能确定谁最早写入状态或哪个驱动操作失败。重跑同一菜单不会回答这两个问题。下一步是核对符合现有签名策略、包含短 PCM 查询和播放停机／缓冲区保护修正的驱动及配套板表。具备这样的独立 RAM 候选后，先验实际加载身份、板载归属和 `ACTIVE`，再由操作者在拔下耳机后分别实听左右声道。

从 Mocha 项目根目录复核[完整记录](<receipt.json>)（不接设备）：

```sh
/usr/bin/python3 -B -W error triad-r7/audio-device-state/check.py --verify
```
