#!/usr/bin/python3 -B
"""The flash tool as a download: the tool, what it needs to make a system package, and the boot firmware. No Windows.

  pack.py linux|windows FILE.zip      (windows needs windows/flash.exe)

made/ has what cannot be built on another computer: additions.json and ours.bin.gz (additions.py), and the boot firmware (../triad-r7/touch-any-1)."""
import gzip
import hashlib
import json
from pathlib import Path
import sys
import zipfile

HERE = Path(__file__).resolve().parent
MADE = HERE / 'made'
OUT = HERE.parent / 'build'
SOURCES = {'additions.json': OUT / 'flash-tool/additions/additions.json', 'ours.bin.gz': OUT / 'flash-tool/additions/ours.bin.gz',      # where they are in the project
           'boot.img': OUT / 'windows-triad-r7/tf-ap-desk4-touch-any-1/mocha-tf-ap-desk4-touch-any-1.img'}
BOOT = '775b0daf3f6bf519739a1058300359e72edcd1a36239b1e7575b51d8d56a89f1'
TOP = '小米平板1刷系统工具'
READ_ME = """小米平板 1 刷系统工具
====================

用你自己的 Windows 10 ARM32（15035）映像，做成小米平板 1（mocha）能用的系统，写进内存卡。

怎么打开
{open}

第一次用，照着这几步做
  1. 准备好 Windows 映像：Windows 10 的 ARM32 版，版本号 10.0.15035，企业版，英文，没有改过。
     要用的是安装光盘里 sources 文件夹的 install.wim。
     这里没有它，也不能告诉你去哪里下载：它是微软的，没有正式公开过。选错了没关系，工具会马上说哪里不对。
  2. 想要 WiFi，再准备小米官方系统 V9.2.4.0.KXFCNEK 的完整包（zip）。没有也能做，只是没有 WiFi。
  3. 打开工具，选好映像，点“开始制作”。要空出大约 2 GB 的地方，几分钟就好。
  4. 照着提示写进内存卡。会清空整张卡，请先备份。卡至少 16 GB，建议 64 GB。
  5. 从电脑启动平板：
       拔掉平板的线，关机；按住音量减和电源键，进到 fastboot 画面；用数据线连上电脑，运行
       fastboot boot 平板固件/带无线-从电脑临时启动.img
     fastboot 在谷歌的“Android SDK Platform-Tools”里。平板里什么都不会改，关机再开就回到安卓。

要知道的
  * 用这个工具做出来的系统，还没有在平板上开过机。各个驱动在平板上都用过，可是从原版映像开始的这一整套还没有。请用一张空卡试。
  * 只能刷到内存卡。刷到平板的内部存储暂时不支持。
  * 小米平板 1 有三种触摸芯片。启动固件三种都会认，但真机上只试过 Atmel 1664T。没认出来的话，屏幕上会有几行 MTCH 开头的字，
    停 8 秒，再没有触摸地启动。请拍下那几行，发到项目网页的 Issues。这套系统里还没有 USB 驱动，接鼠标也用不了。
  * 启动固件会把处理器定在 1.02 GHz，没有过热保护。平板发烫就关机。
  * 做好的“系统”文件夹里有微软的文件，请只给自己用，不要发到网上。
  * 这是半成品，后果自负。

里面有什么
  制作        做系统包要用的东西：驱动、设置和文件清单。都是这个项目自己做的，或者只是文件的名字和编号。
  平板固件    启动固件，U-Boot 改的，源码在项目网页上。
"""
OPEN = {'linux': '  右键点“刷系统”→“作为程序运行”。写卡的时候会问这台电脑的密码。\n  Ubuntu 24.04 上要先装：python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 ntfs-3g wimtools pkexec',
        'windows': '  双击“刷系统.exe”，在弹出的窗口里点“是”。需要 64 位的 Windows 10（1703）或更新的版本。\n  程序没有数字签名，Windows 可能会提醒“未知发布者”。'}


def made(name):
    return (MADE / name if (MADE / name).is_file() else SOURCES[name]).read_bytes()


def main():
    kind, out = sys.argv[1], Path(sys.argv[2])
    files = {'先看这里.txt': (READ_ME.format(open=OPEN[kind]).replace('\n', '\r\n').encode('utf-8-sig'), 0o644)}
    if kind == 'linux':
        files['刷系统'] = ((HERE / '刷系统').read_bytes(), 0o755)
        for n in ('刷系统.py', 'maker.py', 'writer.py', 'words.json'):
            files['程序/' + n] = ((HERE / 'app' / n).read_bytes(), 0o755 if n.endswith('.py') else 0o644)
    else:
        files['刷系统.exe'] = ((HERE / 'windows/flash.exe').read_bytes(), 0o755)
    additions, ours, boot = (made(n) for n in SOURCES)
    want = json.loads(additions)['ours']
    if (len(ours) < 1 << 20) or hashlib.sha256(gzip.decompress(ours)).hexdigest() != want['sha256'] or hashlib.sha256(boot).hexdigest() != BOOT:
        sys.exit('made/ does not fit together')
    files.update({'制作/additions.json': (additions, 0o644), '制作/' + want['file']: (ours, 0o644), '制作/capture.ini': ((HERE / 'capture.ini').read_bytes(), 0o644),
                  '平板固件/带无线-从电脑临时启动.img': (boot, 0o644)})
    licence = HERE.parent / 'LICENSE'
    if licence.is_file():
        files['LICENSE.txt'] = (licence.read_bytes(), 0o644)
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for n, (data, mode) in files.items():
            i = zipfile.ZipInfo(f'{TOP}/{n}', (2026, 12, 30, 0, 0, 0))
            i.external_attr, i.compress_type, i.create_system = (0o100000 | mode) << 16, zipfile.ZIP_DEFLATED, 3
            z.writestr(i, data)
    print(out, out.stat().st_size, *files)


if __name__ == '__main__':
    main()
