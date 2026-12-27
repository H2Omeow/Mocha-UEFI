#!/usr/bin/python3 -B
"""Read what mochagpu.sys has written down: HKLM\\SYSTEM\\CurrentControlSet\\Services\\mochagpu\\Record. Reads only.

  record.py FILE...     FILE: the SYSTEM hive of an installed Windows (Windows/System32/config/SYSTEM, a copy of it), or
                        a text with the output of "reg query ...\\Record", or
                        the latch, Windows/System32/drivers/mochagpu.dat (see ../km/record.c)

Numbers and register words only; there is nothing personal in it and nothing of NVIDIA's firmware.
"""
from pathlib import Path
import re
import struct
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FIELDS = '''magic abi bytes engine at error on graphics remap starts stops boot0 enables broken pll_us ready_us start_us
            image_bytes zcull_bytes counter_bytes fbps zculls fault_in fault*8 odd*4 methods_done dumped interrupts last
            dump*64 notes note*384'''.split()


def names(path, prefix, enum=True):
    """The names of an enumeration in one of our own headers, in order."""
    text = re.sub(r'/\*.*?\*/', '', (HERE.parent / path).read_text(), flags=re.S)
    for body in re.findall(r'enum[^{;]*\{([^}]*)\}', text):
        found = [n.split('=')[0].strip() for n in body.split(',') if n.strip()]
        if found and found[0].startswith(prefix):
            return found
    raise SystemExit(f'FAIL: no {prefix} in {path}')


def state(data):
    words = struct.unpack(f'<{len(data) // 4}I', data)
    out, i = {}, 0
    for f in FIELDS:
        name, _, n = f.partition('*')
        out[name] = list(words[i:i + int(n)]) if n else words[i]
        i += int(n or 1)
    if out['magic'] != 0x5347504d or i * 4 != len(data) or out['bytes'] != len(data):
        raise ValueError('not a state of this driver')
    return out


def show_state(name, data):
    s = state(data)
    at, error = names('hw/gk20a.h', 'GK_AT_'), names('hw/gk20a.h', 'GK_OK')
    unit = names('hw/gk20a.h', 'GK_IN_')
    which = lambda table, i: table[i] if i < len(table) else hex(i)
    print(f'{name}: {"on" if s["on"] else "off"}, graphics {"ready" if s["graphics"] else "no"}, last stage '
          f'{which(at, s["at"])}, result {which(error, s["error"])}, {s["starts"]} starts, {s["stops"]} errors at work '
          f'(last {which(error, s["last"])})')
    print(f'  chip {s["boot0"]:08x} enables {s["enables"]:08x} unanswered loads {s["broken"]}; clock locked after '
          f'{s["pll_us"]} us, firmware ready after {s["ready_us"]} us, start took {s["start_us"]} us')
    print(f'  context {s["image_bytes"]} bytes, zcull {s["zcull_bytes"]}, counters {s["counter_bytes"]}; memory partitions '
          f'{s["fbps"]}, zcull banks {s["zculls"]}; fill by the copy engine: {"yes" if s["remap"] else "no"}; interrupts '
          f'{s["interrupts"]}; methods done for the chip {s["methods_done"]}; ring, bus, L2 complaints {s["odd"][:3]}')
    if s['fault_in'] or any(s['fault']):
        print(f'  error reported by {which(unit, s["fault_in"])}:', ' '.join(f'{v:08x}' for v in s['fault']))
    if s['dumped']:
        print('  processors of the graphics unit:', ' '.join(f'{v:08x}' for v in s['dump'][:s['dumped']]))
    count, notes = s['notes'], [s['note'][i:i + 4] for i in range(0, 384, 4)]
    order = range(count) if count <= 96 else range(count - 96, count)
    for i in order:
        what, a, b, us = notes[i % 96]
        text = ''.join(chr(what >> 8 * k & 255) if 32 <= (what >> 8 * k & 255) < 127 else '.' for k in range(4))
        print(f'  {us:10} us  {text}  {a:08x} {b:08x}')


def show_times(data):
    w = struct.unpack(f'<{len(data) // 4}I', data)
    if w[0] != 0x5447504d or w[2] != len(data):
        raise ValueError('not the times of this driver')
    (buffers, quick, buffer_ms, buffer_most, pictures, rectangles, picture_ms, picture_most, width, height, from_format, from_blocks,
     to_format, to_pitch, fine) = w[3:18]
    mean = lambda ms, n: f'{1000 * ms / n:.0f} us on average' if n else 'none'
    print(f'work: {buffers} buffers of programs, {mean(buffer_ms, buffers)}, at most {buffer_most} us, {quick} done before the driver '
          f'had to sleep; system clock made finer {fine} times')
    print(f'  {pictures} pictures copied to windows in {rectangles} parts, {mean(picture_ms, pictures)}, at most {picture_most} us; the '
          f'last one {width}x{height}, from format {from_format:#x} ' + (f'in blocks {from_blocks & 0xfff:#x}' if from_blocks >> 31 else
          'in lines') + f' to format {to_format:#x}, lines of {to_pitch} bytes')


