#!/usr/bin/python3 -B
"""The flash tool as a download, without a system package.   pack.py linux|windows FILE.zip   (windows needs windows/flash.exe)"""
from pathlib import Path
import sys
import zipfile

HERE = Path(__file__).resolve().parent
TOP = '小米平板1刷系统工具'
READ_ME = """小米平板 1 刷系统工具
====================

把做好的 Windows 系统包写进内存卡，给小米平板 1（mocha）用。

怎么打开
{open}

系统包要自己放进来
  这个下载里只有工具，没有 Windows。系统包里有微软、NVIDIA 和 Broadcom 的文件，不能公开发布。
  把自己做好的“系统”文件夹放到这个文件旁边，再打开工具。没有它，工具会告诉您缺什么，不会往下走。

要知道的
  * 会清空整张内存卡。请先备份。
  * 只能刷到内存卡。刷到平板的内部存储暂时不支持。
  * 平板要先装好启动菜单，插了卡才进得了 Windows。
  * 这是半成品，后果自负。
"""
OPEN = {'linux': '  右键点“刷系统”→“作为程序运行”。写卡的时候会问这台电脑的密码。\n  Ubuntu 24.04 上要先装：python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 ntfs-3g wimtools pkexec',
        'windows': '  双击“刷系统.exe”，在弹出的窗口里点“是”。需要 64 位的 Windows 10（1703）或更新的版本。\n  程序没有数字签名，Windows 可能会提醒“未知发布者”。'}


def main():
    kind, out = sys.argv[1], Path(sys.argv[2])
    files = {'先看这里.txt': (READ_ME.format(open=OPEN[kind]).replace('\n', '\r\n').encode('utf-8-sig'), 0o644)}
    if kind == 'linux':
        files['刷系统'] = ((HERE / '刷系统').read_bytes(), 0o755)
        for n in ('刷系统.py', 'writer.py', 'words.json'):
            files['程序/' + n] = ((HERE / 'app' / n).read_bytes(), 0o755 if n.endswith('.py') else 0o644)
    else:
        files['刷系统.exe'] = ((HERE / 'windows/flash.exe').read_bytes(), 0o755)
    licence = HERE.parent / 'LICENSE'
    if licence.is_file():
        files['LICENSE.txt'] = (licence.read_bytes(), 0o644)
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for n, (data, mode) in files.items():
            i = zipfile.ZipInfo(f'{TOP}/{n}', (2026, 12, 27, 0, 0, 0))
            i.external_attr, i.compress_type, i.create_system = (0o100000 | mode) << 16, zipfile.ZIP_DEFLATED, 3
            z.writestr(i, data)
    print(out, out.stat().st_size, *files)


if __name__ == '__main__':
    main()
