#!/usr/bin/env python3
"""Is what ../hw does up to the first copy what ran on the tablet?

The registers' values and their order were run on the board in nine steps; ../../gpu-graphics-firmware/gpu-graphics.c and the
files stock-sequence.json of ../../gpu-fifo-enable and ../../gpu-copy-engine have them in a form that a program can read. Here
../hw runs against the GPU of ../model (host.c, "list"), and every store, the instance block of a channel, the window's page
tables, the fence and the words of a copy are compared with them. Where the driver does something else on purpose, it stands
in OURS or is said at the place. Nothing of this touches a device.
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DRIVER, LAB = HERE.parent, HERE.parents[1]
FILE = LAB.parent / '.deps/gk20a-format-8e2ed51f/stock/NETB_img.bin'
INCLUDES = [DRIVER / 'hw', DRIVER / 'reference', *(LAB / f'gpu-{n}/reference' for n in
            ('first-command', 'fifo-enable', 'memory-path', 'idle-state', 'priv-ring'))]
POKES = LAB / 'gpu-graphics-firmware/gpu-graphics.c'
# mgp_gpu() of ../../gpu-graphics-firmware/observe.h: ring W1 to W4, PLL C1 to C8; 11 and 12 only count the clock
RING_AND_CLOCK = [0, 1, 2, 3, 4, 0, 5, 6, 8, 10, 9, 7, 0]
# what the driver does otherwise: (value on the board, ours, why)
OURS = {
    'F5': ('7fffffff', 'ffffffff', 'the interrupt of a finished job goes to the first line, as in nouveau'),
    'F6': ('80000000', '00000000', 'and no longer to the second'),
}
FOUND = 0x5a5a5a5b            # stands in the registers of which only a part may be changed


def fail(text):
    print('FAIL:', text)
    sys.exit(1)


def pokes():
    table = {}
    for number, address, value in re.findall(r'case (\d+):.*?\n\s*MGP_REG\((0x57[0-9a-f]{6})\) = ([^;]+);', POKES.read_text()):
        if re.fullmatch(r'0x[0-9a-f]+|\d+', value):
            table[int(number)] = (int(address, 16) - 0x57000000, int(value, 0))
    return table


def run(work):
    exe = work / 'host'
    done = subprocess.run(['cc', '-std=gnu11', '-O2', '-Wall', '-Wextra', *(f'-I{i}' for i in INCLUDES), '-o', exe, HERE / 'host.c',
                           DRIVER / 'model/model.c', *sorted((DRIVER / 'hw').glob('*.c'))], capture_output=True, text=True)
    if done.returncode or done.stderr:
        fail(done.stderr[:2000])
    text = subprocess.run([exe, FILE, 'list', f'{FOUND:x}'], capture_output=True, text=True, timeout=60).stdout
    stores, places, words = [], {}, {}
    for line in text.splitlines():
        kind, *rest = line.split()
        if kind == 'W':
            stores.append((int(rest[0], 16), int(rest[1], 16)))
        elif kind == 'A':
            places[rest[0]] = (int(rest[1], 16), int(rest[2], 16))
        elif kind == 'M':
            words.setdefault(rest[0], {})[int(rest[1], 16)] = int(rest[2], 16)
        else:
            fail(line)
    return stores, places, words


def compare(work):
    stores, places, words = run(work)
    fifo = json.loads((LAB / 'gpu-fifo-enable/stock-sequence.json').read_text())
    copy = json.loads((LAB / 'gpu-copy-engine/stock-sequence.json').read_text())
    pieces = {'pd': 'bar1_root', 'inst': 'bar1_instance', 'pt': 'bar1_leaf', 'userd': 'userd', 'channel': 'instance',
              'runlist': 'runlist'}
    channel = places['id'][0]

    def value(a, loaded=0):
        v = loaded & int(a.get('keep', '0'), 16) | int(a.get('set', '0'), 16)
        if 'piece' in a:
            v |= places[pieces[a['piece']]][0] >> a['shift_down'] << a['shift_up']
        return v + int(a.get('add', '0'), 16)

    # ---- the stores
    table = pokes()
    want = [(f'ring and clock {n}', *table[n]) for n in RING_AND_CLOCK]
    partly = {0x04013c, 0x002a04, 0x002a08, 0x800004}
    labels = ['T1', *(f'F{i}' for i in range(1, 17))]
    found = {a['label']: a for a in fifo['accesses'] if a.get('label') in labels and a['kind'] == 'store'}
    rest = [f'M{i}' for i in range(1, 10)] + ['N1', 'P1', 'P2', 'P3', 'C1', 'C2', 'C3', 'R1', 'R2']
    later = {}
    for a in copy['accesses']:
        if a['kind'] == 'store' and a.get('label') in rest:
            later.setdefault(a['label'], a)
    ours = dict(stores)
    for label in labels + rest:
        a = found[label] if label in found else later[label]
        offset = int(a['offset'], 16)
        if offset >= 0x800000:                      # the board had channel 5
            offset += 8 * (channel - 5)
        if label == 'M3':                           # the load that the store is made of
            v = FOUND & 0xfc007fff | 0x00208000
            v &= 0xfffffffe
        elif label == 'C3':
            v = FOUND & 0xf0000 & 0xfff0ffff | 0x400
        else:
            v = value(a, FOUND if offset in partly else 0)
        if label in OURS:
            if v != int(OURS[label][0], 16):
                fail(f'{label} is no longer what OURS says')
            v = int(OURS[label][1], 16)
        want.append((label, offset, v))
    # before them the driver shuts both interrupt lines
    if stores[:2] != [(0x000140, 0), (0x000144, 0)]:
        fail('interrupt lines')
    have = stores[2:2 + len(want)]
    for (label, offset, v), (o, w) in zip(want, have):
        if (offset, v) != (o, w):
            fail(f'{label}: board {offset:06x} {v:08x}, driver {o:06x} {w:08x}')
    if len(have) != len(want):
        fail('too few stores')
    # Then the first job. The board had all pages mapped before M9; the driver's own come later, and stock flushes after each
    # new mapping, with the values of M8 and M9. So does the driver, with its own directory, and the L2 before it as in M7.
    first = stores[2 + len(want):][:3]
    if first != [(0x070004, 1), (0x100cb8, places['root'][0] >> 8), (0x100cbc, 0x80000001)]:
        fail(f'before the first job: {[f"{o:06x} {v:08x}" for o, v in first]}')

    # ---- memory: the window, the instance block
    checked = 0
    limit = (1 << 36) - 1                           # the driver's own; the board's channel had the window's
    special = {0x08: places['userd'][0] + 512 * channel, 0x0c: 0, 0x48: places['ring'][1] & 0xffffffff,
               0x4c: 7 << 16 | places['ring'][1] >> 32, 0xe8: channel, 0x200: places['root'][0] | 4, 0x208: limit & 0xffffffff,
               0x20c: limit >> 32}
    expected = {'instance': dict(special), 'bar1_instance': {}, 'bar1_root': {}, 'bar1_leaf': {}}
    fence = places['fence'][1]
    expected_fence = {}
    line = {}
    for c in copy['contents']:
        at, v = int(c['offset'], 16), None
        if c['table'] == 'channel':
            if at not in special:
                expected['instance'][at] = value(c)
        elif c['table'] in ('inst', 'pd'):
            expected[pieces[c['table']]][at] = value(c)
        elif c['table'] == 'pt' and at < 8 * 9:     # USERD of 64 channels; the board had 128, and more behind them
            expected['bar1_leaf'][at] = value(c)
        elif c['table'] == 'commands':
            expected_fence[at] = value(c)
        elif c['table'] == 'job' and 0x20 <= at <= 0x4c:
            line[at - 0x20] = value(c)
    for name, want_words in expected.items():
        want_words = {k: v for k, v in want_words.items() if v}
        if want_words != words[name]:
            odd = [f'{k:x}: board {want_words.get(k, 0):08x}, driver {words[name].get(k, 0):08x}'
                   for k in sorted(set(want_words) | set(words[name])) if want_words.get(k) != words[name].get(k)]
            fail(f'{name}: {odd}')
        checked += len(want_words)

    # ---- the fence, and one line copied: the class, eight addresses and sizes, the launch word
    expected_fence[0x04] = fence >> 32
    expected_fence[0x0c] = fence & 0xffffffff
    expected_fence[0x14] = places['sequence'][0]
    slot = 64 * (places['sequence'][0] % 64)
    have_fence = {k - slot: v for k, v in words['methods'].items() if slot <= k < slot + 64}
    if {k: v for k, v in expected_fence.items() if v} != have_fence:
        fail(f'fence: {expected_fence} {have_fence}')
    scratch = places['scratch'][1]
    line.update({0x0c: scratch + 0x1000 >> 32, 0x10: scratch + 0x1000 & 0xffffffff, 0x14: scratch + 0x3000 >> 32,
                 0x18: scratch + 0x3000 & 0xffffffff})
    if {k: v for k, v in line.items() if v} != words['job']:
        fail(f'copy: {line} {words["job"]}')
    checked += len(expected_fence) + len(line)

    # ---- the end: what is left undone there, and in this order
    end = [(o, v) for o, v in stores[2 + len(want):] if o not in (0x001100, 0x001140, 0x000644, 0x000640, 0x000144)]
    for wanted in ((0x002254, 0), (0x002140, 0), (0x002528, 0), (0x137100, 0), (0x137000, 0x20000)):
        if wanted not in end:
            fail(f'end: {wanted[0]:06x} is missing')
        end = end[end.index(wanted):]
    return {'stores_in_order': len(want), 'words_of_memory': checked, 'other_on_purpose': {k: v[2] for k, v in OURS.items()}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-gpu-board-') as tmp:
        report = compare(Path(tmp))
    if args.json:
        print(json.dumps(report, sort_keys=True))
    else:
        for k, v in report.items():
            print(f'{k}: {v}')
        print('OK: the same stores in the same order, the same words in memory')


main()
