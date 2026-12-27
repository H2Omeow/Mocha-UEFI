#!/usr/bin/python3 -B
"""What the driver with the keys wrote down in its last run: which touch chip the tablet has, which keys have been pressed, how the light behaved.
Read-only.

  notes.py --device /dev/sdX    copy registry and logs from the card (../wifi-card-1/logs.py does it, read-only) and tell the notes
  notes.py --copy FOLDER        tell the notes in an earlier copy
  notes.py --record FILE        tell the 92 bytes as they are in the registry

The driver keeps one record, in the value MochaKeys of its device, and writes it when something in it changes (src/keydev.h, MOCHA_KEY_NOTES).
"""
import argparse
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import struct
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
SIZE = 92
KEYS = ('电源', '音量加', '音量减', '菜单', '主页', '返回')
CHIP = {0x20: '新思 S7040', 0x4a: '爱特梅尔 maXTouch'}
VARIANT = {4: ' 1664T', 11: ' 1066T'}
MODE = {1: 'F11', 2: 'F12', 3: '普通模式', 4: 'HID 模式'}
READER = ('固件读触摸，三个触摸键不能用', '固件读触摸，驱动读三个触摸键', '驱动自己读触摸和三个触摸键')
RESULT = ('找到了按键', '固件没说是哪种触摸芯片（固件里没有触摸，或者太旧）', '固件没找到触摸芯片，或者不是认识的两种', '总线不是固件应该留下的样子', '芯片没有按预期回答',
          '芯片说自己没有按键', '芯片里的按键功能是关着的', '起初能用，后来连着失败太多次，驱动不再读按键')
LIT = ('灭', '亮', '不确定')
EVIDENCE = ('HID 编号', '家族', '型号', '校验值', 'T5', 'T9', 'T100', 'T7', 'T7 睡着', 'T7 醒着')


def parse(blob):
    if len(blob) != SIZE: raise SystemExit(f'不是这个驱动的记录: {len(blob)} 字节')
    n = struct.unpack('<23I', blob)
    if n[:2] != (1, SIZE): raise SystemExit(f'不是这个版本的记录: {n[:2]}')
    byte = lambda i, k: n[i] >> 8 * k & 255
    return dict(version=n[0], size=n[1], create=n[2], board=n[3], lines=n[4:10], kind=byte(10, 0), result=byte(10, 1), mode=byte(10, 2), address=byte(10, 3), variant=byte(11, 0),
                control=byte(11, 1), where=n[11] >> 16, evidence=n[12], failures=n[13], seen=n[14], brightness=byte(15, 0), lit=byte(15, 1), light_status=n[16], light_failures=n[17],
                submit_status=n[18], submit_failures=n[19], reports=n[20], lights=n[21], ticks=n[22])


def names(bits, wanted=KEYS): return '、'.join(k for i, k in enumerate(wanted) if bits >> i & 1) or '没有'
def word(table, i): return table[i] if i < len(table) else f'编号 {i}'


def tell(n):
    """The record in words, one line for each subject."""
    if n['board']:
        yield f"按键没有启用: 驱动没拿到寄存器，或按键线路没设成输入，状态 {n['board']:#010x}。触摸不受影响"
        return
    if n['create']:
        yield f"按键没有启用: Windows 没有接受按键设备，状态 {n['create']:#010x}。触摸不受影响"
        return
    chip = CHIP[n['address']] + VARIANT.get(n['variant'], '') + f"（地址 {n['address']:#04x}，{MODE.get(n['mode'], n['mode'])}）" if n['address'] in CHIP else '不知道'
    yield f'触摸芯片: {chip}'
    yield f"触摸键: {word(RESULT, n['result'])}；{word(READER, n['kind'])}" + (f"；读失败过 {n['failures']} 次" if n['failures'] else '')
    yield f"按过、驱动也认了的键: {names(n['seen'])}"
    if missing := ~n['seen'] & 63: yield f'还没有见过的键: {names(missing)}'
    mode, direction, levels = n['lines'][:3]
    held = sum(1 << i for i, line in enumerate((0, 6, 7)) if not levels >> line & 1)
    yield '按键线路: ' + ('是输入，设置正确' if mode & 0xc1 == 0xc1 and not direction & 0xc1 else '设置不对') + f'；驱动启动时按着的键: {names(held)}'
    light = f"屏幕灯: {word(LIT, n['lit'])}，开关过 {n['lights']} 次" + (f"，原来的亮度 {n['brightness']:#04x}" if n['brightness'] else '')
    yield light + (f"；没换成 {n['light_failures']} 次，最后一次的状态 {n['light_status']:#010x}" if n['light_failures'] else '')
    yield f"交给 Windows 的按键消息: {n['reports']} 条" + (f"；没收下 {n['submit_failures']} 次，后来重交，最后一次的状态 {n['submit_status']:#010x}" if n['submit_failures'] else '')


def details(n):
    yield '细节: 端口 Q 模式/方向/电平 ' + ' '.join(f'{x:#x}' for x in n['lines'][:3]) + '，引脚设置（电源、音量加、音量减） ' + ' '.join(f'{x:#x}' for x in n['lines'][3:])
    yield f"细节: 按键的位置 {n['where']:#x}，控制字节 {n['control']:#x}，爱特梅尔芯片认到: {names(n['evidence'], EVIDENCE)}"


def show(blob):
    n = parse(blob)
    for line in (*tell(n), *details(n)): print(' ', line)


def records(logs, folder):
    """The value MochaKeys of every device of the touch driver, and when its key was written."""
    hive, now = logs.registry(folder)
    top = logs.desk.dm.hive_node(hive, f'ControlSet{now:03}\\Enum\\ACPI\\MCHA0001')
    for node in hive.node_children(top) if top else []:
        own = hive.node_get_child(node, 'Device Parameters')
        for v in hive.node_values(own) if own else []:
            if hive.value_key(v) == 'MochaKeys':
                yield hive.node_name(node), datetime.fromtimestamp(hive.node_timestamp(own) / 10**7 - 11644473600, timezone.utc), hive.value_value(v)[1]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument('--device')
    where.add_argument('--copy', type=Path)
    where.add_argument('--record', type=Path)
    a = ap.parse_args()
    if a.record: return show(a.record.read_bytes())
    spec = importlib.util.spec_from_file_location('mocha_card_logs', HERE.parent / 'wifi-card-1/logs.py')
    logs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(logs)
    folder = a.copy or logs.copy(a.device)
    print('副本:', folder)
    found = list(records(logs, folder))
    if not found: raise SystemExit('卡上还没有按键驱动的记录：带按键的驱动没有运行过')
    for name, when, blob in found:
        print(f'按键驱动的记录（最后写于平板时钟 {when:%Y-%m-%d %H:%M:%S} UTC）:')
        show(blob)


if __name__ == '__main__':
    main()
