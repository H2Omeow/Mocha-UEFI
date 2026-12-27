# 15035 镜像中有没有可替代的板载声卡驱动？

**在这三份镜像里没有找到。** Windows 10 Enterprise ARM32 15035 的驱动仓库没有型号行支持板载声卡。12 月 4 日和 5 日现场 RAM 镜像各自另附一份能匹配的包，两份的签名程序均为现场 `0.2.0.0` 版，而不是修正版。这个结论限于核对过的镜像和型号，不是对其他发行渠道或 Windows 信任策略的判断。

| Index 1 镜像 | 全部 INF 路径 | 不同 INF 内容（SHA-256） | 已登记的仓库包 | 板载型号命中 |
| --- | ---: | ---: | ---: | --- |
| Windows 10 Enterprise ARM32 15035 | 1,012 | 343 | 324 | 0 |
| [12 月 4 日现场 RAM](<../2026-12-04-passive-audio-host-path.json>) | 581 | 201 | 179 | 仓库 0；另附现场版 1 |
| [12 月 5 日现场 RAM](<../2026-12-05-passive-cpu-mp-channel-history.json>) | 581 | 201 | 179 | 仓库 0；另附现场版 1 |

每一项都从固定摘要的归档重新提取；两份 RAM 还核对整幅镜像、内嵌 WIM 和 DSDT 模板体。每个镜像的 SYSTEM 与 DRIVERS 两份注册表合并后，登记的包目录与实际 DriverStore 一致。另行检查了系统 INF 目录、组件存储、其余路径和随附的包。两份 RAM 的 WIM 不同，但 581 个 INF 的路径及各自摘要全部一致，两份注册表各自的摘要也一致。因此不是两套可供选择的驱动配置。[完整回执](<receipt.json>)

### 板载设备和播放端点不是同一设备

现场设备实例是 `ACPI\MOCH0002\0`。两幅固件都含相同的 611 字节 DSDT 模板体；解码后，`\_SB.AUD0` 的 `_HID` 是 `MOCH0002`，`_UID` 为 0，没有 `_CID` 或 `_CLS`。除了确认的硬件 ID `ACPI\MOCH0002`，还用 `ACPI\VEN_MOCH&DEV_0002`、`*MOCH0002`、`MOCH0002` 三种写法检查索引和型号行。后三项只是查询词；现场照片没有给出 Windows 完整的硬件或兼容 ID 列表及其顺序。

三份镜像的仓库均能命中音频端点 `MMDEVAPI\AUDIOENDPOINTS`（安装配置 `NO_DRV`，无关联服务）、USB 音频和 HD Audio。HD Audio 的阳性对照来自兼容 ID 一栏，硬件 ID 栏为空。它们支持的是各自的设备，不能据此认定有驱动可接管 `AUD0`。

两份 RAM 唯一的板载命中都是同一条：`Mocha.NTarm.10.0...15035` 型号段第 14 行把 `ACPI\MOCH0002` 指向 `Render`。独立扫描原文，全镜像只有这行出现 `MOCH0002` 或 `VEN_MOCH`；桌面镜像一次也没有。没有无法解析的 INF 或待处理的解析警告。检查只解析制造商引用的型号段，不模拟 Windows 实际匹配、驱动排名或加载。[解析方法](<models.py>) · [十组解析测试](<test_models.py>)

### 对真机实验的影响

两份随附包的具名 INF、SYS 目录成员、目录主签名和 SYS 内嵌签名均通过已有现场证书核验。实际 SYS 的 SHA-256 以 `69cf582b` 开头；去除允许的签名封装差异后，对应已批准的现场程序，不是以 `a535dab9` 开头的拆分版。本次没有启动系统，也没有改变设备、信任证书或安全策略。不要专为这些镜像重复上板。下一次听测仍需现行策略接受的修正包和对应板表；条件具备后先通知操作者。[修正版与听测判据](<../audio-split-readiness/README.md>)

从 Mocha 项目根目录复验：

```sh
/usr/bin/python3 -B -W error -m unittest discover -s triad-r7/audio-store-match -p test_models.py
/usr/bin/python3 -B -W error triad-r7/audio-store-match/check.py --verify
```

两次从原镜像提取得到相同回执，SHA-256 为 `0e2d2bccf222d5690f181534eec8d8e7a564a616e3cbb703ed25098df0f620e9`。[镜像读取和核验](<check.py>)
