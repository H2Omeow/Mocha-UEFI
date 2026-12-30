"""Checks for build.py: the simulated chips (test_touch.c) and the linked firmware in a processor emulator."""
import functools, hashlib, json, re, subprocess
from concurrent.futures import ThreadPoolExecutor
from unicorn import arm_const as arm


class Failure(Exception):
    pass


def need(cond, message):
    if not cond:
        raise Failure(message)


# ---- the simulated chips, with the compiler of this computer ----

CC = ['cc', '-std=gnu11', '-O1', '-g', '-Wall', '-Wextra', '-Wno-unused-function', '-U_FORTIFY_SOURCE', '-D_FORTIFY_SOURCE=0',
      '-fsanitize=undefined,address', '-fno-sanitize-recover=undefined', '-DMOCHA_TOUCH_HOST']
KINDS = ('s7040-f12', 'synaptics-f11', '1664t', '1066t', '1664t-hid', 't9', 'asleep', 'gesture')


def run(*args):
    return subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=120)


def compiled(*args):
    out = run(*args)
    need(out.returncode == 0, 'compiler: ' + out.stderr[:1500])


def chips(work, here, root, wrong):
    work.mkdir()
    include = ['-I' + str(root / p) for p in ('touch/tests', 'touch/tests/include', 'touch-platform')]
    screen = ['-Dprintf=screen_printf', '-Dputs=screen_puts']
    test, chain = here / 'test_touch.c', ['-DMOCHA_TOUCH_HOST_TEST', '-DMOCHA_TOUCH_INTEGRATION']

    def made(name, decoder, whole=False):
        obj, exe = work / (name + '.o'), work / name
        compiled(*CC, *screen, *include, '-c', decoder, '-o', obj)
        if whole:
            compiled(*CC, *chain, *include, test, root / 'touch/tests/test_packet_io.c', here / 'mocha_touch_packet.c', obj, '-o', exe)
        else:
            compiled(*CC, fixture, obj, '-o', exe)
        return exe

    def one(item):
        name, (a, b) = item
        source = work / (hashlib.sha256(name.encode()).hexdigest()[:8] + '.c')
        text = (here / 'mocha_touch_decoder.c').read_text()
        need(text.count(a) == 1, f'{text.count(a)} times {a!r}')
        source.write_text(text.replace(a, b))
        out = run(made(source.stem, source))
        if not out.returncode:
            return name, None
        said = re.search(r"(\w+): Assertion `(.*?)' failed", out.stderr)
        return name, f'{said[1]}: {said[2]}'[:110] if said else 'stopped by the sanitizer'
    fixture = work / 'fixture.o'
    compiled(*CC, *include, '-c', test, '-o', fixture)
    alone, whole = made('alone', here / 'mocha_touch_decoder.c'), made('whole', here / 'mocha_touch_decoder.c', True)
    before = made('before', root / 'touch/mocha_touch_decoder.c')
    for exe in (alone, whole):
        out = run(exe)
        need(out.returncode == 0 and out.stdout.endswith('all right\n'), exe.name + ': ' + out.stderr[-600:])
    bus = work / 'bus'
    compiled('cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-DMOCHA_TOUCH_HOST_TEST', '-I' + str(root / 'touch-platform/tests'),
             '-I' + str(root / 'touch-platform'), here / 'mocha_touch_packet.c', root / 'touch-platform/tests/test_packet.c', '-o', bus)
    out = run(bus)
    need(out.returncode == 0 and out.stdout.startswith('PASS packet model'), 'the test of the packet engine')
    traffic = {}
    for kind in KINDS:
        a, b = (run(exe, 'traffic', kind).stdout.splitlines() for exe in (before, alone))
        extra = [x for x in b if x not in a]
        need(len(a) > 5 and [x for x in b if x in a][:1] == a[:1], kind)
        if 'synaptics' in kind or 's7040' in kind:
            need(len(b) == len(a) + 2 and extra == ['20 w 9b r 10' if 's7040' in kind else '20 w 1b r 10'], f'{kind}: more than the name is asked for: {extra}')
        else:
            need(a == b, f'{kind}: other transfers than before')
        traffic[kind] = dict(before=len(a), now=len(b))
    with ThreadPoolExecutor(4) as pool:
        noticed = dict(pool.map(one, wrong.items()))
    need(all(noticed.values()), f'not noticed: {[n for n, x in noticed.items() if not x]}')
    return dict(decoder_alone='all right', decoder_on_the_packet_engine='all right', test_of_the_packet_engine_from_before='passed',
                transfers_of_a_start=traffic, screen_when_nobody_answers=run(alone, 'screen', 'none').stdout.strip().splitlines(),
                made_wrong_on_purpose=noticed)


