# 显卡频率测试，第二版（`gpu-speed-2`）

**状态（2026-12-30）：写好，在电脑上查过【离线】；由 `../gpu-card-16` 03:44 写进 TF 卡，逐字节读回一致（机主：“写卡”，已用掉；回执 `../2026-12-30T034443+0800-card-gpu-16.json`）。平板上 `D3D-TEST`、`WINDOW-TEST`、`GPU-SPEED` 三样都是绿的【真机】（机主，2026-12-30 约 04:00：“测试三样都是绿色的”）；记录 11:34 读完，和颜色一致，没有一项错（`../2026-12-30f-gpu-10-field.json`）。** 它回答什么、颜色是什么意思，见 `../gpu-speed-1/README.md`，都没有变。

## 改了什么

平板上那次约 129 秒就结束了，没有留下结果文件。多半是打开了程序 `gpu-speed.exe` 而不是脚本 `GPU-SPEED.cmd`：Windows 不显示后缀，两个看起来同名【推断】。程序自己不写记录，跑完窗口就没了。

现在两个都可以打开。直接打开程序时，它自己把记录写进 `%LOCALAPPDATA%\MochaGpu\speed.txt`，先说明要等六分钟，跑完窗口留着让人拍照。只是不会变颜色，最后一行写着结论。`GPU-SPEED.cmd` 没有变。

测试内容、着色器和判据和第一版相同。

## 电脑上查过什么【离线】

`test.py`，结果在 `checks.json`：第一版的 18 项，下面换成 `../gpu-direct3d` 第十版；再加两项“直接打开程序”，在 Wine 里和用平板的指令各一次。

真显卡在每一档到底怎样，只有平板能回答。

```bash
python3 -B triad-r7/gpu-speed-2/build.py --verify
```

```bash
python3 -B triad-r7/gpu-speed-2/test.py --prefix 自己的Wine文件夹 --windows 放着那两个文件的文件夹
```

| 文件 | 字节 | SHA-256 |
|---|---|---|
| `gpu-speed.exe` | 21,504 | `702a8687f3474596bb39783f9a6e32eab177d886062ade7a3611075daff99a2c` |
| `GPU-SPEED.cmd` | 1,295 | `f8b0462e30760676445c95f78df3a4987c0f34e79f319ee0c3f9a5d1869d5b84` |
