# gpu-card-4：改好的 Direct3D 测试，写进 TF 卡

**状态（2026-12-27 22:24）：在平板上跑过，机主：“绿”，三部分全部通过【真机】（`../2026-12-27-gpu-direct3d-3-field.json`）。日志还没有读。** 2026-12-27 21:54 机主说“卡已插回，写卡吧”后写进 TF 卡，读回一致，注册表和旁边 4,033 个文件没有变。写卡回执 `../2026-12-27T215355+0800-card-gpu-4.json`（`4565aca49204b3817ca363f4844a36857954260103e2456b51fc548a3973504a`）。

只换 `C:\MochaGpu` 里的三个文件，换掉 `../gpu-card-3` 写的那几个：

| 文件 | 字节 | SHA-256 |
|---|---|---|
| `mochaum.dll` | 6,451,200 | `f5564f28981b30c4fdcc26d2f8b2c936b27d2d07ea583b32a234964f5fbbf587` |
| `mochad3d.exe` | 56,832 | `cc4bf26f13e9bed8afac77c5ed128325b3e60179a341911b450fc321c556d8b1` |
| `D3D-TEST.cmd` | 2,081 | `45f019673176ac78323c2d49842daf572e920ab30eff47b11821ccce75f1938b` |

不动注册表和任何驱动，屏幕驱动也不动。都是普通程序，不用签名，也不会自己启动。每个文件先核对哈希，卡上是别的内容就拒绝。

```bash
python3 -B triad-r7/gpu-card-4/card.py check --device /dev/sdX
```

```bash
python3 -B triad-r7/gpu-card-4/card.py write --device /dev/sdX --owner-said-write
```

## 在平板上怎么试

“此电脑”→ C 盘 → `MochaGpu`，双击 `D3D-TEST`，几分钟。会依次跑三部分：驱动单独画；经过 Windows 自己的 Direct3D 画；开一个窗口，立方体转 15 秒。绿是都过，黄是第一部分过、后面有没过的，红是第一部分没过。拍一张照，然后从开始菜单正常关机，等屏幕全黑再拔卡：

```bash
python3 -B triad-r7/gpu-card-4/card.py results --device /dev/sdX
```

不想要了：`card.py restore --device /dev/sdX --owner-said-restore`，删掉这三个文件和测试结果，别的文件不碰。

## 写卡以前查过什么【离线】

`card.py` 的判断在临时文件夹里对过 13 种情况：只查不写、写入、重复写、撤回、重复撤回、卡上没有时写入、断开后接着写、断开后撤回、陌生文件、没有正常关机、休眠等。对真卡只读跑过一次 `check`，因为没有正常关机而拒绝，和预期一样。
