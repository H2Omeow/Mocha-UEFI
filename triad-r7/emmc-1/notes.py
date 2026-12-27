#!/usr/bin/python3 -B
"""What the eMMC driver wrote down in its last run: how far the start came, what the chip said, where the partition table was. Read-only.

  notes.py --device /dev/sdX    copy registry and logs from the card (../wifi-card-1/logs.py does it, read-only) and tell the notes
  notes.py --copy FOLDER        tell the notes in an earlier copy
  notes.py --record FILE        tell the 1488 bytes as they are in the registry

The driver keeps one record, in the value EmmcNotes of its device (src/emmc.h, EmmcNotes). The newest values may only be in the registry's own log on
the card. As in ../keys-2/notes.py that log is applied to a private copy, nothing is written to the card.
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
NUMBERS = ('version bytes step status ms settings_status settings_error clock_status base_hz chip width max_khz table tap trim capabilities capabilities2 host_version host host2 state clock '
           'tegra_clock tegra_misc sectors revision types boot look look_sector look_status found shown left_out shortened khz chip_width slower commands blocks replaced writes_refused refused '
           'silent errors crc_errors resets line_resets stops repeats sent_again last_error').split()
VERSION, FIRST, LAST, ENTRY = 1, 48, 16, struct.Struct('<BBHIIII')
SIZE = 4 * len(NUMBERS) + (FIRST + LAST) * ENTRY.size
NOT_SET, PENDING = 0xffffffff, 0x103
DEVICE = 'MOCH0004'

STATUS = {0: '成功', PENDING: '还没有结果', 0xc00000a3: '还没准备好', 0xc00000b5: '没有应答（超时）', 0xc000003f: '数据校验出错', 0xc000009c: '数据格式出错', 0xc0000186: '应答对不上', 0xc000009e: '供电出错',
          0xc0000185: '读写出错', 0xc00000a2: '写保护，已拒绝', 0xc00000bb: '不支持，已拒绝', 0xc0000015: '超出芯片的末尾，已拒绝', 0xc0000182: '硬件描述不对', 0xc0000120: '已取消', 0x80000011: '控制器正忙', 0xc000000d: '参数不对',
          0xc0000034: '硬件描述里没有这一项', 0xc000009a: 'Windows 没给资源', 0xc0000001: '没有成功'}
STEPS = ('没有开始', '拿到了寄存器地址', '正在读硬件描述', '正在打开时钟', '第一次读寄存器', '看过了控制器', '控制器可以用')
STEP_READY = 6
SETTINGS = ('没有问题', '内容不完整', '结构不对', '有一个数值不合理', '写的控制器型号不认识')
LOOKS = ('还没有找', '在通常的位置，照原样给 Windows', '不在通常的位置，给 Windows 另做了一张', '没有找到', '读不出来', '找到了，但做不成 Windows 能用的表')
GATES = ('', '只问了卡才懂的问题，没有发', '拒绝', '会改动内容，拒绝', '换成了一次状态询问')
CHIP = {1: '时钟由硬件描述打开', 2: '不用高速位', 4: '有延时设置', 8: '分区表可能在安卓的位置'}
REVISION = {0: '4.0', 1: '4.1', 2: '4.2', 3: '4.3', 5: '4.41', 6: '4.5', 7: '5.0', 8: '5.1'}


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


def parse(blob):
    if len(blob) != SIZE or struct.unpack_from('<II', blob) != (VERSION, SIZE): raise SystemExit(f'不是这个驱动的记录: {len(blob)} 字节')
    n = dict(zip(NUMBERS, struct.unpack_from(f'<{len(NUMBERS)}I', blob))); at = 4 * len(NUMBERS)
    lines = [dict(zip('index gate blocks argument answer status ms'.split(), ENTRY.unpack_from(blob, at + i * ENTRY.size))) for i in range(FIRST + LAST)]
    n['first'], n['lost'], n['last'] = lines[:min(n['commands'], FIRST)], max(n['commands'] - FIRST - LAST, 0), []
    if n['commands'] > FIRST:           # the last ones go round
        ring, count = lines[FIRST:], n['commands'] - FIRST; n['last'] = ring[:count] if count <= LAST else ring[count % LAST:] + ring[:count % LAST]
    return n


def status(v): return f"{STATUS.get(v, '原因不明')}（{v:#010x}）"
def size(sectors): return f'{sectors} 个扇区，{sectors * 512 / 1e9:.1f} GB'


def tell(n):
    """The record in words, one line for each subject."""
    step = STEPS[n['step']] if n['step'] < len(STEPS) else f"编号 {n['step']}"
    if n['step'] != STEP_READY or n['status']:
        yield f"启动没有完成: 停在“{step}”，{status(n['status'])}"
        if n['settings_status'] or n['settings_error']: yield f"硬件描述: {status(n['settings_status'])}" + (f"，{SETTINGS[n['settings_error']]}" if 0 < n['settings_error'] < len(SETTINGS) else '')
        if n['clock_status']: yield '打开时钟: ' + status(n['clock_status'])
        if STEPS[n['step']:n['step'] + 1] == ('第一次读寄存器',): yield '记录到这里为止: 读寄存器时整个系统停住了，时钟很可能没有真的打开'
        return
    yield f"控制器: 可以用，时钟源 {n['base_hz'] / 1e6:g} MHz，{n['width']} 根数据线"
    if not n['sectors']: yield '芯片: 还没有读到它的资料'
    else: yield f"芯片: {size(n['sectors'])}，标准 {REVISION.get(n['revision'], '编号 ' + str(n['revision']))}；现在用 {n['chip_width']} 根数据线，{n['khz'] / 1000:g} MHz" + ('，因为出错已降速' if n['slower'] else '')
    look = LOOKS[n['look']] if n['look'] < len(LOOKS) else f"编号 {n['look']}"
    yield '分区表: ' + look + (f"（原表在扇区 {n['found']}；给了 {n['shown']} 个分区" + (f"，漏掉 {n['left_out']} 个" if n['left_out'] else '') + (f"，截短 {n['shortened']} 个" if n['shortened'] else '') + '）' if n['found'] else '')
    if n['look_status']: yield f"找分区表时扇区 {n['look_sector']} 读不出来: {status(n['look_status'])}"
    yield f"命令 {n['commands']} 条，读了 {n['blocks']} 个扇区，其中 {n['replaced']} 个换成了给 Windows 的分区表"
    yield f"拒绝: {n['writes_refused']} 条写命令，{n['refused']} 条别的命令" + (f"；{n['silent']} 条只适合 SD 卡的问题没有发给芯片" if n['silent'] else '')
    yield '出错: ' + (f"{n['errors']} 次，其中校验 {n['crc_errors']} 次，最后一次 {status(n['last_error'])}" if n['errors'] else '没有') + f"；控制器复位 {n['resets']} 次，出错后清理 {n['line_resets']} 次，叫停 {n['stops']} 次"


def line(c):
    gate, data = c['gate'] & 0x7f, c['gate'] & 0x80; s = c['status']
    what = '成功' if s == 0 else status(s); why = GATES[gate] if gate < len(GATES) else f'编号 {gate}'
    return f"{c['ms'] / 1000:9.3f} 秒 CMD{c['index']:<2} {c['argument']:#010x}" + (f" 数据 {c['blocks']} 块" if data else '') + (f"，应答 {c['answer']:#010x}" if c['answer'] else '') + f": {what}" + (f"（{why}）" if why else '')


def details(n):
    yield f"细节: 控制器 能力 {n['capabilities']:#010x} {n['capabilities2']:#010x}，版本 {n['host_version']:#06x}；接手时: 设置 {n['host']:#010x} {n['host2']:#06x}，状态 {n['state']:#010x}，时钟 {n['clock']:#010x}"
    if n['chip']: yield '细节: ' + '、'.join(t for b, t in CHIP.items() if n['chip'] & b) + f"；接手时延时 {n['tegra_clock']:#010x} {n['tegra_misc']:#010x}"
    given = [f'{name} {n[key]}' for key, name in (('max_khz', '最高 kHz'), ('table', '分区表扇区'), ('tap', 'tap'), ('trim', 'trim')) if n[key] not in (0, NOT_SET)]
    if given: yield '细节: 硬件描述里写了 ' + '，'.join(given)
    if n['sectors']: yield f"细节: 芯片支持的速度 {n['types']:#04x}，启动分区 {n['boot'] * 128} KiB；开机时多问了 {n['repeats']} 次才醒，没答好而重发的命令 {n['sent_again']} 次"
    yield f"细节: 记录写于启动后 {n['ms'] / 1000:.1f} 秒"
    for c in n['first']: yield '    ' + line(c)
    if n['lost']: yield f"    ……中间 {n['lost']} 条没有记"
    for c in n['last']: yield '    ' + line(c)


def show(blob):
    n = parse(blob)
    for text in (*tell(n), *details(n)): print(' ', text)


def records(logs, folder, value='EmmcNotes', device=DEVICE):
    """That value of every device of this driver, and when its key was written."""
    hive, now = logs.registry(folder); top = logs.desk.dm.hive_node(hive, f'ControlSet{now:03}\\Enum\\ACPI\\{device}')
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
    if not found: raise SystemExit('卡上还没有内部存储的记录：这个驱动没有运行过，或者 Windows 没有认出这个设备')
    for name, when, blob in found:
        print(f'内部存储的记录（最后写于平板时钟 {when:%Y-%m-%d %H:%M:%S} UTC）:'); show(blob)


if __name__ == '__main__':
    main()
