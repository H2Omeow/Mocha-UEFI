#!/usr/bin/python3 -B
"""What the driver wrote down about the plug in its last run: who was in it, when 5 V went out, how much a charger gave. Read-only.

  notes.py --device /dev/sdX    copy registry and logs from the card (../wifi-card-1/logs.py does it, read-only) and tell the notes
  notes.py --copy FOLDER        tell the notes in an earlier copy
  notes.py --record FILE        tell the record as it is in the registry

The driver keeps one record, in the value MochaUsb of its device (src/usbdev.h, MOCHA_USB_NOTES). For the battery see ../battery-1/notes.py.
"""
import argparse
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import struct
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('mocha_battery_1_notes', HERE.parent / 'battery-1/notes.py')
battery = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(battery)
HEAD, LINE, TAIL = '<10I13I13I8B10BBBI', '<I8BHHBBH', '<4I'
VERSION, LINES, FIRST = 1, 48, 16
SIZE = struct.calcsize(HEAD) + LINES * struct.calcsize(LINE) + struct.calcsize(TAIL)
PHASE = ('没在供电', '正在打开供电', '正在供 5V', '正在关掉供电')
WHY = ('', '没有转接头', '口上已经有电', '电量太低或不知道', '供电的引脚用不了', '芯片不回答', '充电芯片自己停了供电（过载？）', '下了命令但 5V 没出来', '驱动停下', '开机时就在供电，不是我们开的')
ACT = ('', '打开 5V', '关掉 5V', '还原', '认充电器', '改限流')
PORT = ('没认过', '电脑或普通口', '充电器', '数据线上有电压（设备，或有自己记号的充电器）')
MA = (100, 150, 500, 900, 1200, 1500, 2000, 3000)
LOCK = {0: '正常', 0xc0000034: '没有启用：显卡驱动还没有共用锁，所以认不出转接头，也不供电', 0x103: '还没试过', 0x80000011: '被别的驱动占着', 0xc00000a3: '控制器不是固件留下的样子', 0xc000009a: 'Windows 没给资源'}


def parse(blob):
    if len(blob) != SIZE or struct.unpack_from('<II', blob) != (VERSION, SIZE): raise SystemExit(f'不是这个驱动的 USB 口记录: {len(blob)} 字节')
    n = struct.unpack_from(HEAD, blob); at = struct.calcsize(HEAD); count = n[56]; lines = []
    for i in range(LINES):
        v = struct.unpack_from(LINE, blob, at + i * struct.calcsize(LINE))
        lines.append(dict(zip(('second', 'phase', 'why', 'act', 'id', 'status', 'input', 'config', 'port', 'mv', 'ma', 'percent', 'tries', 'fault'), v), second=v[0] & 0xffffff, kind=v[0] >> 24, ma=battery.signed(v[10])))
    if count <= LINES: lines, lost = lines[:count], 0
    else: turn = (count - FIRST) % (LINES - FIRST); lines, lost = lines[:FIRST] + lines[FIRST + turn:] + lines[FIRST:FIRST + turn], count - LINES
    rounds, failures, chip_failures, kicks = struct.unpack_from(TAIL, blob, at + LINES * struct.calcsize(LINE))
    return dict(open_status=n[2], lock_status=n[3], charger_status=n[4], feeds=n[5], cuts=n[6], limits=n[7], looks=n[8], fed_s=n[9], port=n[10:23], port_now=n[23:36], charger=n[36:44], pmic=n[44:54], charger_seen=n[54], pmic_seen=n[55],
                count=count, lost=lost, lines=lines, rounds=rounds, failures=failures, pmic_failures=chip_failures, kicks=kicks)


def line(l):
    s = l['second']; ident = {1: '转接头（ID 接地）', 0x10: '没有转接头', 0xff: 'ID 没问到'}.get(l['id'], f"ID 是别的 {l['id']:#04x}")
    parts = [f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02} {PHASE[l['phase'] & 3]}"]
    if l['why'] and l['phase'] in (0, 3): parts.append('原因: ' + (WHY[l['why']] if l['why'] < len(WHY) else str(l['why'])))
    parts.append(ident); parts.append('充电芯片没回答' if l['status'] == 0xff else f"充电芯片 {l['status']:#04x}: {battery.plug(l['status'])}")
    if l['status'] != 0xff and l['status'] & 0xc4 and l['status'] >> 6 != 3: parts.append(f"最多取 {MA[l['input'] & 7]} mA" + ('（休眠）' if l['input'] & 0x80 else ''))
    if l['port']: parts.append('认出: ' + PORT[l['port'] & 3])
    if l['act']: parts.append('动作: ' + ACT[l['act']] if l['act'] < len(ACT) else f"动作 {l['act']}")
    if l['tries']: parts.append(f"已失败 {l['tries']} 次")
    if l['fault']: parts.append(f"故障寄存器 {l['fault'] >> 8:#04x}，现在 {l['fault'] & 255:#04x}")
    parts.append(f"电池 {l['percent']}%，{l['mv']} mV，{l['ma']:+} mA" if l['percent'] != 255 else '电量还不知道')
    return '；'.join(parts) + ('（停下时）' if l['kind'] & 4 else '（定时记一笔）' if l['kind'] == 2 else '')


