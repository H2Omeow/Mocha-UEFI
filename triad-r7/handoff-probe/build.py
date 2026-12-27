#!/usr/bin/python3 -B
"""Link the desktop firmware of ../cpu-freq-1020-2 plus hprobe.c (what the boot loader hands over), and check it on the host.

hprobe.c is read only. It is reached through three ld --wrap:
  save_boot_params_ret   stores the registers where the real save_boot_params branches back to start.S
  board_early_init_f     looks at what r2 points to, before this function touches the first device
  efi_smbios_register    prints "MHP" lines, holds 40 seconds, then start-up goes on as in the baseline

../cpu-ap-board's check of the entry path wants save_boot_params to branch to save_boot_params_ret. It is not
changed: it gets a view of the code in which our wrapper is taken out, and only after the wrapper has been
compared instruction by instruction (it stores registers and branches to the real function, nothing else).

Checks added here, on the linked image:
  * ../cpu-freq-1020-2's own build and checks run unchanged on this link (its symbol allowance widened by ours)
  * symbols differ from that image only by hprobe.c's; nothing of it is in the run-time image; all its state is
    in .data, because the first two steps run before .bss exists
  * the call sites: board_init_f calls ours after mach_cpu_init; efi_init_obj_list calls the third
  * emulation of the real linked code, starting at the real save_boot_params: every printed line equals an
    independent model, for a device tree, an ATAG list, unusable values of r2, damaged, cut and missing RAM
    disks, and with the GPIO block off; every access before relocation is aligned; nothing is written there
    except hprobe.c's own state and the stack; the device words read are the listed ones; no device is written
  * --decode, which reads the lines typed from a photo, is run on the emulated lines

  build.py               print the receipt
  build.py --write       write receipt.json and the output directory (both must not exist)
  build.py --verify      rebuild and compare with both
  build.py --decode FILE check and explain MHP lines typed from a photo
  build.py --emulate DIR debugging aid: emulate a kept link only; not a receipt (MOCHA_KEEP=DIR keeps one)

MOCHA_TMP names another directory for the temporary build tree (default /var/tmp; it needs several GB).

Host only. No boot image is packed here; nothing runs on a device; no card is read or written.
"""
import argparse, contextlib, hashlib, importlib.util, json, os, re, struct, sys, tempfile
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
FQDIR = TRIAD / 'cpu-freq-1020-2'
OUT = ROOT / 'build/windows-triad-r7/ap-desk4-hprobe-1'
RECEIPT = HERE / 'receipt.json'
PINNED = {
    FQDIR / 'build.py': '912591a99ba95aa46f47ed4292c54856f79a957200f0affcfcc7491dd3125eef',
    FQDIR / 'cpufreq.c': '14331a584c63f884b3a258ee8e20dd5eb530190cd56310ef9f39f3e2a163ac42',
    FQDIR / 'receipt.json': '8a664eea19834428b027955c2141945d1ac100efa0dfd2dd155f28a0bbf05ce3',
}
# The stock recovery image, outside the workspace. Only read. Its last section is the device tree that this
# tablet's boot loader is known to accept.
STOCK = Path.home() / '下载/文件/BootBlobs-STOCK-mocha/recovery.img'
STOCK_SHA = '4e62e221c9ebcc3d1b59e58460ebb8867ed5fd6b138e6eab9330137150d226e6'
STOCK_TREE_SHA = 'dccb4610254966c4ea0e2cb95242a5763b6d6078315fea304478ee930c7aac10'

DATA = {'mocha_handoff_regs', 'mocha_handoff_tree', 'mocha_handoff_head', 'mocha_handoff_rd', 'mocha_handoff_tags',
        'mocha_handoff_ntags', 'mocha_handoff_found', 'mocha_handoff_scanned', 'mocha_handoff_key',
        'mocha_handoff_pmc', 'mocha_handoff_scr', 'mocha_handoff_mode', 'mocha_hprobe_ran'}
WRAPS = ('save_boot_params_ret', 'board_early_init_f', 'efi_smbios_register')
OURS = DATA | {'__wrap_' + w for w in WRAPS} | {'mocha_handoff_look', 'mocha_hprobe'}
# static functions and tables; the compiler may inline some or add a suffix
STATIC = {f'mh_{n}{s}' for n in ('in_ram', 'mode_from', 'last_cell', 'look_at_ramdisk', 'look_at_tree', 'look_at_tags',
                                 'search_ram', 'line', 'key', 'pmc_at', 'scr_at')
          for s in ('', '.0', '.1', '.2', '.3', '.constprop.0', '.isra.0', '.part.0')}
ENTRY = [('ldr', r'(?:ip|r12), \[pc, #\d+\]'), ('str', r'r0, \[(?:ip|r12)\]'), ('str', r'r1, \[(?:ip|r12), #4\]'),
         ('str', r'r2, \[(?:ip|r12), #8\]'), ('mrs', r'r3, (?:CPSR|cpsr)'), ('str', r'r3, \[(?:ip|r12), #12\]'),
         ('str', r'sp, \[(?:ip|r12), #16\]'), ('str', r'lr, \[(?:ip|r12), #20\]'),
         ('b', r'[0-9a-f]+ <save_boot_params_ret>'), ('.word', r'0x[0-9a-f]{8}')]

RAM_LO, RAM_HI = 0x80000000, 0xfd300000
CAR, GPIO_Q, PINMUX, PMC = 0x60006000, 0x6000d400, 0x70003000, 0x7000e400
KEY_WORDS = [CAR + 0x010, CAR + 0x004, PINMUX + 0x2fc, PINMUX + 0x314, PINMUX + 0x318]
GPIO_WORDS = [GPIO_Q, GPIO_Q + 0x10, GPIO_Q + 0x30]
PMC_WORDS = [PMC + x for x in (0x000, 0x050, 0x1b0, 0x1b4)]
SCRATCH_NO = [34, 43, 49, 52, 53, 118, 119, 109, 110, 111, 112, 113, 114, 115]
HOLD, KEY2_AT = 40, 10
RD_MARK, TREE_MARK = b'MOCHA-HANDOFF-RD', b'MOCHA-HANDOFF-DT'
RD_STEP, RD_XOR, M32 = 0x9e3779b1, 0xa5c3f017, 0xffffffff
RD_BYTES = 13 << 20                              # near the size of an Android kernel plus RAM disk
FIRMWARE_AT = 0x80a00000
ANDROID_WINDOW = (0x80008000, 0x82000000)        # where the Android kernel unpacks itself; the end is rounded up
COLUMNS = 96                                     # 1536 pixels, 16x32 font