# ---- the linked firmware ----

class Linked:
    def __init__(self, place, kept, d4):
        ab = d4.ab
        self.place, self.kept, self.ab, self.R = place, kept, ab, ab.replay
        self.session = d4.w4.qr.iram_session(ab.replay)
        self.checks, self.one = ab.linked_checks(place, kept['img'], kept['tree'] / 'control.elf')
        nm = ab.run([ab.pfx + 'nm', '-n', '--defined-only', place / 'firmware.elf'])
        end = next(x.split()[0] for x in nm.splitlines() if x.endswith(' _end'))
        # the replay wants a hole for a RAM disk: an empty one at the end, as in ../cpu-ap-desk4
        self.nm = nm + ''.join(f'{end} D {n}\n' for n in ('diagnostic_media', 'diagnostic_media_end'))

    def linked(self, tree=None):
        dt = self.kept['dt']
        if tree is not None:
            dt = self.place / f'tree-{hashlib.sha256(tree).hexdigest()[:12]}.dtb'
            dt.write_bytes(tree)
        return self.ab.replay_linked(self.place, self.nm, dt, self.kept['img'], self.one)

    def install(self, touch, tree=None, fixture=None):
        """One start of the publisher. touch: (stage, address, offline). Returns the status, the processors and the page."""
        session = self.session(self.linked(tree), fixture or {})
        session.vm.put(session.s['boot'], touch[0])
        session.m.mem_write(session.s['mocha_touch_hw'] + 20, bytes(touch[1:]))
        session.early()
        got = session.install()
        need(not session.errors, f'{session.errors[:2]}')
        page = bytes(session.m.mem_read(session.table, 4096)) if session.table else None
        return got['status'], got['cpus'], page, got['log']


READY = {'Atmel at 4a': (17, 0x4a, 0), 'Synaptics at 20': (17, 0x20, 0)}
MISSING = {'no chip recognised (stage 14)': (14, 0, 1), 'fault of the bus (stage 15)': (15, 0, 1), 'no power (stage 7)': (7, 0, 1),
           'power controller not found (stage 5)': (5, 0, 1), 'touch part not run (stage 0)': (0, 0, 0)}
UNSUPPORTED = '0x80000003'


def other_boards(tree):
    model = b'Xiaomi Mi Pad A0101\0'
    need(tree.count(model) == 1 and tree.count(b'xiaomi,mocha\0') >= 1, 'the board tree')
    return {'another model': tree.replace(model, b'Xiaomi Mi Pad A0102\0'), 'not a mocha': tree.replace(b'xiaomi,mocha\0', b'xiaomi,mocho\0')}


def without_touch(image):
    out, pages = {}, set()
    for name, touch in {**READY, **MISSING}.items():
        status, cpus, page, _ = image.install(touch)
        need(status == '0x0' and cpus == [0, 1, 2, 3], f'{name}: status {status}, processors {cpus}')
        pages.add(hashlib.sha256(page).hexdigest())
        out[name] = 'tables, four processors'
    need(len(pages) == 1, 'the tables depend on the touch chip')
    tree = image.kept['dt'].read_bytes()
    wrong = {n: dict(tree=t) for n, t in other_boards(tree).items()}
    wrong['another processor (Tegra 3)'] = dict(fixture=dict(hidrev=0x00013017))
    for name, other in wrong.items():
        for touch in (READY['Atmel at 4a'], MISSING['no chip recognised (stage 14)']):
            status, cpus, page, log = image.install(touch, **other)
            need(status == UNSUPPORTED and page is None and any('unsupported' in x for x in log), f'{name}: not refused')
        out[name] = 'refused'
    return out