def show_lines(data):
    """Where the interrupt gets lost: the GPU's side, then the interrupt controller's."""
    w = struct.unpack(f'<{len(data) // 4}I', data)
    if w[0] != 0x4e47504d or w[2] != len(data):
        raise ValueError('not the interrupt lines of this driver')
    print(f'interrupts: {w[4]} had arrived; Windows calls the lines {w[5]:#x} and {w[6]:#x}')
    for n in range(min(w[3], 3)):
        pending, let, mask, pending1, let1, mask1, control, kind, group, enabled, waits, active, priority, to, edge = w[7 + 15 * n:22 + 15 * n]
        print(f'  sample {n + 1}: GPU, line 1: pending {pending:08x} let through {let:08x} mask {mask:08x}; line 2: {pending1:08x} '
              f'{let1:08x} {mask1:08x}')
        print(f'    controller {control:x}, {32 * ((kind & 31) + 1)} lines; line 189 / 190: ' + '; '.join(
            f'{what} {v >> 29 & 1} / {v >> 30 & 1}' for what, v in (('group', group), ('enabled', enabled), ('pending', waits),
                                                                     ('active', active))) +
              f'; priority {priority >> 8 & 255:02x} / {priority >> 16 & 255:02x}; processors {to >> 8 & 255:02x} / '
              f'{to >> 16 & 255:02x}; {"edge" if edge >> 27 & 1 else "level"} / {"edge" if edge >> 29 & 1 else "level"}')


def show_latch(data):
    magic, build, unfinished, at, proven, refused = struct.unpack('<6I', data[:24])
    if magic != 0x4b47504d:
        print('latch: ' + ('damaged' if any(data) else 'never used: the driver has not touched the hardware'))
        return
    stages = names('hw/gk20a.h', 'GK_AT_')
    print(f'latch: build {build:08x}, {"has run for half a minute before" if proven else "has never run for half a minute"}, '
          f'{unfinished} starts without an end, the last one came to {stages[at] if at < len(stages) else at}, '
          f'{refused} starts refused')


def from_text(text):
    text = re.sub(r'\r?\n', '\n', text)
    keys = [m.end() for m in re.finditer(r'^HKEY_\S.*\\Record$', text, re.M)]
    text = re.split(r'^HKEY_', text[keys[-1]:], maxsplit=1, flags=re.M)[0] if keys else text
    out = {}
    for name, kind, value in re.findall(r'^\s{2,}(\S(?:.*?\S)?)\s{2,}(REG_\w+)\s{2,}(.*)$', text, re.M):
        if kind == 'REG_BINARY':
            out[name] = bytes.fromhex(value.strip())
        elif kind == 'REG_DWORD':
            out[name] = int(value, 16)
        else:
            out[name] = value.strip()
    return out


def from_hive(path):
    sys.path.insert(0, str(ROOT / 'triad-r7/qemu-halext-timer'))
    import run as lab
    hive = lab.hivex_module().Hivex(str(path))
    now = [hive.value_value(v)[1] for v in hive.node_values(lab.hive_node(hive, 'Select')) if hive.value_key(v) == 'Current']
    node = hive.root()
    for name in ('ControlSet%03d' % int.from_bytes(now[0][:4], 'little'), 'Services', 'mochagpu', 'Record'):
        node = hive.node_get_child(node, name)
        if not node:
            return None
    out = {}
    for v in hive.node_values(node):
        kind, data = hive.value_value(v)
        out[hive.value_key(v)] = int.from_bytes(data, 'little') if kind == 4 else (
            data.decode('utf-16le').rstrip('\0') if kind == 1 else data)
    return out


def show(record):
    if not record:
        print('no record: the driver has not run on this Windows')
        return
    counters = names('km/mgp.h', 'N_QUERY')[:-1]
    print('last stage:', record.get('Stage'))
    for name, value in sorted(record.items()):
        if isinstance(value, int):
            print(f'  {name}: {value:08x}')
        elif name.startswith('TROUBLE'):
            print('  ' + name, ' '.join(f'{v:08x}' for v in struct.unpack('<2I', value)))
    if 'Latch' in record:
        show_latch(record['Latch'])
    if 'Counts' in record:
        counts = struct.unpack(f'<{len(record["Counts"]) // 4}I', record['Counts'])
        print('counters:', ', '.join(f'{n[2:].lower()} {c}' for n, c in zip(counters, counts) if c))
    if 'Times' in record:
        show_times(record['Times'])
    if 'Lines' in record:
        show_lines(record['Lines'])
    for name in ('StateGraphics', 'StateFault', 'State'):
        if name in record:
            show_state(name, record[name])


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    for path in map(Path, sys.argv[1:]):
        head = path.read_bytes()[:4]
        if head == b'MPGK' or path.suffix == '.dat':
            show_latch(path.read_bytes())
        else:
            show(from_hive(path) if head == b'regf' else from_text(path.read_text(errors='replace')))


if __name__ == '__main__':
    main()
