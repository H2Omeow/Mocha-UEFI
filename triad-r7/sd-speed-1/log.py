#!/usr/bin/python3 -B
"""What the TF card's driver has written into the System log of Windows: log.py FILE ... (or - for the standard input)

FILE is the log itself (Windows/System32/winevt/Logs/System.evtx, a copy of it, or read from the card with the tablet off), or a
text with the event's binary data, as wevtutil prints it. Every entry starts with the letters MSD1, so no library is needed.
Prints one line for each different entry, in the order in which they are found.
"""
import re
import struct
import sys

FIELDS = ('signature', 'reason', 'speed', 'use', 'card', 'step', 'status', 'interrupts', 'cpu_us', 'dma_us', 'fast_us', 'reads', 'writes', 'checked', 'command', 'argument', 'blocks')
STEPS = {1: '由 CPU 读', 2: '由控制器读（DMA）', 3: '48 MHz 读'}
STATUS = {0: '正常', 0xc00000b5: '超时', 0xc000003f: 'CRC 错', 0xc000003e: '数据不对', 0xc000009c: '数据格式错', 0xc0000186: '协议错', 0xc0000185: '读写错',
          0x80000011: '一直忙', 0xc0000013: '卡不在', 0xc00000a2: '写保护'}


def entries(raw):
    """The driver's reports in the bytes of a file, or in a text with hexadecimal numbers."""
    text = raw.decode('utf-16', 'ignore') if raw[:2] in (b'\xff\xfe', b'\xfe\xff') else raw.decode('latin-1')
    found = [raw[x.start():x.start() + 68] for x in re.finditer(b'MSD1', raw)]
    found += [bytes.fromhex(x.group()) for x in re.finditer('4[Dd]534431[0-9A-Fa-f]{128}', text)]
    for data in found:
        if len(data) == 68:
            x = dict(zip(FIELDS, struct.unpack('<17I', data)))
            if 1 <= x['reason'] <= 3 and 1 <= x['speed'] <= 3 and x['use'] < 8 and x['card'] < 8:
                yield x


def uses(bits):
    return '、'.join(name for bit, name in ((1, 'DMA 读'), (2, 'DMA 写'), (4, '48 MHz')) if bits & bit) or '全部照旧（CPU 搬数据，24 MHz）'


def line(x):
    status = STATUS.get(x['status'], '出错') + f" 0x{x['status']:08x}"
    register = ('控制器状态' if x['status'] == 0x80000011 else '中断状态') + f" 0x{x['interrupts']:08x}"
    if x['reason'] == 1:
        times = '，'.join(f'{name} {262.144 / us * 1000:.1f} MB/s' for name, us in (('CPU', x['cpu_us']), ('DMA', x['dma_us']), ('48 MHz', x['fast_us'])) if us)
        out = f"启动自检：{'通过' if not x['status'] else '停在“' + STEPS.get(x['step'], '?') + '”，' + status + '，' + register}；{times or '没有测到速度'}；现在用：{uses(x['use'])}"
        if not x['status'] and x['interrupts'] & 0x30:
            out += '；控制器用 DMA 时也报“缓冲区就绪”'
    elif x['reason'] == 2:
        out = f"前 {x['checked']} 段 DMA 写入都读回核对过，一致；现在用：{uses(x['use'])}"
    else:
        out = (f"出错后降速：{status}，CMD{x['command']}，扇区 {x['argument']}，还剩 {x['blocks']} 块，{register}；"
               f"此前 DMA 命令读 {x['reads']} 次、写 {x['writes']} 次；现在用：{uses(x['use'])}")
    return f"[Speed={x['speed']}] {out}"


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    seen = []
    for name in sys.argv[1:]:
        for x in entries(sys.stdin.buffer.read() if name == '-' else open(name, 'rb').read()):
            if x not in seen:
                seen.append(x)
                print(line(x))
    if not seen:
        print('没有找到 TF 卡驱动的记录')


if __name__ == '__main__':
    main()
