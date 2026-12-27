#!/usr/bin/python3 -B
"""把项目按用途分开放：驱动、UEFI、系统、软件、测试、说明。

  python3 -B 整理.py          建好或更新分类（有了新文件夹再运行一次就行）
  python3 -B 整理.py --撤销   去掉分类，回到原来的样子

分类里放的是入口（链接），真正的文件一个都不搬：一千多个脚本写死了原来的位置，还用哈希互相锁着，搬了就坏。
旧的一大堆写进 .hidden，文件管理器里看不见；想看按 Ctrl+H。本脚本只建和删链接，遇到真文件不碰。
"""
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
T = 'triad-r7/'
R = 'build/windows-triad-r7/'
TOPS = ('驱动', 'UEFI', '系统', '软件', '测试', '说明')
OWN = (*TOPS, '刷机包', '整理.py', '看这里.md')

# 分类里的位置 -> 原来的文件夹或文件；名字写成“新名字=原位置”时换名
FIXED = {
    '驱动/声卡': [T + 'audio-fifo', 'audio-windows', 'audio-speaker', '签好名的成品=' + R + 'audio-fifo-release'],
    '驱动/WiFi': [T + 'wifi-signal-1', T + 'wifi-card-6', T + 'wifi-once', T + 'wifi-card-5', T + 'wifi-connect-2', T + 'wifi-card-4', 'wifi', 'wifi-board', 'wifi-ndis', '签好名的成品=' + R + 'wifi-card-4-release'],
    '驱动/触摸、按键和电量': [T + 'battery-1', T + 'battery-card-1', 'touch', '签好名的成品=' + R + 'battery-card-1-release'],
    '驱动/触摸、按键和电量/以前的': [T + 'keys-1', T + 'keys-2', T + 'keys-card-1', T + 'keys-card-2', 'touch-platform', 'touch-win32'],
    '驱动/显卡': [T + 'gpu-windows-driver', T + 'gpu-direct3d', T + 'gpu-card-1', T + 'gpu-card-2', T + 'gpu-card-3', T + 'gpu-card-4', '签好名的成品=' + R + 'gpu-card-1-release', '签好名的分辨率驱动第二版=' + R + 'gpu-card-2-release'],
    '驱动/显卡/以前的': ['gpu-r6', T + 'car-owner-audit'],
    '驱动/屏幕分辨率': [T + 'display-modes-3', T + 'display-modes-2', T + 'display-modes-1', T + 'display-card-1', '签好名的成品=' + R + 'display-card-1-release'],
    '驱动/TF 卡': ['windows-desktop/sdmmc3-driver', T + 'sd-once-1', T + 'sd-card-2', T + 'sd-speed-1', T + 'sd-card-1', T + 'sd-reset-fix'],
    '驱动/内部存储': [T + 'emmc-1', T + 'emmc-card-1', T + 'emmc-2', T + 'emmc-card-2', T + 'emmc-3', T + 'emmc-card-3'],
    '驱动/USB 口和充电': [T + 'usb-otg-1', T + 'usb-card-1'],
    '驱动/CPU 自动调频': [T + 'cpu-dvfs-2', T + 'cpu-dvfs-1'],
    '驱动/证书和签名': [T + 'driver-cert-dates', 'windows-desktop/signing-probe', 'windows-desktop/avwifi-package'],
    '驱动/声卡/以前的': [T + 'ks-route', T + 'endpoint-owner'],
    'UEFI/启动菜单和合并固件': ['平板里现在的（第 4 版）=' + T + 'boot-merge-4', '正在测试的（第 11 版）=' + T + 'boot-merge-6'],
    'UEFI/启动菜单和合并固件/以前的': [T + 'boot-menu', T + 'boot-merge', T + 'boot-merge-2', T + 'boot-merge-3', T + 'boot-merge-5'],
    'UEFI/临时启动': ['launcher', T + 'android-kexec', 'desktop-boot', T + 'wifi-desk4'],
    'UEFI/四个核': [T + 'cpu-ap-desk4'],
    'UEFI/四个核/以前的': ['cpu-r6', T + 'timer-halext-board'],
    'UEFI/频率和内存': [T + 'cpu-freq-1020-2', T + 'mem-top-2', T + 'cpu-freq-1020', T + 'mem-top', T + 'freq-mem', T + 'cpu-volt-probe'],
    'UEFI/关机和重启': [T + 'shutdown-reset'],
    'UEFI/触摸支持': ['touch-efi'],
    'UEFI/板级和探测': [T + 'board', T + 'passive-board', T + 'handoff-probe', T + 'image.py', T + 'passive_image.py', 'patches'],
    '系统/中文': ['zh-cn'],
    '系统/D 盘分区': [T + 'card-data-1'],
    '系统/蓝屏时显示参数': [T + 'stop-screen-1'],
    '系统/程序打不开（盾牌）': [T + 'uac-diag'],
    '系统/桌面和安装': ['windows-desktop', 'desktop', T + 'media'],
    '软件/设备管理软件': ['control-center'],
    '软件/刷系统工具（源码）': ['flash-tool'],
    '软件/放到 GitHub（脚本和说明）': ['github'],
    '软件/x86 兼容层 x86run': ['x86run', '最早的试验=x86-run'],
    '测试/平板上跑的': [T + 'a32test-1', 'audio-wifi-check', 'cpu-gpu-check', '旧系统的现场记录=av-pe-r6'],
    '测试/虚拟机': ['native-pe-qemu', 'qemu_full_windows.py', 'qemu_smoke.py', 'qemu-arm.config', 'make_winprobe_disk.py'],
    '说明': ['README.md', 'CURRENT.md', 'HANDOFF-2026-12-11.md', 'CLEANUP-2026-12-19.md', T + 'EXPERIMENT-HOLDS.md', T + 'PASSIVE-FIELD.md'],
}
# 剩下的按名字归类，先配上的算
BY_NAME = [(r'triad-r7/qemu-', '测试/虚拟机'), (r'triad-r7/audio-', '驱动/声卡/以前的'), (r'triad-r7/wifi-', '驱动/WiFi/以前的'),
           (r'triad-r7/gpu-', '驱动/显卡/以前的'), (r'triad-r7/(battery|keys)-', '驱动/触摸、按键和电量/以前的'),
           (r'triad-r7/display-', '驱动/屏幕分辨率/以前的'), (r'triad-r7/sd-', '驱动/TF 卡/以前的'), (r'triad-r7/emmc-', '驱动/内部存储'),
           (r'triad-r7/boot-', 'UEFI/启动菜单和合并固件/以前的'), (r'triad-r7/cpu-', 'UEFI/四个核/以前的'),
           (r'(mocha_|winprobe|uefi\.config|mocha-chainload|Makefile|check_config\.py)', 'UEFI/最早的启动程序')]