def scratch_offset(n):
    return 0x50 + 4 * n if n < 24 else 0xfc + 4 * (n - 24) if n < 43 else 0x22c + 4 * (n - 43) if n < 56 \
        else 0x600 + 4 * (n - 56)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def digest(data):
    return hashlib.sha256(data).hexdigest()


for _p, _d in PINNED.items():
    if sha(_p) != _d:
        raise SystemExit(f'FAIL: pinned file changed: {_p}')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---- what goes into the boot image besides the firmware (used by pack.py too) ----

def ramdisk(size):
    """Marker, size, ~size, two zeros; then word i is (i * RD_STEP) ^ RD_XOR."""
    require(size >= 32 and not size & 3, 'RAM disk size')
    body = array('I', ((i * RD_STEP & M32) ^ RD_XOR for i in range(8, size // 4)))
    if sys.byteorder != 'little':
        body.byteswap()
    return RD_MARK + struct.pack('<4I', size, ~size & M32, 0, 0) + body.tobytes()


def stock_tree():
    """The device tree section of the stock recovery image, found through the boot image header."""
    require(STOCK.is_file(), f'missing (only read, never copied): {STOCK}')
    data = STOCK.read_bytes()
    require(digest(data) == STOCK_SHA and data[:8] == b'ANDROID!', 'stock recovery image')
    kernel, _, rd, _, second, _, _, page, size = struct.unpack_from('<9I', data, 8)

    def pages(n):
        return -(-n // page) * page
    at = page + pages(kernel) + pages(rd) + pages(second)
    tree = data[at:at + size]
    require(at + pages(size) == len(data) and digest(tree) == STOCK_TREE_SHA, 'stock device tree section')
    return tree


def walk(tree):
    """(path, name, value offset, value length, token offset) for every property."""
    _, _, st, strings = struct.unpack_from('>4I', tree, 0)
    at, path = st, []
    while True:
        token, = struct.unpack_from('>I', tree, at)
        at += 4
        if token == 1:
            end = tree.index(b'\0', at)
            path.append(tree[at:end].decode())
            at = (end + 4) & ~3
        elif token == 2:
            path.pop()
        elif token == 3:
            size, off = struct.unpack_from('>II', tree, at)
            name = tree[strings + off:tree.index(b'\0', strings + off)].decode()
            yield '/'.join(path) or '/', name, at + 8, size, at - 4
            at = (at + 8 + size + 3) & ~3
        elif token == 9:
            return
        else:
            require(token == 4, f'device tree token {token:#x}')


def set_prop(tree, path, name, value):
    """Replace the value of an existing property, moving what follows it."""
    hit = [x for x in walk(tree) if x[:2] == (path, name)]
    require(len(hit) == 1, f'{path} {name}: {len(hit)} times')
    _, _, at, size, _ = hit[0]
    old, new = (size + 3) & ~3, value + bytes(-len(value) % 4)
    h = list(struct.unpack_from('>10I', tree, 0))
    require(h[3] == h[2] + h[9], 'strings do not follow the structure block')
    grown = len(new) - old
    h[1] += grown
    h[3] += grown
    h[9] += grown
    out = tree[:at - 8] + struct.pack('>I', len(value)) + tree[at - 4:at] + new + tree[at + old:]
    return struct.pack('>10I', *h) + out[40:]


def probe_tree():
    """The stock tree with its build path string replaced, in place, by our marker."""
    tree = stock_tree()
    _, _, at, size, _ = next(x for x in walk(tree) if x[:2] == ('/', 'nvidia,dtsfilename'))
    require(size >= 32, 'nvidia,dtsfilename')
    out = tree[:at] + TREE_MARK.ljust(size, b'\0') + tree[at + size:]
    require(len(out) == len(tree), 'tree size')
    return out


# ---- the lines ----

def check_word(words):
    s = 0x4d4850
    for w in words:
        s = ((s << 5 | s >> 27) + w) & M32
    return (s ^ s >> 16) & 0xffff


def mhp(tag, words):
    text = f'MHP {tag}' + ''.join(' %08x' % w for w in words) + ' /%04x' % check_word(words)
    require(len(text) <= COLUMNS, f'{tag}: {len(text)} columns')
    return text


SHAPE = {'REG': 6, 'CPU': 3, 'TREE': 6, 'HEAD': 8, 'RD': 5, 'KEY': 8, 'PMC': 4, 'SCRA': 7, 'SCRB': 7, 'KEY2': 1}


def decode(text):
    """Check and explain MHP lines. Returns (values, findings); raises on a line that does not check."""
    got, bad = {}, []
    for raw in text.splitlines():
        line = ' '.join(raw.split())
        if not line.startswith('MHP '):
            continue
        if line == 'MHP DONE':
            got['DONE'] = True
            continue
        m = re.fullmatch(r'MHP MODE (\S+)', line)
        if m:
            got['MODE'] = m[1]
            continue
        m = re.fullmatch(r'MHP ([A-Z0-9]+)((?: [0-9a-f]{8})*) /([0-9a-f]{4})', line)
        words = [int(x, 16) for x in m[2].split()] if m else []
        if not m or check_word(words) != int(m[3], 16) or SHAPE.get(m[1], len(words)) != len(words):
            bad.append(line)
        elif m[1] == 'TAGS':
            got.setdefault('TAGS', []).extend(words)
        else:
            require(m[1] not in got, f'two {m[1]} lines')
            got[m[1]] = words
    require(not bad, 'these lines do not check, look at the photo again:\n  ' + '\n  '.join(bad))
    missing = [k for k in (*SHAPE, 'MODE', 'DONE') if k not in got]
    say = []
    if missing:
        say.append('not in the text: ' + ' '.join(missing))
    if 'REG' in got:
        own, r1, r2, cpsr, sp, lr = got['REG']
        say.append(f'handed over: r1 {r1:#x}, r2 {r2:#x}; CPSR {cpsr:#x} (mode {cpsr & 0x1f:#x}, IRQ '
                   f'{"masked" if cpsr & 0x80 else "open"}); r0 was {"not " if own else ""}U-Boot\'s own marker')
    if 'CPU' in got:
        s = got['CPU'][0]
        say.append(f'caches at entry: MMU {"on" if s & 1 else "off"}, data cache {"on" if s & 4 else "off"}, '
                   f'instruction cache {"on" if s & 0x1000 else "off"}')

    def place(what, lo, hi):
        if hi <= lo:
            return
        notes = []
        if lo < ANDROID_WINDOW[1] and hi > ANDROID_WINDOW[0]:
            notes.append('INSIDE the range where the Android kernel unpacks itself: must be moved first')
        if hi > FIRMWARE_AT and lo < FIRMWARE_AT + 0x200000:
            notes.append('OVERLAPS this firmware')
        notes.append('inside the first 128 MiB' if hi <= RAM_LO + (128 << 20) else 'not inside the first 128 MiB')
        say.append(f'{what} {lo:#x}..{hi:#x} ({hi - lo} bytes): ' + '; '.join(notes))
    if 'TREE' in got:
        kind, size, mark, args, rd0, rd1 = got['TREE']
        if kind == 1:
            place('device tree', got['REG'][2] if 'REG' in got else 0, (got['REG'][2] if 'REG' in got else 0) + size)
            say.append('the tree is ' + {1: 'the one in our boot image', 2: 'NOT the one in our boot image',
                                         0: 'of unknown origin (no nvidia,dtsfilename)'}[mark])
        say.append({0: 'r2 is neither a device tree nor an ATAG list', 1: 'r2 is a device tree',
                    2: 'r2 is an ATAG list'}[kind] + f'; command line {args} bytes; androidboot.mode {got.get("MODE", "?")}')
        if (rd0, rd1) == (0x85000000, 0x851bc400):
            say.append('the initrd range is the placeholder of the stock tree: the boot loader did not fill it in')
        place('RAM disk', rd0, rd1)
    if 'RD' in got:
        mark, size, wrong, first, last = got['RD']
        say.append({0: 'no pattern at the initrd address', 2: f'pattern marker found, size {size:#x} not usable',
                    1: f'pattern of {size} bytes found: ' + ('every word is right' if not wrong else
                       f'{wrong} wrong words between offsets {first:#x} and {last:#x}')}[mark])
        if mark == 1 and 'TREE' in got and got['TREE'][5] - got['TREE'][4] != size:
            say.append(f'the boot loader states {got["TREE"][5] - got["TREE"][4]} bytes, the pattern has {size}')
    for w in got.get('FIND', [])[1:]:
        say.append(f'found in RAM: {"device tree" if w & 1 else "pattern"} at {w & ~1:#x}')
    if 'KEY' in got:
        clk, rst, q0, q6, q7, cnf, oe, level = got['KEY']
        late = got.get('KEY2', [None])[0]
        if clk & 0x100 and not rst & 0x100:
            for name, pin, bit in (('power', q0, 0), ('volume up', q6, 6), ('volume down', q7, 7)):
                pull = {0: 'no pull', 1: 'pull-down', 2: 'pull-up', 3: 'pull reserved'}[pin >> 2 & 3]
                say.append(f'{name}: {pull}, input {"on" if pin & 0x20 else "OFF"}, '
                           f'{"GPIO" if cnf >> bit & 1 else "NOT GPIO"}, {"driven" if oe >> bit & 1 else "not driven"}, '
                           f'reads {"released" if level >> bit & 1 else "pressed (or not readable)"} at entry' +
                           (f', {"released" if late >> bit & 1 else "pressed"} later' if late is not None else ''))
        else:
            say.append('the GPIO block is off or in reset at entry')
    if 'PMC' in got:
        cntrl, s0, sensor, rst = got['PMC']
        say.append(f'PMC SCRATCH0 {s0:#x}, RST_STATUS {rst:#x} (cause {rst & 7}), scratch writes '
                   f'{"BLOCKED" if sensor & 4 else "allowed"}')
    if 'SCRA' in got and 'SCRB' in got:
        words = dict(zip(SCRATCH_NO, got['SCRA'] + got['SCRB']))
        say.append('scratch words reading 0: ' + (' '.join(str(n) for n in sorted(words) if not words[n]) or 'none') +
                   '; others: ' + (', '.join(f'{n}={words[n]:#x}' for n in sorted(words) if words[n]) or 'none'))
    return got, say


# ---- emulation ----

def small_tree(bootargs=None, initrd=None, cells=1, name=None, chosen=True):
    """A small flattened device tree, built here and not taken from anywhere."""
    strings, body = bytearray(), bytearray()

    def pad():
        body.extend(bytes(-len(body) % 4))

    def node(label):
        body.extend(struct.pack('>I', 1) + label.encode() + b'\0')
        pad()

    def prop(label, value):
        at = strings.find(label.encode() + b'\0')
        if at < 0:
            at = len(strings)
            strings.extend(label.encode() + b'\0')
        body.extend(struct.pack('>III', 3, len(value), at) + value)
        pad()
    node('')
    prop('model', b'test\0')
    if name is not None:
        prop('nvidia,dtsfilename', name)
    if chosen:
        node('chosen')
        if bootargs is not None:
            prop('bootargs', bootargs)
        for label, value in zip(('linux,initrd-start', 'linux,initrd-end'), initrd or ()):
            prop(label, value if isinstance(value, bytes) else bytes(4 * (cells - 1)) + struct.pack('>I', value))
        body.extend(struct.pack('>I', 2))
    body.extend(struct.pack('>II', 2, 9))
    at = 56
    head = struct.pack('>10I', 0xd00dfeed, at + len(body) + len(strings), at, at + len(body), 40, 17, 16, 0,
                       len(strings), len(body))
    return head + bytes(16) + bytes(body) + bytes(strings)


def tag_list(cmdline, initrd):
    def tag(kind, body=b''):
        body += bytes(-len(body) % 4)
        return struct.pack('<II', 2 + len(body) // 4, kind) + body
    return b''.join((tag(0x54410001, struct.pack('<III', 0, 4096, 0)),
                     tag(0x54410002, struct.pack('<II', 0x7d600000, 0x80000000)),
                     tag(0x54420005, struct.pack('<II', initrd[0], initrd[1] - initrd[0])),
                     tag(0x54410009, cmdline + b'\0'), struct.pack('<II', 0, 0)))


def emulate(work):
    sys.path[:0] = [str(ROOT / 'windows-desktop/touch-board'), str(ROOT / 'windows-desktop')]
    import handoff_check as hc
    from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE, UcError
    from unicorn.arm_const import UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP
    board = hc.board
    symbols = board.syms(work / 'firmware.elf')
    image = (work / 'firmware.bin').read_bytes()
    ARGS = (b'tegraid=40.1.1.0.0 mem=2006M@2048M androidboot.serialno=XXXXXXXX console=none '
            b'androidboot.mode=charger lp0_vec=2896@0xfdfff000')
    R0, R1, R2, SP0, LR0 = 0x11111111, 0x00000c8c, 0x83000000, 0x4000f000, 0x4000abcd
    CPSR = 0x600001d3
    CPSR_SEEN = 0x800001d3                       # save_boot_params subtracts 0x13578642 from r0: negative
    RD, KIB64 = 0x84000000, 0x10000
    IO = {CAR + 0x010: 0x80000130, CAR + 0x004: 0x00000200, PINMUX + 0x2fc: 0x28, PINMUX + 0x314: 0x2a,
          PINMUX + 0x318: 0x29, GPIO_Q: 0xc1, GPIO_Q + 0x10: 0, GPIO_Q + 0x30: 0x81, PMC: 0x400, PMC + 0x050: 0x100,
          PMC + 0x1b0: 0x2, PMC + 0x1b4: 3, **{PMC + scratch_offset(n): (0xa0000000 + n if n % 2 else 0) for n in SCRATCH_NO}}
    EARLY = (0x00c50878, 0x00000000, 0x00060c00)
    LATE_IN = 0xc1
    pattern = ramdisk(KIB64)
    out = {}

    def model(r2, ram, io):
        """The lines, from the inputs alone. ram: {address: bytes}."""
        def read(at, n):
            for base, data in ram.items():
                if base <= at and at + n <= base + len(data):
                    return data[at - base:at - base + n]
            return bytes(n)

        def usable(at, n):
            return not at & 3 and RAM_LO <= at < RAM_HI and n <= RAM_HI - at
        tree, mode, tags = [0] * 6, '-', []
        head = struct.unpack('<8I', read(r2, 32)) if usable(r2, 32) else (0,) * 8
        args = None
        size = struct.unpack('>I', read(r2 + 4, 4))[0] if head[0] == 0xedfe0dd0 else 0
        if 40 <= size <= 0x200000 and usable(r2, size):
            blob = read(r2, size)
            props = {(p, n): blob[a:a + s] for p, n, a, s, _ in walk(blob)}
            name = props.get(('/', 'nvidia,dtsfilename'))
            args = props.get(('/chosen', 'bootargs'))

            def last(prop):
                v = props.get(('/chosen', prop), b'')
                return struct.unpack('>I', v[-4:])[0] if len(v) >= 4 and not len(v) & 3 else 0
            tree = [1, size, 0 if name is None else 1 if name[:16] == TREE_MARK else 2, len(args or b''),
                    last('linux,initrd-start'), last('linux,initrd-end')]
        elif head[1] == 0x54410001:
            at = r2
            while len(tags) < 12:
                words, kind = struct.unpack('<II', read(at, 8))
                if not kind or words < 2:
                    break
                body = read(at + 8, words * 4 - 8)
                tags.append((kind, words))
                if kind == 0x54420005:
                    a, n = struct.unpack('<II', body[:8])
                    tree[4:] = [a, a + n]
                elif kind == 0x54410009:
                    args = body.split(b'\0')[0]
                    tree[3] = len(args)
                at += words * 4
            tree[:2] = [2, len(tags)]
        m = re.search(rb'androidboot\.mode=([!-~]*)', args or b'')
        if m:
            mode = m[1][:23].decode() or '-'
        rd, first = [0] * 5, (0,) * 4
        at = tree[4]
        if usable(at, 32):
            h = read(at, 32)
            first = struct.unpack('<4I', h[:16])
            if h[:16] == RD_MARK:
                size, inverse = struct.unpack('<2I', h[16:24])
                rd = [2, size, 0, 0, 0]
                if inverse == ~size & M32 and not size & 3 and 32 <= size <= 1 << 25 and usable(at, size):
                    have = array('I', read(at, size))
                    wrong = [4 * i for i in range(8, size // 4) if have[i] != (i * RD_STEP & M32) ^ RD_XOR]
                    rd = [1, size, len(wrong), wrong[0] if wrong else 0, wrong[-1] if wrong else 0]
        on = io[KEY_WORDS[0]] & 0x100 and not io[KEY_WORDS[1]] & 0x100
        lines = [mhp('REG', [1, R1, r2, CPSR_SEEN, SP0, LR0]), mhp('CPU', EARLY), mhp('TREE', tree), mhp('HEAD', head),
                 'MHP MODE ' + mode, mhp('RD', rd)]
        if rd[0] != 1:
            lines.append(mhp('RAW', first))
        flat = [x for t in tags for x in t]
        lines += [mhp('TAGS', flat[i:i + 8]) for i in range(0, len(flat), 8)]
        scan = not tree[0] or rd[0] != 1
        if scan:
            hits = sorted(a | (d == b'\xd0\x0d\xfe\xed') for base, data in ram.items()
                          for a in range(-(-base // 0x800) * 0x800, base + len(data), 0x800)
                          for d in [data[a - base:a - base + 4]]
                          if d == b'\xd0\x0d\xfe\xed' or data[a - base:a - base + 16] == RD_MARK)
            lines.append(mhp('FIND', [len(hits), *hits[:7]]))
        lines += [mhp('KEY', [io[a] for a in KEY_WORDS] + [io[a] if on else 0 for a in GPIO_WORDS]),
                  mhp('PMC', [io[a] for a in PMC_WORDS]),
                  mhp('SCRA', [io[PMC + scratch_offset(n)] for n in SCRATCH_NO[:7]]),
                  mhp('SCRB', [io[PMC + scratch_offset(n)] for n in SCRATCH_NO[7:]]),
                  mhp('KEY2', [LATE_IN]), 'MHP DONE']
        return lines, scan, on

    def run(name, r2=R2, ram=None, io=None, expect=(), big=False):
        ram, io = ram or {}, {**IO, **(io or {})}
        want, scan, on = model(r2, ram, io)
        vm = board.Replay(image, symbols)
        s, uc = vm.s, vm.uc
        own = [(s[n], s[n] + symbols[n][2]) for n in DATA]
        image_range = (vm.base, vm.base + vm.image_size)
        stack = (board.SCRATCH, board.SCRATCH + 0x10000)
        for page in sorted({a & ~0xfff for a in io}):
            uc.mem_map(page, 0x1000)
        for a, v in io.items():
            vm.put(a, v)
        # RAM: only what the case puts there, or all of it if the probe is expected to search
        spans = [(RAM_LO, RAM_HI)] if scan else [(a & ~0xfff, (a + len(d) + 0xfff) & ~0xfff) for a, d in ram.items()]
        for lo, hi in spans:
            for a, b in ((lo, min(hi, image_range[0])), (max(lo, image_range[1]), hi)):
                if a < b:
                    uc.mem_map(a, b - a)
        for a, d in ram.items():
            uc.mem_write(a, d)
        uc.mem_write(s['mocha_ap_early'], struct.pack('<3I', *EARLY))
        seen = dict(entry=None, real=[0, 0], lines=[''], delays=0, done_at=None, sync=0, dev_r=[], dev_w=[], stray=[],
                    unaligned=[])

        def access(uc_, op, addr, size, value, _):
            if addr & (min(size, 4) - 1):
                seen['unaligned'].append((hex(addr), size))
            write = op == UC_MEM_WRITE
            if stack[0] <= addr < stack[1]:
                return
            if image_range[0] <= addr < image_range[1]:
                if write and not any(a <= addr and addr + size <= b for a, b in seen['may_write']):
                    seen['stray'].append(hex(addr))
            elif 0x40000000 <= addr < 0x80000000:
                seen['dev_w' if write else 'dev_r'].append(addr)
            elif write:
                seen['stray'].append(hex(addr))
            elif not scan and not any(a <= addr and addr + size <= a + len(d) for a, d in ram.items()):
                seen['stray'].append(hex(addr))

        # 1 from the first instruction of the real save_boot_params to where start.S goes on
        uc.reg_write(UC_ARM_REG_CPSR, CPSR)
        for reg, value in zip(board.REGS, (R0, R1, r2, 0x44444444)):
            uc.reg_write(reg, value)
        uc.reg_write(UC_ARM_REG_SP, SP0)
        uc.reg_write(UC_ARM_REG_LR, LR0)

        def back(a, b, c, _):
            seen['entry'] = (a, b, c, uc.reg_read(UC_ARM_REG_SP), uc.reg_read(UC_ARM_REG_LR))
            uc.reg_write(UC_ARM_REG_LR, board.RETURN)
            return a
        vm.intercept('save_boot_params_ret', back)
        seen['may_write'] = [(s['mocha_handoff_regs'], s['mocha_handoff_regs'] + 24)] + \
            ([(s['from_spl'], s['from_spl'] + 1)] if 'from_spl' in s else [])
        h = uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access)
        uc.emu_start(s['save_boot_params'], board.RETURN, count=64)
        require(seen['entry'] == (1, R1, r2, SP0, LR0) and not seen['stray'] and not seen['unaligned'] and
                not seen['dev_r'] and not seen['dev_w'], f'{name}: entry {seen}')
        uc.hook_del(h)

        # 2 the look, before relocation and with the MMU off
        def early(*_):
            seen['real'][0] += 1
            return 0x5a5a
        vm.intercept('board_early_init_f', early)
        seen['may_write'] = own
        both = UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE
        if scan or big:                          # a callback for each of millions of RAM reads would take minutes
            hooks = [uc.hook_add(both, access, begin=0, end=RAM_LO - 1),
                     uc.hook_add(both, access, begin=image_range[0], end=image_range[1] - 1),
                     uc.hook_add(UC_HOOK_MEM_WRITE, access, begin=image_range[1], end=0xffffffff)]
        else:
            hooks = [uc.hook_add(both, access)]
        try:
            require(vm.run(s['__wrap_board_early_init_f'], count=60_000_000) == 0x5a5a and seen['real'][0] == 1,
                    name + ': look')
        except UcError as e:
            require(False, f'{name}: {e} at {uc.reg_read(UC_ARM_REG_PC):#x}')
        want_dev = [*KEY_WORDS, *(GPIO_WORDS if on else []), *PMC_WORDS, *(PMC + scratch_offset(n) for n in SCRATCH_NO)]
        require(not seen['stray'] and not seen['unaligned'] and not seen['dev_w'] and
                seen['dev_r'] == want_dev,
                f'{name}: look {({k: v[:6] if isinstance(v, list) else v for k, v in seen.items()})}')
        for h in hooks:
            uc.hook_del(h)

        # 3 the lines
        vm.put(GPIO_Q + 0x30, LATE_IN)

        def puts(text, *_):
            parts = bytes(uc.mem_read(text, 160)).split(b'\0')[0].decode().split('\n')
            seen['lines'][-1] += parts[0]
            seen['lines'] += parts[1:]
            return 0

        def delay(us, *_):
            if seen['done_at'] is None and 'MHP DONE' in seen['lines']:
                seen['done_at'] = seen['delays']
            seen['delays'] += us == 1000000
            return 0

        def sync(*_):
            seen['sync'] += 1
            return 0

        def smbios(*_):
            seen['real'][1] += 1
            return 0x77
        for sym, fn in (('puts', puts), ('udelay', delay), ('video_sync_all', sync), ('efi_smbios_register', smbios)):
            vm.intercept(sym, fn)
        seen['dev_r'].clear()
        dev = uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
                          lambda u, op, addr, *_: seen['dev_w' if op == UC_MEM_WRITE else 'dev_r'].append(addr),
                          begin=0x40000000, end=0x7fffffff)
        for turn in (1, 2):                       # a second registration must not show the lines again
            require(vm.run(s['__wrap_efi_smbios_register'], count=3_000_000) == 0x77 and seen['real'][1] == turn,
                    name + ': print')
        uc.hook_del(dev)
        got = seen['lines']
        require(got.pop() == '' and got == want, f'{name}: lines\n' + '\n'.join(got) + '\nwanted\n' + '\n'.join(want))
        require(seen['delays'] == HOLD and seen['done_at'] == KEY2_AT and seen['sync'] == 2 and
                seen['dev_r'] == [GPIO_Q + 0x30] and not seen['dev_w'], f'{name}: {seen}')
        values, findings = decode('\n'.join(got))
        for text in expect:
            require(any(text in f for f in findings), f'{name}: no "{text}" in {findings}')
        require(b'XXXXXXXX' not in '\n'.join(got).encode(), name + ': serial number shown')
        out[name] = dict(lines=got, findings=findings, searched=scan)

    ours = probe_tree()
    loader = set_prop(set_prop(set_prop(ours, '/chosen', 'bootargs', ARGS + b'\0'),
                               '/chosen', 'linux,initrd-start', struct.pack('>I', RD)),
                      '/chosen', 'linux,initrd-end', struct.pack('>I', RD + KIB64))
    run('our tree, filled in by a loader', ram={R2: loader, RD: pattern},
        expect=['r2 is a device tree', 'the one in our boot image', 'every word is right', 'androidboot.mode charger',
                'volume up: pull-up, input on, GPIO, not driven, reads pressed (or not readable) at entry, released later',
                'power: pull-up, input on, GPIO, not driven, reads released at entry', 'scratch writes allowed'])
    run('our tree, not filled in', ram={R2: ours, 0x90000800: pattern},
        expect=['the boot loader did not fill it in', 'no pattern at the initrd address',
                'found in RAM: pattern at 0x90000800', 'found in RAM: device tree at 0x83000000'])
    full = ramdisk(RD_BYTES)
    run('full-size RAM disk', ram={R2: small_tree(ARGS + b'\0', (RD, RD + RD_BYTES), name=TREE_MARK + b'\0'), RD: full},
        expect=[f'pattern of {RD_BYTES} bytes found: every word is right', 'inside the first 128 MiB'], big=True)
    run('another tree, two-cell initrd', r2=0x81800000,
        ram={0x81800000: small_tree(b'a=b\0', (RD, RD + KIB64), cells=2, name=b'/other.dts\0'), RD: pattern},
        expect=['NOT the one in our boot image', 'device tree 0x81800000..', 'must be moved first'])
    hurt = bytearray(pattern)
    hurt[0x20] ^= 1
    hurt[0x8000:0x8010] = bytes(16)
    hurt[-1] ^= 0x80
    run('damaged RAM disk', ram={R2: small_tree(ARGS, (RD, RD + KIB64)), RD: bytes(hurt)},
        expect=['6 wrong words between offsets 0x20 and 0xfffc', 'unknown origin'])
    run('loader states another size', ram={R2: small_tree(ARGS, (RD, RD + KIB64 - 0x800)), RD: pattern},
        expect=['the boot loader states 63488 bytes, the pattern has 65536'])
    cut = bytearray(pattern)
    cut[16:20] = struct.pack('<I', KIB64 + 4)
    run('RAM disk size word wrong', ram={R2: small_tree(ARGS, (RD, RD + KIB64)), RD: bytes(cut)},
        expect=['size 0x10004 not usable', 'found in RAM: pattern at 0x84000000'])
    top = RAM_HI - KIB64
    run('RAM disk at the end of RAM', ram={R2: small_tree(ARGS, (top, RAM_HI)), top: pattern},
        expect=['every word is right', 'not inside the first 128 MiB'])
    beyond = struct.pack('<2I', KIB64, ~KIB64 & M32)
    run('RAM disk reaching past the end of RAM', ram={R2: small_tree(ARGS, (RAM_HI - 0x1000, RAM_HI + 0xf000)),
                                                      RAM_HI - 0x1000: RD_MARK + beyond + bytes(0xfe8)},
        expect=['size 0x10000 not usable'])
    run('initrd address below RAM', ram={R2: small_tree(ARGS, (0x10000000, 0x10100000))},
        expect=['no pattern at the initrd address'])
    run('initrd value of 6 bytes', ram={R2: small_tree(ARGS, (b'\x84\0\0\0\0\0', RD + KIB64)), RD: pattern},
        expect=['no pattern at the initrd address', 'found in RAM: pattern at 0x84000000'])
    run('tree without /chosen', ram={R2: small_tree(chosen=False)}, expect=['command line 0 bytes; androidboot.mode -'])
    run('mode without an end, too long', ram={R2: small_tree(b'androidboot.mode=' + b'x' * 40, (RD, RD + KIB64)), RD: pattern},
        expect=['androidboot.mode ' + 'x' * 23])
    run('mode absent', ram={R2: small_tree(b'androidboot.modem=none androidboot.mode', (RD, RD + KIB64)), RD: pattern},
        expect=['androidboot.mode -'])
    run('mode empty', ram={R2: small_tree(b'androidboot.mode= quiet\0', (RD, RD + KIB64)), RD: pattern},
        expect=['androidboot.mode -'])
    run('ATAG list', ram={R2: tag_list(ARGS, (RD, RD + KIB64)), RD: pattern},
        expect=['r2 is an ATAG list', 'every word is right', 'androidboot.mode charger'])
    broken = bytearray(small_tree(ARGS, (RD, RD + KIB64)))
    broken[4:8] = struct.pack('>I', 0x7fffffff)
    for label, r2, ram in (('r2 zero', 0, {RD: pattern}), ('r2 below RAM', 0x100, {}), ('r2 at the limit', RAM_HI, {}),
                           ('r2 unaligned', R2 + 2, {R2: small_tree(ARGS)}), ('r2 at something else', R2, {R2: bytes(range(1, 65))}),
                           ('r2 at a tree with a bad size', R2, {R2: bytes(broken)})):
        run(label, r2=r2, ram=ram, expect=['r2 is neither a device tree nor an ATAG list'])
    for label, io in (('GPIO clock off', {CAR + 0x010: 0x80000030}), ('GPIO in reset', {CAR + 0x004: 0x300})):
        run(label, ram={R2: loader, RD: pattern}, io=io, expect=['the GPIO block is off or in reset at entry'])
    return out


# ---- the link ----

def entry_view(funcs):
    """funcs with our wrapper taken out of the entry path, once it is known to do nothing but store and go on."""
    wrap = '__wrap_save_boot_params_ret'
    if wrap not in funcs:
        return funcs
    ins = funcs[wrap]
    require(len(ins) == len(ENTRY) and all(i[2] == op and re.fullmatch(args, i[3]) for i, (op, args) in zip(ins, ENTRY)),
            f'entry wrapper: {ins}')
    real = funcs['save_boot_params']
    require([i[2] for i in real[:6]] == ['ldr', 'subs', 'movne', 'ldr', 'strb', 'b'] and
            sum(f'<{wrap}>' in i[3] for i in real) == 1 and f'<{wrap}>' in real[5][3], f'save_boot_params: {real}')
    users = sorted(f for f, body in funcs.items() if any(f'<{wrap}>' in i[3] for i in body))
    require(users == ['save_boot_params'], f'entry wrapper used by {users}')
    return {**funcs, 'save_boot_params': [(*i[:3], i[3].replace(f'<{wrap}>', '<save_boot_params_ret>')) for i in real]}


def build(work):
    fq = load('mocha_freq1020b_build_for_hprobe', FQDIR / 'build.py')
    d4, fw, ab = fq.d4, fq.fw, fq.ab
    obj = work / 'hprobe.o'
    fw.compile_object('common/.main.o.cmd', HERE / 'hprobe.c', obj, ('-Werror',))
    link, entry_path, seen = fw.link, ab.entry_path, {'views': 0}

    def with_probe(w, inputs, name, extra_wrap):
        if name == 'desk4':
            inputs = [*inputs[:-2], str(obj), *inputs[-2:]]
            extra_wrap = (*extra_wrap, *WRAPS)
            seen['inputs'] = list(inputs)
        return link(w, inputs, name, extra_wrap)

    def through(funcs):
        view = entry_view(funcs)
        seen['views'] += view is not funcs
        return entry_path(view)

    fw.link, ab.entry_path, allowed = with_probe, through, fq.LOCAL
    fq.LOCAL = allowed | OURS | STATIC
    try:
        with contextlib.redirect_stdout(sys.stderr):
            base, files = fq.build(work)
    finally:
        fw.link, ab.entry_path, fq.LOCAL = link, entry_path, allowed
    require(seen.get('inputs') and seen['inputs'][-3] == str(obj) and
            sum(x == str(obj) for x in seen['inputs']) == 1 and seen['views'] >= 1, f'link inputs, views {seen["views"]}')
    if os.environ.get('MOCHA_KEEP'):             # debugging aid: keep the link for --emulate
        for n in ('firmware.elf', 'firmware.bin'):
            (Path(os.environ['MOCHA_KEEP']) / n).write_bytes((work / n).read_bytes())
    prev = json.loads((FQDIR / 'receipt.json').read_text())
    base = json.loads(json.dumps(base))
    moved = sorted(k for k in prev if k not in ('link', 'outputs', 'desk4', 'sources', 'cpufreq') and base[k] != prev[k])
    require(not moved and base['cpufreq'] == prev['cpufreq'] and
            base['link']['cpufreq_object_sha256'] == prev['link']['cpufreq_object_sha256'],
            f'../cpu-freq-1020-2 results differ on this link: {moved}')
    raw, nm = files['firmware.bin'], files['firmware.nm'].decode()
    old_nm = (ROOT / 'build/windows-triad-r7/ap-desk4-freq1020-2/firmware.nm').read_text()

    def table(text):
        return {f[2]: (int(f[0], 16), f[1]) for f in (line.split() for line in text.splitlines()) if len(f) == 3}
    a, b = table(old_nm), table(nm)
    gained = set(b) - set(a)
    odd = gained - OURS - STATIC
    require(OURS <= gained and not odd and not set(a) - set(b),
            f'symbols: missing {sorted(OURS - gained)}, unexpected {sorted(odd)}, lost {sorted(set(a) - set(b))}')
    lo, hi = b['__efi_runtime_start'][0], b['__efi_runtime_stop'][0]
    require(not any(lo <= b[k][0] < hi for k in gained), 'hprobe.c reached the run-time image')
    require(all(b[k][1] == 'D' for k in DATA), f'not in .data: {[k for k in DATA if b[k][1] != "D"]}')
    require(all(b['__image_copy_start'][0] <= b[k][0] < b['__image_copy_end'][0] for k in gained), 'not copied on relocation')
    funcs = ab.objdump_functions(work / 'firmware.elf')
    mine = sorted(f for f in gained if f in funcs)
    calls = sorted(set().union(*(set(d4.callees(funcs, f)) for f in mine)) - set(mine))
    permitted = {'save_boot_params_ret', 'board_early_init_f', 'efi_smbios_register', 'fdt_check_header', 'fdt_path_offset',
                 'fdt_getprop', 'memset', 'memcmp', 'strnlen', 'snprintf', 'puts', 'video_sync_all', 'udelay'}
    require(set(calls) <= permitted and {'fdt_getprop', 'fdt_check_header', 'puts', 'udelay'} <= set(calls), f'calls: {calls}')
    callers = {f: ab.callers_of(funcs, f) for f in ('__wrap_save_boot_params_ret', '__wrap_board_early_init_f', 'board_early_init_f',
                                                    '__wrap_efi_smbios_register', 'mocha_hprobe', 'mocha_handoff_look')}
    require(callers == {'__wrap_save_boot_params_ret': ['save_boot_params'], '__wrap_board_early_init_f': ['board_init_f'],
                        'board_early_init_f': ['__wrap_board_early_init_f'], '__wrap_efi_smbios_register': ['efi_init_obj_list'],
                        'mocha_hprobe': ['__wrap_efi_smbios_register'], 'mocha_handoff_look': ['__wrap_board_early_init_f']},
            f'callers: {callers}')
    order = [m[1] for i in funcs['board_init_f'] if i[2] == 'bl' for m in [re.search(r'<([^>+]+)>', i[3])] if m]
    require(order.index('mach_cpu_init') < order.index('__wrap_board_early_init_f'), 'the look comes before mach_cpu_init')
    for f in mine:
        require(not any(re.fullmatch(r'svc|smc|hvc|mcr|mrc|mcrr|mrrc|msr|cps\w*', i[2]) for i in funcs[f]), f'{f}: privileged instruction')
    tree = probe_tree()
    result = dict(
        schema='mocha-ap-desk4-hprobe-link/1',
        status='Host link and emulation only. No boot image was packed by this script; nothing ran on a device; '
               'no card was read or written.',
        sources={str(p.relative_to(ROOT)): sha(p) for p in (HERE / 'build.py', HERE / 'hprobe.c')},
        pinned={str(p.relative_to(ROOT)): sha(p) for p in PINNED},
        read_only_input=dict(what='stock recovery image outside the workspace; read for its device tree section, not copied',
                             sha256=STOCK_SHA, tree_sha256=STOCK_TREE_SHA, tree_bytes=len(tree)),
        baseline=dict(receipt=str((FQDIR / 'receipt.json').relative_to(ROOT)), raw_sha256=prev['link']['raw_sha256'],
                      note='the link inside image e0d66e76..., which ran on the board on 2026-12-22 01:41',
                      freq_results_equal_on_this_link=True,
                      entry_path_checked_with_our_wrapper_taken_out=seen['views']),
        link=dict(added_to_baseline=['hprobe.o'], wrapped=list(WRAPS), probe_object_sha256=sha(obj),
                  raw_sha256=digest(raw), raw_bytes=len(raw), baseline_raw_bytes=prev['link']['raw_bytes'],
                  map_sha256=digest(nm.encode()), symbols_gained=sorted(gained), symbols_lost=[]),
        probe=dict(calls=calls, callers=callers, in_runtime_image=False, read_only=True, hold_seconds=HOLD,
                   entry_wrapper=[f'{i[2]} {i[3]}' for i in funcs['__wrap_save_boot_params_ret'][:9]],
                   device_words_read=dict(keys=[hex(x) for x in KEY_WORDS], gpio_port_q=[hex(x) for x in GPIO_WORDS],
                                          pmc=[hex(x) for x in PMC_WORDS],
                                          pmc_scratch={str(n): hex(PMC + scratch_offset(n)) for n in SCRATCH_NO}),
                   not_shown='the command line (only its length and the value of androidboot.mode)',
                   lost='r0 (only "was not U-Boot\'s marker") and r3: save_boot_params overwrites them first'),
        for_the_boot_image=dict(ramdisk_bytes=RD_BYTES, ramdisk_sha256=digest(ramdisk(RD_BYTES)),
                                tree_bytes=len(tree), tree_sha256=digest(tree),
                                tree='the stock tree with the string nvidia,dtsfilename replaced by a marker'),
        emulation=emulate(work),
        desk4=base['desk4'],
        limits=['The boot loader is a model in emulation: what it really passes is the thing to be found out.',
                'Emulation has RAM without firewalls; on the tablet nothing above 0xfd300000 is read.',
                'If the tree or the pattern is not found, RAM is searched at 2 KiB steps.',
                'Which caches the boot loader leaves on has never been seen on the board (the CPU line will show it). If they '
                'are off, comparing 13 MiB takes an estimated 3 to 8 seconds and the search one or two more; not measured.',
                'A scratch word that reads 0 may still be used or cleared by the boot loader: only a write followed by a '
                'reset can show that it keeps a value, and this probe writes nothing.',
                'This is fastboot boot. What the boot loader passes when it starts the boot partition may differ.',
                *prev['limits']])
    files = dict(files)
    result['outputs'] = {k: digest(v) for k, v in sorted(files.items())}
    return result, files


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--decode', metavar='FILE')
    ap.add_argument('--emulate', metavar='DIR')
    args = ap.parse_args()
    if args.decode:
        values, findings = decode(Path(args.decode).read_text())
        print('\n'.join(findings))
        return
    if args.emulate:
        print(json.dumps(emulate(Path(args.emulate)), indent=1))
        return
    with tempfile.TemporaryDirectory(prefix='mocha-ap-hprobe-', dir=os.environ.get('MOCHA_TMP', '/var/tmp')) as tmp, \
            contextlib.redirect_stdout(sys.stderr):
        result, files = build(Path(tmp))
    text = json.dumps(result, indent=2) + '\n'
    if args.verify:
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        require(OUT.is_dir() and {p.name: p.read_bytes() for p in OUT.iterdir()} == files, 'output directory differs')
        print('OK: freq-1020-2 checks hold on this link; hprobe.o the only addition; %d cases emulated; raw %s' %
              (len(result['emulation']), result['link']['raw_sha256'][:16]))
    elif args.write:
        require(not RECEIPT.exists() and not os.path.lexists(OUT), 'receipt.json or the output directory exists')
        OUT.mkdir()
        for name, data in files.items():
            (OUT / name).open('xb').write(data)
        RECEIPT.open('x').write(text)
        print('wrote', RECEIPT, 'and', OUT)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
