#!/usr/bin/python3 -B
"""What the driver wrote down about the battery in its last run: what the two chips have said, what Windows was told. Read-only.

  notes.py --device /dev/sdX    copy registry and logs from the card (../wifi-card-1/logs.py does it, read-only) and tell the notes
  notes.py --copy FOLDER        tell the notes in an earlier copy
  notes.py --record FILE        tell the 740 bytes as they are in the registry

The driver keeps one record, in the value MochaBattery of its device (src/batdev.h, MOCHA_BATTERY_NOTES). The newest values may only be in the
registry's own log on the card. As in ../keys-2/notes.py that log is applied to a private copy, nothing is written to the card.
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
VERSION, SIZE, DIARY, FIRST = 1, 740, 40, 8
STATUS = {0xc000000e: '芯片没有应答', 0xc00000b5: '总线一直不动', 0xc0000185: '总线出错', 0xc00000a3: '总线控制器没准备好', 0xc000009a: 'Windows 没给资源', 0x103: '还没有登记过', 0xc0000059: '版本不对'}
WHY = ('报给 Windows 的变了', '电量芯片没答', '电量芯片答得不像话', '充电芯片没答', '在等读数一致', '定时记一笔')
INPUT = ('没有插', '电脑 USB 口', '充电器', '平板在给别的设备供电')
CHARGE = ('不在充', '小电流预充', '正在充', '充满了')


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


def signed(v): return v - 65536 if v > 32767 else v


def parse(blob):
    if len(blob) != SIZE or struct.unpack_from('<II', blob) != (VERSION, SIZE): raise SystemExit(f'不是这个驱动的电量记录: {len(blob)} 字节')
    n = struct.unpack_from('<13I4H2I', blob); at = struct.calcsize('<13I4H2I'); lines, count = [], n[18]
    for i in range(DIARY):
        when, flags, percent, shown, mv, ma, kelvin10, charger, state = struct.unpack_from('<IHBBHHHBB', blob, at + 16 * i)
        lines.append(dict(second=when & 0xffffff, why=when >> 24, flags=flags, percent=percent, shown=shown, mv=mv, ma=signed(ma), kelvin10=kelvin10, charger=charger, state=state & 15, agree=state >> 4))
    if count <= DIARY: lines, lost = lines[:count], 0
    else:       # the first ones stay, the others go round
        turn = (count - FIRST) % (DIARY - FIRST); lines, lost = lines[:FIRST] + lines[FIRST + turn:] + lines[FIRST:FIRST + turn], count - DIARY
    asked = struct.unpack_from('<8I', blob, at + 16 * DIARY)
    return dict(open_status=n[2], class_status=n[3], found=n[4:10], gauge_status=n[10], charger_status=n[11], charger_id=n[12], remaining=n[13], full=n[14], design=n[15], unit=n[16], batteries=n[17],
                count=count, lost=lost, lines=lines, tags=asked[0], informations=asked[1], statuses=asked[2], notifies=asked[3], gauge_failures=asked[4], charger_failures=asked[5], nonsense=asked[6], rounds=asked[7])


def status(v): return f"{STATUS.get(v, '原因不明')}（{v:#010x}）"
def state(s): return {2: '用电池', 1: '接着电源，没在充', 5: '接着电源，在充', 3: '接着电源，但电池在放电'}.get(s, f'编号 {s}')
def plug(c): return f"{INPUT[c >> 6]}，{'有电' if c & 4 else '没电'}，{CHARGE[c >> 4 & 3]}"


def line(l):
    why = '、'.join(w for i, w in enumerate(WHY) if l['why'] >> i & 1); s = l['second']
    said = f"电量芯片说 {l['percent']}%" if l['percent'] != 255 else '电量芯片这次没问或没答'
    known = f"{l['mv']} mV，{l['ma']:+} mA，{l['kelvin10'] / 10 - 273.15:.1f}°C" if l['mv'] else '还没有读数'
    told = f"报给 Windows: {l['shown']}%，{state(l['state'])}" if l['shown'] != 255 else '报给 Windows: 没有电池'
    return f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02} {said}（{known}，标志 {l['flags']:#x}）；充电芯片 {l['charger']:#04x}: {plug(l['charger'])}；{told}" + (f"，已有 {l['agree']} 次一致" if l['agree'] else '') + f"（{why}）"


def tell(n):
    """The record in words, one line for each subject."""
    if n['open_status']: yield f"电量没有启用: 驱动没拿到寄存器，{status(n['open_status'])}。触摸和按键不受影响"; return
    yield 'Windows 的电池接口: ' + ('登记好了' if not n['class_status'] else f"没有登记好，{status(n['class_status'])}")
    last = next((l for l in reversed(n['lines']) if l['shown'] != 255), None) if n['lines'] and n['lines'][-1]['shown'] != 255 else None
    yield '最后报给 Windows 的: ' + (f"{last['shown']}%，{state(last['state'])}" if last else '没有电池')
    if n['batteries']: yield f"电池出现过 {n['batteries']} 次；当时剩 {n['remaining']} mAh，充满是 {n['full']} mAh，出厂 {n['design']} mAh；每 1% 按 {n['unit']} mWh 报"
    for name, count, code in (('电量芯片', n['gauge_failures'], n['gauge_status']), ('充电芯片', n['charger_failures'], n['charger_status'])):
        yield f"{name}: 问了 {n['rounds']} 轮里" + (f"有 {count} 轮没答全，最后一次: {status(code)}" if count else '没有失败过')
    if n['nonsense']: yield f"电量芯片答得不像话: {n['nonsense']} 轮"
    yield f"Windows 问过: 电池编号 {n['tags']} 次，电池资料 {n['informations']} 次，当前电量 {n['statuses']} 次"


def details(n):
    f = n['found']; yield f"细节: 固件留下的 I2C2: 时钟{'开' if f[3] & 1 else '关'}{'、在复位' if f[3] & 2 else ''}，来源 {f[4]:#x}，配置 {f[5]:#x}，引脚 {f[0]:#x} {f[1]:#x}，端口 T 模式 {f[2]:#x}"
    if n['charger_id']: yield f"细节: 充电芯片的型号字节 {n['charger_id'] & 255:#04x}"
    yield f"细节: 日记 {n['count']} 条" + (f"，中间 {n['lost']} 条已被盖掉" if n['lost'] else '')
    for i, l in enumerate(n['lines']):
        if n['lost'] and i == FIRST: yield '        ……'
        yield '        ' + line(l)


def show(blob):
    n = parse(blob)
    for text in (*tell(n), *details(n)): print(' ', text)


def records(logs, folder, value='MochaBattery'):
    """That value of every device of the touch driver, and when its key was written."""
    hive, now = logs.registry(folder); top = logs.desk.dm.hive_node(hive, f'ControlSet{now:03}\\Enum\\ACPI\\MCHA0001')
    for node in hive.node_children(top) if top else []:
        own = hive.node_get_child(node, 'Device Parameters')
        for v in hive.node_values(own) if own else []:
            if hive.value_key(v) == value: yield hive.node_name(node), datetime.fromtimestamp(hive.node_timestamp(own) / 10**7 - 11644473600, timezone.utc), hive.value_value(v)[1]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument('--device')
    where.add_argument('--copy', type=Path)
    where.add_argument('--record', type=Path)
    a = ap.parse_args()
    if a.record: return show(a.record.read_bytes())
    keys, logs = module('mocha_keys_2_notes', HERE.parent / 'keys-2/notes.py'), module('mocha_card_logs', HERE.parent / 'wifi-card-1/logs.py')
    folder = a.copy or keys.copy(logs, a.device); print('副本:', folder)
    old = (folder / 'SYSTEM').read_bytes(); hive, done = keys.with_its_log(old, keys.journals(folder))
    with tempfile.TemporaryDirectory() as t:
        if struct.unpack_from('<I', old, 4) == struct.unpack_from('<I', old, 8): print('上次 Windows 是正常关机的')
        else: print('上次 Windows 没有正常关机' + (f'：注册表自己的日志里还有 {done} 条，已经补上（只在副本里）' if done else '，注册表自己的日志里也没有更新的内容：下面可能是更早一次运行的'))
        (Path(t) / 'SYSTEM').write_bytes(hive); found = [(n, w, bytes(b)) for n, w, b in records(logs, Path(t))]
    if not found: raise SystemExit('卡上还没有电量的记录：带电量的驱动没有运行过')
    for name, when, blob in found:
        print(f'电量的记录（最后写于平板时钟 {when:%Y-%m-%d %H:%M:%S} UTC）:'); show(blob)


if __name__ == '__main__':
    main()
