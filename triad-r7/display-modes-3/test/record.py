#!/usr/bin/python3 -B
"""Read what mochadisp.sys has written down: HKLM\\SYSTEM\\CurrentControlSet\\Services\\mochadisp\\Record. Reads only.

  record.py FILE...     FILE: the SYSTEM hive of an installed Windows (a copy of Windows/System32/config/SYSTEM), or
                        the latch, Windows/System32/drivers/mochadisp.dat (see ../km/watch.c)

Numbers and register words only; there is nothing personal in it.
"""
from pathlib import Path
import re
import struct
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
AT = ['nowhere', 'the checks were passed', 'dxgkrnl has the driver', 'the device was started', 'pictures were shown']
TURN = {1: '', 2: ', turned by 90', 3: ', turned by 180', 4: ', turned by 270'}
STATUS = {0: 'OK', 0x103: 'not reached in the last start', 0xc000025e: 'Windows brought no device', 0xc000035f: 'left to Microsoft\'s driver by the latch', 0xc0000059: 'another build of Windows',
          0xc0000033: 'another driver name', 0xc000000e: 'no device ROOT\\BasicDisplay', 0xc00000bb: 'not supported here',
          0xc00002d3: 'no clock or no power', 0xc01e0002: 'not the picture or the window that belongs to this tablet',
          0xc000009a: 'no resources', 0xc0000184: 'not at this time', 0xc00000b5: 'the controller did not take the new size',
          0xc01e0347: 'a direction or scaling that is not offered', 0xc01e0310: 'a size that is not offered'}


def sizes():
    text = (HERE.parent / 'km/panel.c').read_text()
    body = re.search(r'MdmModes\[MODES\] = \{(.*?)\n\};', text, re.S)[1].replace('PANEL_W', '1536').replace('PANEL_H', '2048')
    return [f'{w}x{h}' for w, h in re.findall(r'\{ (\d+), (\d+),', body)]


def counters():
    body = re.search(r'enum \{ (N_PRESENTS.*?), COUNTS \}', (HERE.parent / 'km/mdm.h').read_text(), re.S)[1]
    return [n.strip()[2:].lower().replace('_', ' ') for n in body.split(',')] + ['last picture, us', 'longest picture, us']


def words(data, form='I'):
    return struct.unpack(f'<{len(data) // 4}{form}', data)


def said(status):
    return f'{STATUS.get(status, "error")} ({status:08x})'


def of(bits):
    return ', '.join(s for i, s in enumerate(sizes()) if bits >> i & 1) or 'none'


def show_latch(data):
    magic, build, opened, at, proven, mode, good, blocked, refused, before = words(data[:40])
    if magic != 0x504d444d:
        print('latch: ' + ('damaged' if any(data) else 'never used: the driver has not come so far'))
        return
    print(f'latch: build {build:08x}, {"has worked for a minute before" if proven else "has never worked for a whole minute"}; '
          f'{opened} sessions in a row without an orderly end; the last start came so far: {AT[at] if at < len(AT) else at}')
    print(f'  size in use {sizes()[mode]}; good: {of(good)}; not offered any more: {of(blocked)}; starts left to Microsoft\'s '
          f'driver: {refused}')


def show(name, data):
    if name == 'Latch':
        show_latch(data)
    elif name in ('DriverEntry', 'PanelFind', 'Register', 'Later', 'AddDevice', 'StartDevice', 'Unload', 'Take'):
        print(f'{name}: {said(words(data)[0])}')
    elif name == 'BootPicture':
        base, w, h, line, flags, form, turn = struct.unpack('<Q6I', data)
        print(f'first picture, from the kernel: {w}x{h}, {line} pixels a line, at {base:#x}, flags {flags:#x} format {form} rotation {turn}')
    elif name in ('Look', 'Picture'):
        w, h, pitch, form, base, target, acpi = struct.unpack('<4IQ2I', data)
        print(f'first picture, from dxgkrnl ({name}): {w}x{h}, {pitch} bytes a line, format {form}, at {base:#x}, target {target:08x}')
    elif name == 'Panel':
        base, told, *rest = struct.unpack('<Q13I', data[:60])
        names = 'clock reset power header options depth position size prescaled dda stride start'.split()
        print(f'panel: {base:#x}, {"known to Windows" if told else "read from the controller"}; ' +
              ' '.join(f'{n} {v:x}' for n, v in zip(names, rest)))
    elif name == 'Counts':
        print('counters: ' + ', '.join(f'{n} {v}' for n, v in zip(counters(), words(data, 'i'))))
    elif name == 'Modes':
        for i in range(0, len(data), 20):
            second, mode, turn, status, us = words(data[i:i + 20])
            if second:
                size = sizes()[mode] if mode < len(sizes()) else 'no picture'
                print(f'  {second:7} s after the start: {size}{TURN.get(turn, "")}: {said(status)}, {us} us')
    else:
        print(name, data[:64].hex())


def record(path):
    sys.path.insert(0, str(ROOT / 'triad-r7/qemu-halext-timer'))
    import run as lab
    hive = lab.hivex_module().Hivex(str(path))
    found = False
    for top in hive.node_children(hive.root()):
        node = top
        for name in ('Services', 'mochadisp', 'Record') if hive.node_name(top).startswith('ControlSet') else ():
            node = node and hive.node_get_child(node, name)
        if node and node != top:
            found = True
            values = {hive.value_key(v): hive.value_value(v)[1] for v in hive.node_values(node)}
            order = 'Latch BootPicture Panel PanelFind Register DriverEntry Later AddDevice Look StartDevice Picture Take Unload Counts Modes'.split()
            print(hive.node_name(top))
            for name in sorted(values, key=lambda n: order.index(n) if n in order else 99):
                show(name, values[name])
    if not found:
        print('no record: the driver has never been started, or it is not installed')


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    for f in map(Path, sys.argv[1:]):
        data = f.read_bytes()
        print(f'== {f.name}')
        if data[:4] == b'regf':
            record(f)
        else:
            show_latch(data)


if __name__ == '__main__':
    main()