def refused_before(image):
    """The firmware before: without touch no tables, with it the same page."""
    for name, touch in MISSING.items():
        status, _, page, log = image.install(touch)
        need(status == UNSUPPORTED and page is None and 'WINPROBE unsupported GICv2 or architected timers in FDT' in log, name)
    return image.install(READY['Atmel at 4a'])[0] == '0x0'


def scenarios(before, now, wd):
    """All scenarios of ../cpu-ap-psci03g on both links: the same results and the same tables."""
    w4 = wd.d4.w4

    def one(image):
        w4.qr.iram_case = wd.faster.side_by_side(w4.qr, image.place, 4)          # in a process of its own: nobody else sees it
        out, tables = w4.replay(image.place, image.nm, image.kept['dt'], image.kept['img'], image.one, image.kept['cases'], image.kept['field'])
        return json.dumps(out, sort_keys=True, default=str), tables
    seen = wd.faster.Side(now.place, 'both', [functools.partial(one, before), functools.partial(one, now)], 2).results()
    need(seen[0][0] == seen[1][0], 'a scenario ends differently')
    need(seen[0][1] == seen[1][1] and len(seen[0][1]) > 5, 'other tables')
    return dict(published=len(seen[0][1]), results_and_tables='as before')


# ---- the decoder on the linked image ----

class Synaptics:
    """What Xiaomi's driver reads from an S7040: list of functions, F01, F12."""
    address = 0x20

    def __init__(self, status=0x80, asleep=0):
        r = self.r = bytearray(0xa00)
        r[0xe9:0xef], r[0xe3:0xe9] = bytes((0x90, 0x18, 0x20, 0x30, 1, 1)), bytes((0x40, 0x48, 0x50, 0x60, 1, 0x12))
        r[0x90], r[0x9b:0xa5], r[0x30] = 1, b'S7040 test', status
        self.f12 = {0x45: bytes((0, 1, 1, 0x80, 0x10)), 0x47: b'\x03', 0x48: bytes((0, 2, 0x80)), 0x51: bytes((0xff, 5, 0xff, 7)), 0x52: b'\x01\x0a'}
        self.set, self.asleep, self.page = {}, asleep, 0

    def __call__(self, w, n):
        if self.asleep:
            self.asleep -= 1
            return None
        if len(w) == 2 and w[0] == 0xff:
            self.page = w[1]
            return b''
        at = self.page << 8 | w[0]
        if len(w) == 2:
            self.set[at] = w[1]
            return b''
        if at in self.set and n == 1:
            return bytes((self.set[at],))
        if at in self.f12 and n <= len(self.f12[at]):
            return self.f12[at][:n]
        return bytes(self.r[at:at + n]) if at + n <= len(self.r) else None


class Atmel:
    """A maXTouch: head, list of objects with its sum, T5, T44, T100."""
    address = 0x4a

    def __init__(self, variant):
        m = self.m = bytearray(0x400)
        m[:7] = bytes((0xa4, variant, 0x10, 0xaa, 24, 32, 3))
        m[7:25] = bytes((44, 0xff, 0, 0, 0, 0, 5, 0, 1, 8, 0, 0, 100, 0, 2, 25, 0, 4))
        crc = 0
        for i in range(0, 25, 2):
            crc = crc << 1 ^ (m[i] | (m[i + 1] << 8 if i + 1 < 25 else 0))
            crc ^= 0x180001b if crc & 0x1000000 else 0
        m[25:28] = (crc & 0xffffff).to_bytes(3, 'little')
        m[0x20d:0x20f], m[0x218:0x21a] = b'\xff\x05', b'\xff\x07'

    def __call__(self, w, n):
        return bytes(self.m[w[0] | w[1] << 8:][:n]) if len(w) == 2 and n else None


ENXIO = 6