RECORD = re.compile(r'triad-r7/\d{4}-\d\d-\d\d[a-z]?-?(?:T\d+\+0800-)?(.*)')
SKIP = re.compile(r'(build|__pycache__|triad-r7|\..*)$')                 # 编译产物和内部文件，不放进分类


def record(name):
    if name.startswith('card-'):
        return '测试/写卡记录'
    if re.search('partition|scratch|before-flash', name):
        return '测试/启动分区记录'
    return '测试/启动记录' if name.endswith('-boot.json') else '测试/真机结果'


def plan():
    links, lost = {}, []
    done = set()
    for place, items in FIXED.items():
        for item in items:
            name, _, source = item.rpartition('=')
            if (ROOT / source).exists():
                links[f'{place}/{name or Path(source).name}'] = source
                done.add(source)
    rest = [p.name for p in ROOT.iterdir() if p.name not in OWN and not SKIP.match(p.name)]
    rest += [T + p.name for p in (ROOT / 'triad-r7').iterdir() if not SKIP.match(p.name)]
    for source in sorted(set(rest) - done):
        m = RECORD.match(source)
        place = record(m[1]) if m else next((where for rule, where in BY_NAME if re.match(rule, source)), None)
        if place is None and source.startswith(T + 'r6-'):
            place = '测试/真机结果'
        if place is None:
            lost.append(source)
            place = '还没分类'
        links[f'{place}/{Path(source).name}'] = source
    return links, lost


def clear():
    """只删自己建的链接和空文件夹。"""
    kept = []
    for top in (*TOPS, '还没分类'):
        for folder, dirs, files in os.walk(ROOT / top, topdown=False):
            for name in (*dirs, *files):
                p = Path(folder, name)
                if p.is_symlink():
                    p.unlink()
                elif p.is_file():
                    kept.append(p.relative_to(ROOT).as_posix())
            if not any(Path(folder).iterdir()):
                Path(folder).rmdir()
    return kept


def main():
    undo = sys.argv[1:] == ['--撤销']
    if sys.argv[1:] and not undo:
        raise SystemExit(__doc__)
    hidden = ROOT / '.hidden'
    kept = clear()
    if undo:
        hidden.unlink(missing_ok=True)
        print('已撤销：分类没有了，原来的文件都在原处')
    else:
        links, lost = plan()
        for place, source in links.items():
            p = ROOT / place
            p.parent.mkdir(parents=True, exist_ok=True)
            p.symlink_to(os.path.relpath(ROOT / source, p.parent))
        broken = [place for place in links if not (ROOT / place).exists()]
        if broken:
            raise SystemExit('链接断了：' + ', '.join(broken))
        hidden.write_text(''.join(n + '\n' for n in sorted(p.name for p in ROOT.iterdir()
                                                             if p.name not in (*OWN, '还没分类') and not p.name.startswith('.'))))
        print(f'分好了：{len(links)} 个入口')
        for top in TOPS:
            print(f'  {top}: {sum(k.startswith(top + "/") for k in links)}')
        if lost:
            print('还没分类：', ', '.join(lost))
    if kept:
        print('这些是真文件，没有动：', ', '.join(kept))


if __name__ == '__main__':
    main()