def port(w):
    if not w[0]: return '寄存器没映射上'
    text = f"时钟{'开' if w[0] & 1 else '关'}{'、在复位' if w[0] & 2 else ''}，PLLU {w[1]:#010x}，收发器时钟 {w[2]:#x} {w[3]:#x} {w[4]:#x}，省电 {w[5]:#x}"
    if w[0] & 3 != 1: return text + '：没有打开'
    text += f"，外壳 {w[6]:#x}"
    if not any(w[7:]): return text + '：收发器没有起来'
    return text + f"，模式 {w[7]:#x}（{'主机' if w[7] & 3 == 3 else '设备' if w[7] & 3 == 2 else '空闲'}），端口 {w[8]:#x}（{'连着设备' if w[8] & 1 else '没连设备'}{'，已启用' if w[8] & 4 else ''}），HOSTPC {w[9]:#x}，命令 {w[10]:#x}，状态 {w[11]:#x}"


def tell(n):
    if n['open_status']: yield f"USB 口的部分没有启用: {battery.status(n['open_status'])}。电量、触摸和按键不受影响"; return
    yield '电源芯片（认转接头、供电引脚）: ' + LOCK.get(n['lock_status'], f"出错 {n['lock_status']:#010x}")
    yield f"供电: 打开过 {n['feeds']} 次，一共供了 {n['fed_s']} 秒；关过 {n['cuts']} 次"
    yield f"充电: 认过 {n['looks']} 次充电器，改过 {n['limits']} 次限流"
    if n['failures']: yield f"充电芯片: {n['failures']} 次没回答，最后一次: {battery.status(n['charger_status'])}"
    if n['pmic_failures']: yield f"电源芯片: {n['pmic_failures']} 次没回答"
    now = n['port_now'] if any(n['port_now']) else n['port']; yield 'USB 主机控制器: ' + ('打开了，是主机' if now[0] & 3 == 1 and now[7] & 3 == 3 else '没有打开（或不是主机模式）')


def details(n):
    if n['charger_seen']: yield '细节: 充电芯片开始时的寄存器 0–7: ' + ' '.join(f'{b:02x}' for b in n['charger'])
    if n['pmic_seen']:
        c, a, l, vc, va, d, o, i, u, uv = n['pmic']; yield f"细节: 电源芯片开始时: ID 控制 {c:#04x}，回答 {a:#04x}；线 {l:#04x}；VBUS 控制 {vc:#04x}，回答 {va:#04x}；引脚方向 {d:#04x}，输出 {o:#04x}，输入 {i:#04x}；USB 收发器的电 {u:#04x} {uv:#04x}"
    yield '细节: USB 口，开始时: ' + port(n['port'])
    if any(n['port_now']): yield '细节: USB 口，最后一笔时: ' + port(n['port_now'])
    yield f"细节: 看了 {n['rounds']} 轮，喂看门狗 {n['kicks']} 次；日记 {n['count']} 条" + (f"，中间 {n['lost']} 条已被盖掉" if n['lost'] else '')
    for i, l in enumerate(n['lines']):
        if n['lost'] and i == FIRST: yield '        ……'
        yield '        ' + line(l)


def show(blob):
    n = parse(blob)
    for text in (*tell(n), *details(n)): print(' ', text)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument('--device')
    where.add_argument('--copy', type=Path)
    where.add_argument('--record', type=Path)
    a = ap.parse_args()
    if a.record: return show(a.record.read_bytes())
    keys, logs = battery.module('mocha_keys_2_notes', HERE.parent / 'keys-2/notes.py'), battery.module('mocha_card_logs', HERE.parent / 'wifi-card-1/logs.py')
    folder = a.copy or keys.copy(logs, a.device); print('副本:', folder)
    old = (folder / 'SYSTEM').read_bytes(); hive, done = keys.with_its_log(old, keys.journals(folder))
    with tempfile.TemporaryDirectory() as t:
        if struct.unpack_from('<I', old, 4) == struct.unpack_from('<I', old, 8): print('上次 Windows 是正常关机的')
        else: print('上次 Windows 没有正常关机' + (f'：注册表自己的日志里还有 {done} 条，已经补上（只在副本里）' if done else '，注册表自己的日志里也没有更新的内容：下面可能是更早一次运行的'))
        (Path(t) / 'SYSTEM').write_bytes(hive); found = [(n, w, bytes(b)) for n, w, b in battery.records(logs, Path(t), 'MochaUsb')]
    if not found: raise SystemExit('卡上还没有 USB 口的记录：带这一部分的驱动没有运行过')
    for name, when, blob in found:
        print(f'USB 口的记录（最后写于平板时钟 {when:%Y-%m-%d %H:%M:%S} UTC）:'); show(blob)


if __name__ == '__main__':
    main()
