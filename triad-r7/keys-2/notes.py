#!/usr/bin/python3 -B
"""What the driver with the keys wrote down in its last run: which touch chip the tablet has, which keys have been pressed, how the light behaved.
Read-only.

  notes.py --device /dev/sdX    copy registry and logs from the card (../wifi-card-1/logs.py does it, read-only) and tell the notes
  notes.py --copy FOLDER        tell the notes in an earlier copy
  notes.py --record FILE        tell the 164 bytes as they are in the registry (92 from the driver of keys-1, which had no lights)

The driver keeps one record, in the value MochaKeys of its device, and writes it when something in it changes (src/keydev.h, MOCHA_KEY_NOTES).
After a forced power-off the newest values are only in the registry's own log on the card. Windows would apply it at its next start; here it is
applied to a private copy. Nothing is written to the card.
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
SIZES = {1: 92, 2: 164}
KEYS = ('电源', '音量加', '音量减', '菜单', '主页', '返回')
CHIP = {0x20: '新思 S7040', 0x4a: '爱特梅尔 maXTouch'}
VARIANT = {4: ' 1664T', 11: ' 1066T'}
MODE = {1: 'F11', 2: 'F12', 3: '普通模式', 4: 'HID 模式'}
READER = ('固件读触摸，三个触摸键不能用', '固件读触摸，驱动读三个触摸键', '驱动自己读触摸和三个触摸键')
RESULT = ('找到了按键', '固件没说是哪种触摸芯片（固件里没有触摸，或者太旧）', '固件没找到触摸芯片，或者不是认识的两种', '总线不是固件应该留下的样子', '芯片没有按预期回答',
          '芯片说自己没有按键', '芯片里的按键功能是关着的', '起初能用，后来连着失败太多次，驱动不再读按键')
LIT = ('灭', '亮', '不确定')
DISPLAY = ('关着', '开着', '变暗了')
WHY = {0x80000011: '总线正忙', 0xc000000e: '背光芯片没有应答', 0xc00000b5: '背光芯片一直不回话', 0xc0000185: '总线出错', 0xc000009c: '写进去的和读回来的不一样', 0xc00000a3: '总线控制器没准备好', 0xc000003a: '还拿不到总线的锁'}
EVIDENCE = ('HID 编号', '家族', '型号', '校验值', 'T5', 'T9', 'T100', 'T7', 'T7 睡着', 'T7 醒着')


def parse(blob):
    if len(blob) not in SIZES.values(): raise SystemExit(f'不是这个驱动的记录: {len(blob)} 字节')
    n = struct.unpack(f'<{len(blob) // 4}I', blob)
    if SIZES.get(n[0]) != len(blob) or n[1] != len(blob): raise SystemExit(f'不是这个版本的记录: {n[:2]}')
    found, lit, count = (None, None, (*n[20:22], 0, n[22], 0)) if n[0] == 1 else (n[20:28], n[28:36], n[36:41])
    byte = lambda i, k: n[i] >> 8 * k & 255
    return dict(version=n[0], size=n[1], create=n[2], board=n[3], lines=n[4:10], kind=byte(10, 0), result=byte(10, 1), mode=byte(10, 2), address=byte(10, 3), variant=byte(11, 0),
                control=byte(11, 1), where=n[11] >> 16, evidence=n[12], failures=n[13], seen=n[14], brightness=byte(15, 0), lit=byte(15, 1), light_control=byte(15, 2), display=byte(15, 3), light_status=n[16], light_failures=n[17],
                submit_status=n[18], submit_failures=n[19], glow_found=found, glow_lit=lit, reports=count[0], lights=count[1], glows=count[2], ticks=count[3], displays=count[4])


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
    yield light + (f"；没换成 {n['light_failures']} 次" + (f"，最后一次: {WHY.get(n['light_status'], '原因不明')}（{n['light_status']:#010x}）" if n['light_status'] else '，后来换成了') if n['light_failures'] else '')
    if n['version'] > 1: yield 'Windows 自己的显示: ' + (f"{word(DISPLAY, n['display'])}，报过 {n['displays']} 次" if n['displays'] else '没有报过')
    if n['glow_found'] and not n['glow_found'][0]: yield '按键灯: 不能用，驱动没拿到寄存器。按键不受影响'
    elif n['glow_found']:
        lit = n['glow_lit']; right = lit[0] == 5 and lit[3] >> 16 == 0x8080 and not lit[6] & 0x13 and not lit[7] & 2
        yield f"按键灯: 亮过 {n['glows']} 次，寄存器{'正确' if right else '不对'}" if lit[0] else '按键灯: 没有亮过'
    yield f"交给 Windows 的按键消息: {n['reports']} 条" + (f"；没收下 {n['submit_failures']} 次，后来重交，最后一次的状态 {n['submit_status']:#010x}" if n['submit_failures'] else '')


def details(n):
    yield '细节: 端口 Q 模式/方向/电平 ' + ' '.join(f'{x:#x}' for x in n['lines'][:3]) + '，引脚设置（电源、音量加、音量减） ' + ' '.join(f'{x:#x}' for x in n['lines'][3:])
    yield f"细节: 按键的位置 {n['where']:#x}，控制字节 {n['control']:#x}，爱特梅尔芯片认到: {names(n['evidence'], EVIDENCE)}"
    if n['light_control']: yield f"细节: 背光芯片的控制字节 {n['light_control']:#x}，" + ('灭屏时连芯片一起关' if n['light_control'] & 0x80 else '芯片关掉会忘记设置，灭屏时只把亮度写成 0')
    if n['glow_found'] and n['glow_found'][0]:
        clock = n['glow_found'][0]
        yield '细节: 按键灯，固件留下的: 时钟' + ('开' if clock & 1 else '关') + ('、在复位' if clock & 2 else '') + ''.join(f'，第 {i} 路在用' for i in range(4) if n['glow_found'][2 + i] >> 31)
        for name, s in (('固件留下', n['glow_found']), ('第一次点亮后', n['glow_lit'])):
            yield f'细节: 按键灯，{name}的寄存器: 时钟 {s[0]}，来源 {s[1]:#x}，四路 ' + ' '.join(f'{x:#x}' for x in s[2:6]) + f'，引脚 {s[6]:#x}，端口 H {s[7]:#x}'


def show(blob):
    n = parse(blob)
    for line in (*tell(n), *details(n)): print(' ', line)


def with_its_log(hive, journals):
    """The hive after the entries of its own log that it does not have yet, and how many those were."""
    hive, entries, done = bytearray(hive), {}, 0
    first, second = struct.unpack_from('<II', hive, 4)
    if first == second: return bytes(hive), 0
    for log in journals:
        at = 512
        while at + 40 <= len(log) and log[at:at + 4] == b'HvLE':
            size, _, number, bins, count = struct.unpack_from('<5I', log, at + 4)
            pages, data = [], at + 40 + 8 * count
            if size < 512 or size % 512 or at + size > len(log) or data > at + size: break
            for i in range(count):
                offset, length = struct.unpack_from('<II', log, at + 40 + 8 * i)
                pages.append((offset, log[data:data + length])); data += length
            if data > at + size or any(offset + len(page) > bins for offset, page in pages): break
            entries[number] = bins, pages; at += size
    while second in entries:
        bins, pages = entries[second]
        hive += bytes(max(0, 4096 + bins - len(hive)))
        for offset, page in pages: hive[4096 + offset:4096 + offset + len(page)] = page
        struct.pack_into('<I', hive, 40, bins); second += 1; done += 1
    struct.pack_into('<II', hive, 4, second, second)
    check = 0
    for word, in struct.iter_unpack('<I', hive[:508]): check ^= word
    struct.pack_into('<I', hive, 508, {0: 1, 0xffffffff: 0xfffffffe}.get(check, check))
    return bytes(hive), done


def journals(folder): return [p.read_bytes() for n in ('SYSTEM.LOG1', 'SYSTEM.LOG2') if (p := folder / n).exists()]


def copy(logs, device):
    """The copy that logs.py makes, and the registry's own log with it."""
    folder = logs.copy(device); desk = logs.desk
    with desk.Mounted(desk.card(device)[2]['path'], readonly=True) as root:
        config = desk.resolve(root, 'Windows', 'System32', 'config')
        for name in ('SYSTEM.LOG1', 'SYSTEM.LOG2'):
            if p := desk.child(config, name): (folder / name).write_bytes(p.read_bytes()); (folder / name).chmod(0o600)
    return folder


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
    folder = a.copy or copy(logs, a.device)
    print('副本:', folder)
    old = (folder / 'SYSTEM').read_bytes(); hive, done = with_its_log(old, journals(folder))
    with tempfile.TemporaryDirectory() as t:
        if struct.unpack_from('<I', old, 4) == struct.unpack_from('<I', old, 8): print('上次 Windows 是正常关机的')
        else: print('上次 Windows 没有正常关机' + (f'：注册表自己的日志里还有 {done} 条，已经补上（只在副本里）' if done else '，注册表自己的日志里也没有更新的内容：下面可能是更早一次运行的'))
        (Path(t) / 'SYSTEM').write_bytes(hive)
        found = [(n, w, bytes(b)) for n, w, b in records(logs, Path(t))]
    if not found: raise SystemExit('卡上还没有按键驱动的记录：带按键的驱动没有运行过')
    for name, when, blob in found:
        print(f'按键驱动的记录（最后写于平板时钟 {when:%Y-%m-%d %H:%M:%S} UTC）:')
        show(blob)


if __name__ == '__main__':
    main()