def decoder(image):
    """mocha_touch_init() with the platform and the bus answered here."""
    import handoff_check as hc                       # windows-desktop/touch-board, on sys.path through the older scripts
    R, symbols = image.R, hc.board.syms(image.place / 'firmware.elf')
    raw = image.place / 'firmware.bin'
    out = {}
    stages = dict(discovery=14, sealed=17)
    cases = {'1664T': (Atmel(0x04), 0x4a, 'MTCH chip: Atmel maXTouch a4/04 at 4a'), '1066T': (Atmel(0x0b), 0x4a, 'MTCH chip: Atmel maXTouch a4/0b at 4a'),
             'S7040': (Synaptics(), 0x20, 'MTCH chip: Synaptics at 20, name S7040 test'),
             'S7040 that wakes up late': (Synaptics(asleep=7), 0x20, 'MTCH chip: Synaptics at 20, name S7040 test'),
             'S7040 without firmware': (Synaptics(status=0x40), None, 'stopped at: has no firmware (update mode)'),
             'nobody': (None, None, 'other addresses that answer: none')}
    for name, (chip, address, line) in cases.items():
        vm = hc.machine(raw, symbols)
        s, m, text = vm.s, vm.uc, []

        class Screen:
            cstr, word, printf, puts = R.Session.cstr, R.Session.word, R.Session.printf, R.Session.puts
        screen = Screen()
        screen.m, screen.vm, screen.text = m, vm, text
        seen = dict(sealed=[], abort=0, ms=0, transfers=0)

        def transfer(ctx, a, w, nw, *_):
            sp = m.reg_read(arm.UC_ARM_REG_SP)
            r, nr = vm.get(sp), vm.get(sp + 4)
            seen['transfers'] += 1
            need(ctx == 0 and not seen['sealed'] and seen['transfers'] < 5000, 'a transfer that should not be')
            answer = chip(bytes(m.mem_read(w, nw)) if nw else b'', nr) if chip and a & 0xff == chip.address else None
            if answer is None:
                return -ENXIO & 0xffffffff
            need(len(answer) == nr, 'length of an answer')
            if nr:
                m.mem_write(r, answer)
            return 0

        def seal(a, *_):
            seen['sealed'].append(a & 0xff)
            m.mem_write(s['mocha_touch_hw'] + 20, bytes((a & 0xff, 0)))
            return 0

        def wait(ms, *_):
            seen['ms'] += ms
            if seen['ms'] > 60000:
                seen['ms'] = -1
                m.emu_stop()
            return 0
        for fn, model in {'mocha_touch_platform_init': lambda *_: 0, 'mocha_touch_boot_xfer': transfer, 'mocha_touch_platform_fault': lambda *_: 0,
                          'mocha_touch_platform_stage': lambda *_: stages['sealed' if seen['sealed'] else 'discovery'], 'mocha_touch_platform_seal': seal,
                          'mocha_touch_platform_abort': lambda *_: seen.__setitem__('abort', seen['abort'] + 1) or 0, 'mocha_touch_boot_delay_ms': wait,
                          'mocha_touch_platform_i2c_trace': lambda *_: 0, 'printf': screen.printf, 'puts': screen.puts}.items():
            vm.intercept(fn, model)
        try:
            vm.run(s['mocha_touch_init'])
        except Failure:
            raise
        except Exception as error:
            need(seen['ms'] >= 0, f'{name}: the start waits for ever')
            raise Failure(f'{name}: {type(error).__name__} {error}')
        need(seen['ms'] >= 0, f'{name}: the start waits for ever')
        said = ''.join(text)
        need(line in said, f'{name}: the screen says {said!r}'[:400])
        found = address is not None
        need(seen['sealed'] == ([address] if found else []) and seen['abort'] == (not found), f'{name}: sealed {seen["sealed"]}, switched off {seen["abort"]} times')
        need(('MTCH reader ready' in said) == found and ('MTCH decoder unavailable (stage=14 errno=-1)' in said) != found, f'{name}: last line')
        need(found or 8000 <= seen['ms'] < 14000, f'{name}: {seen["ms"]} ms')
        if name.startswith('S7040') and found:
            want = {0x53: 0xff, 0x21: 2, 0x20: 0x80}         # all of a finger, its interrupt, awake and configured
            need(chip.set == (want | {0x18: 1} if name.endswith('late') else want), f'{name}: settings {chip.set}')
        out[name] = dict(result='recognised' if found else 'goes on without touch', transfers=seen['transfers'], waited_ms=seen['ms'])
    return out
