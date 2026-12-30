#!/usr/bin/python3 -B
"""Read what mochagpu.sys has written down: HKLM\\SYSTEM\\CurrentControlSet\\Services\\mochagpu\\Record. Reads only.

  record.py [--all] FILE...
                        FILE: the SYSTEM hive of an installed Windows (Windows/System32/config/SYSTEM, a copy of it), or
                        a text with the output of "reg query ...\\Record", or
                        the latch, Windows/System32/drivers/mochagpu.dat (see ../km/record.c), or
                        mochagpu-history.dat beside it (see ../km/history.c): the last start in it; --all: up to eight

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
    size = (len(w) - 7) // 3                                    # 15 with version 2 of the driver, now 19
    for n in range(min(w[3], 3)):
        (pending, let, mask, pending1, let1, mask1, control, kind, group, enabled, waits, active, priority, to, edge,
         *older) = w[7 + size * n:7 + size * (n + 1)]
        print(f'  sample {n + 1}: GPU, line 1: pending {pending:08x} let through {let:08x} mask {mask:08x}; line 2: {pending1:08x} '
              f'{let1:08x} {mask1:08x}')
        print(f'    controller {control:x}, {32 * ((kind & 31) + 1)} lines; line 189 / 190: ' + '; '.join(
            f'{what} {v >> 29 & 1} / {v >> 30 & 1}' for what, v in (('group', group), ('enabled', enabled), ('pending', waits),
                                                                     ('active', active))) +
              f'; priority {priority >> 8 & 255:02x} / {priority >> 16 & 255:02x}; processors {to >> 8 & 255:02x} / '
              f'{to >> 16 & 255:02x}; {"edge" if edge >> 27 & 1 else "level"} / {"edge" if edge >> 29 & 1 else "level"}')
        if older:
            print('    the older controller; line 189 / 190: ' + '; '.join(
                f'{what} {v >> 29 & 1} / {v >> 30 & 1}' for what, v in zip(('arrived', 'forced', 'let through', 'fast'), older)))


def show_screen(data):
    w = struct.unpack(f'<{len(data) // 4}I', data)
    if w[0] != 0x4347504d or w[2] != len(data):
        raise ValueError('not the screen of this driver')
    (buffers, asked, drawn, redrawn, hidden, lost, status, shown, frames, late, period, copy_ms, copy_most, wait_most, mode, switches,
     failed, mode_status, underflows, width, height, form, layout, plain, by_cpu) = w[3:28]
    turn, turns, turned, placed, whole = (*w[28:33], 0, 0, 0, 0, 0)[:5]                       # the third version did not turn
    print(f'screen: Windows wanted {asked} pictures, {shown} came to the panel; {frames} frames reported, one every {period} us; '
          f'{late} boundaries did not come')
    print(f'  {drawn} copies, ' + (f'{1000 * copy_ms / drawn:.0f} us on average, ' if drawn else '') + f'at most {copy_most} us; {redrawn} of '
          f'them the same picture again, {by_cpu} by the processor; from wish to panel at most {wait_most} us; {buffers} pictures of its own')
    print(f'  not copied: {hidden} because nothing was to be seen, {lost} because of an error (last {status:08x})')
    print(f'  size {mode} of the list, {switches} changes, {failed} failed, last answer {mode_status:08x}; the panel ran dry {underflows} '
          f'times; last picture {width}x{height}, format {form:#x}, ' + (f'in blocks {layout & 0xfff:#x}' if layout else 'in lines') +
          (', the processor may draw into it' if plain else ''))
    if len(w) > 28:
        print(f'  held {turn} quarters to the left, changed {turns} times; copies that the driver had to turn: {turned} told by the place on '
              f'the desktop, {placed} by the place on the panel; {whole} pictures for the whole screen')
    if len(w) > 42:
        composers, composer, first, replugs, plugged, given_up = w[42:48]
        print('  the desktop program ' + (f'has made {composers} devices, the first after {composer / 1000:.1f} s' if composers else 'has made no device') +
              (f'; the first picture for the whole screen after {first / 1000:.1f} s' if first else '; no picture for the whole screen') +
              (f'; the panel was unplugged and plugged in {replugs} times (answer {plugged:08x})' if replugs else '') + ('; THAT DID NOT HELP' if given_up else ''))
    if len(w) > 48:
        first, answer, dropped, rescues, places = w[48:53]
        print(f'  written down as lying sideways when the driver started: {first} places (answer {answer:08x}); the desktop program dropped its picture unseen {dropped} times, '
              f'{rescues} times the desktop was made upright for that ({places} places)')
    if len(w) > 33:
        flips, bare, refused, flags, answer, size, nameless, age, vsync = w[33:42]
        print(f'  programs handed over {flips} pictures for the whole screen, {bare} of them without a buffer, {nameless} wishes did not say which; {refused} calls of Present got no' +
              (f': the last one had flags {flags:#x} and a buffer of {size} bytes, answer {answer:08x}' if refused else '') +
              f'; written {age / 1000:.1f} s after the start of the screen; Windows {"wants" if vsync else "does not want"} to hear of every frame')


HISTORY = r'\SystemRoot\System32\drivers\mochagpu-history.dat'
PART = 64 << 10
MODES = '1536x2048 1200x1600 1080x1440 960x1280 768x1024 600x800 none'.split()


def history(data):
    """The starts that the file has, the oldest first."""
    kinds, parts = names('km/mgp.h', 'H_NONE'), []
    for at in range(0, len(data), PART):
        part = data[at:at + PART].ljust(PART, b'\0')
        magic, build, start, count, lost, ms, time = struct.unpack_from('<6IQ', part)
        if magic != 0x4847504d or count > PART // 32:
            continue
        lines = []
        for i in range(1, count):
            when, kind, number, program, a, b, name = struct.unpack_from('<IHHIII12s', part, 32 * i)
            lines.append(dict(ms=when, kind=kinds[kind][2:] if kind < len(kinds) else str(kind), number=number, id=program, a=a, b=b,
                              program=name.split(b'\0')[0].decode('ascii', 'replace')))
        parts.append(dict(start=start, build=build, lost=lost, ms=ms, time=time, lines=lines))
    return sorted(parts, key=lambda p: p['start'])


def said(l):
    """One line of the history in words."""
    a, b = l['a'], l['b']
    answer = '' if not b else f', answer {b:08x}'
    mode = lambda m: MODES[m] if m < len(MODES) else 'the path is switched off'
    return {
        'BEGIN': 'the screen is ours', 'PROCESS': f'a program comes to the graphics kernel, flags {a:#x}', 'PROCESS_END': 'it goes',
        'ASKED': 'its Direct3D half asks about the adapter', 'DEVICE': f'device {b:08x}, flags {a:#x}', 'DEVICE_END': f'device {b:08x} goes',
        'CONTEXT': f'context of device {b:08x}, flags {a:#x}', 'CONTEXT_END': f'context of device {b:08x} goes',
        'PICTURE': f'a picture for the screen, {a >> 16}x{a & 0xffff}, {b & ~3:08x}' + (', the processor may draw into it' if b & 1 else ''),
        'CLOSE': f'picture {b:08x} goes', 'CHILD': 'is the panel there? ' + ('yes' if b else 'no'), 'EDID': f'the description of the panel, from {a}, {b} bytes',
        'MONITOR_MODES': f'the modes of the monitor, answer {a:08x}', 'SUPPORTED': f'is this network possible? {"yes" if a & 1 else "no"}, {a >> 8} paths{answer}',
        'ENUM': f'what goes together, {a} is pinned{answer}', 'COMMIT': f'NETWORK: {mode(a & 0xff)}, {a >> 8 & 3} quarters, flags {a >> 16:#x}{answer}',
        'PATH': f'the path has changed: {a} quarters{answer}', 'VISIBLE': 'VISIBLE' if a else 'NOT VISIBLE', 'FLIP': f'hands over picture {b:08x}, flags {a:#x}',
        'REFUSED': f'a picture is refused, flags {a:#x}{answer}', 'WISH': f'Windows wants the picture at page {a:#x}, {b} contexts',
        'VSYNC': f'wants to hear of every frame: {"yes" if a else "no"}', 'POWER': f'power of {a >> 16:#x}: state {a & 0xffff}, action {b}',
        'SHUTDOWN': 'Windows goes on after all' if a else 'WINDOWS ENDS', 'RESET': f'RESET OF THE GPU, result {a:08x}',
        'PLUG': f'WE SAY: the panel is {"plugged in" if a else "unplugged"}{answer}', 'GIVEN_UP': f'WE GIVE UP after {a} times',
        'UPRIGHT': f'WE MAKE THE DESKTOP UPRIGHT: {a} places said that it lay sideways{answer}',
        'DROPPED': f'THE DESKTOP PROGRAM HAS DROPPED ITS PICTURE UNSEEN, helped {a} times before',
        'CLOCK': f'THE SPEED: up to {a} MHz; what holds it down: {held(b & 0xffff)}' + (f'; {b >> 16} degrees' if b >> 16 else ''),
        'SUMS': f'so far: {a >> 16} pictures handed over, {a & 0xffff} wanted, {b >> 16} not visible, {b & 0xffff} drawn',
    }.get(l['kind'], f'{l["kind"]} {a:#x} {b:#x}')


def show_history(data, everything=False):
    parts = history(data)
    if not parts:
        print('history: nothing in it yet')
    for p in parts if everything else parts[-1:]:
        clock = (p['time'] // 10000 - p['ms']) // 1000 % 86400          # of the start of Windows, universal time
        print(f'history of start {p["start"]}, build {p["build"]:08x}; Windows began at {clock // 3600:02}:{clock // 60 % 60:02}:{clock % 60:02} '
              f'(universal time); {len(p["lines"])} lines' + (f', {p["lost"]} lost' if p['lost'] else ''))
        for l in p['lines']:
            print(f'  {l["ms"] / 1000:8.3f} s  {l["program"][:12]:12} {l["id"]:5}  {said(l)}' + (f'  ({l["number"]}.)' if l['number'] > 1 else ''))


HELD = {1: 'more would need more voltage', 2: 'the setting', 4: 'this session has to stay slow', 8: 'errors at a high speed', 16: 'NOBODY MEASURES THE TEMPERATURE', 32: 'the heat'}


def held(why): return ' + '.join(v for k, v in HELD.items() if why & k) or 'nothing'


def show_clock(data):
    w = struct.unpack(f'<{len(data) // 4}I', data)
    if w[0] != 0x5047504d or w[2] != len(data):
        raise ValueError('not the clock of this driver')
    wish, mhz, most, chip, why, sku, speedo, leakage, known, heat, hottest, load, changes, longest, errors, set_most, set_least = w[3:20]
    print(f'clock: {mhz} MHz, up to {most} allowed, held down by: {held(why)}; the chip may have {chip} (SKU {sku:#x}, speedo {speedo}, leakage {leakage})')
    print('  ' + (f'{heat / 1000:.1f} degrees' if known else 'no temperature') + (f', {hottest / 1000:.1f} at most' if hottest else '') +
          f'; load {load / 10:.0f} %; {changes} changes, the longest {longest} us; {errors} errors at a raised speed' +
          (f'; settings: at most {set_most}, at least {set_least} MHz' if set_most or set_least else ''))
    levels = [w[i:i + 4] for i in range(20, len(w), 4)]
    print('  ' + '; '.join(f'{m} MHz ({mv} mV): {ms / 1000:.1f} s' + (f', counted {khz / 1000:.1f}' if khz else '') for m, mv, khz, ms in levels if ms or khz))


def show_latch(data):
    magic, build, unfinished, at, proven, refused, opened, shown, denied, fast, swift, slowed = struct.unpack('<12I', data[:48].ljust(48, b'\0'))
    if magic != 0x4b47504d:
        print('latch: ' + ('damaged' if any(data) else 'never used: the driver has not touched the hardware'))
        return
    stages = names('hw/gk20a.h', 'GK_AT_')
    print(f'latch: build {build:08x}, {"has run for half a minute before" if proven else "has never run for half a minute"}, '
          f'{unfinished} starts without an end, the last one came to {stages[at] if at < len(stages) else at}, '
          f'{refused} starts refused')
    print(f'  the desktop: {"has been seen and ended well before" if shown else "has not been seen to its good end yet"}, ' +
          ('the driver itself says that it failed' if opened & 0x100 else f'{opened} sessions without a good end in a row') +
          f', {denied} starts without the screen because of that')
    if fast or swift or slowed:
        print(f'  the clock: {"has been fast and ended well before" if swift else "has not been fast to a good end yet"}, {fast} sessions without a good end in a row, '
              f'{slowed} slow ones because of that')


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
    # the registry keeps the spelling of whoever wrote a value first: version 4 had a stage "screen" besides the value "Screen"
    record = {next((k for k in ('Latch', 'Counts', 'Times', 'Lines', 'Screen', 'History', 'Clock') if k.upper() == n.upper() and isinstance(v, bytes)), n): v
              for n, v in record.items()}
    counters = names('km/mgp.h', 'N_QUERY')[:-1]
    print('last stage:', record.get('Stage'))
    for name, value in sorted(record.items()):
        if isinstance(value, int):
            print(f'  {name}: {value:08x}')
        elif name.startswith('TROUBLE'):
            print('  ' + name, ' '.join(f'{v:08x}' for v in struct.unpack('<2I', value)))
    history = record.get('History', 0)                          # how opening its file ended
    if history if isinstance(history, int) else any(history):
        print('the history could not be written:', f'{history:08x}' if isinstance(history, int) else history[::-1].hex())
    if 'Latch' in record:
        show_latch(record['Latch'])
    if 'Counts' in record:
        counts = struct.unpack(f'<{len(record["Counts"]) // 4}I', record['Counts'])
        print('counters:', ', '.join(f'{n[2:].lower()} {c}' for n, c in zip(counters, counts) if c))
    if 'Times' in record:
        show_times(record['Times'])
    if 'Lines' in record:
        show_lines(record['Lines'])
    if 'Screen' in record:
        show_screen(record['Screen'])
    if 'Clock' in record:
        show_clock(record['Clock'])
    for name in ('StateGraphics', 'StateFault', 'State'):
        if name in record:
            show_state(name, record[name])


def main():
    files = [a for a in sys.argv[1:] if a != '--all']
    if not files:
        raise SystemExit(__doc__)
    for path in map(Path, files):
        head = path.read_bytes()[:4]
        if head == b'MPGH' or 'history' in path.name:
            show_history(path.read_bytes(), '--all' in sys.argv)
        elif head == b'MPGK' or path.suffix == '.dat':
            show_latch(path.read_bytes())
        else:
            show(from_hive(path) if head == b'regf' else from_text(path.read_text(errors='replace')))


if __name__ == '__main__':
    main()
