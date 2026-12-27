#!/usr/bin/python3 -B
"""Link the desktop firmware of ../cpu-freq-1020-2 plus menu.c (the boot menu), and check it on the host.

menu.c shows a menu before Windows is started: after the first successful efi_smbios_register(), which
efi_init_obj_list() calls before the CPU clock is raised and before any other core is started. It is
reached through ld --wrap=efi_smbios_register. Its pictures and layout come from assets.py (menu_assets.h is
generated at build time, not stored).

Checks added here, on the linked image:
  * ../cpu-freq-1020-2's own build and checks run unchanged on this link (its symbol allowance widened by ours)
  * symbols differ from that image only by menu.c's; nothing of it is in the run-time image
  * the wrapper is called only by efi_init_obj_list; the menu is called only by the wrapper
  * emulation of the real linked code with a frame buffer, three keys and a clock:
      - the frame buffer equals assets.py's independent model, pixel for pixel, in six states and at 16 and 32 bpp
      - the countdown starts Windows; the first key only stops it; a key held from the start does nothing
      - each entry does its own action and nothing else: the only device writes are PMC_SCRATCH0 and PMC_CNTRL,
        with the expected values, and only for the four reset entries
      - the menu is skipped, with no write at all, when the display is absent or not as expected

  build.py            print the receipt
  build.py --write    write receipt.json and the output directory (both must not exist)
  build.py --verify   rebuild and compare with both

Host only. No boot image is packed here; nothing runs on a device; no card is read or written.
"""
import argparse, contextlib, hashlib, importlib.util, io, json, os, re, struct, sys, tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
FQDIR = TRIAD / 'cpu-freq-1020-2'
OUT = ROOT / 'build/windows-triad-r7/ap-desk4-menu-1'
RECEIPT = HERE / 'receipt.json'
PINNED = {
    FQDIR / 'build.py': '912591a99ba95aa46f47ed4292c54856f79a957200f0affcfcc7491dd3125eef',
    FQDIR / 'cpufreq.c': '14331a584c63f884b3a258ee8e20dd5eb530190cd56310ef9f39f3e2a163ac42',
    FQDIR / 'receipt.json': '8a664eea19834428b027955c2141945d1ac100efa0dfd2dd155f28a0bbf05ce3',
}
OURS = {'__wrap_efi_smbios_register', 'mocha_menu', 'mocha_menu_ran', 'mocha_menu_choice', 'mocha_menu_card',
        'mocha_menu_ram', 'menu_blob', 'menu_sprites'}
STATIC = {'mm_' + n for n in ('native', 'put', 'rect', 'blit', 'rrect', 'centered', 'glyph', 'glyphs', 'card', 'bar',
                              'digit', 'item', 'message', 'frame', 'reset_with', 'fb', 'stride', 'wide')}
STATIC |= {f'{n}.{i}' for n in ('icon', 'label', 'card_text', 'names', 'CSWTCH') for i in range(40)}
STATIC |= {f'{n}.{s}.{i}' for n in STATIC | OURS for s in ('constprop', 'isra', 'part') for i in range(4)}
PMC_CNTRL, PMC_SCRATCH0 = 0x7000e400, 0x7000e450
MAIN_RST, MODES = 0x10, 0xc0000002
FB, AUX = 0x30000000, 0x2f000000
WINDOWS, ANDROID, RECOVERY, FASTBOOT, REBOOT, OFF, SKIPPED = 0, 1, 2, 3, 4, 5, 0x100
DOWN, UP, POWER = 'Volume Down', 'Volume Up', 'Power'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


for _p, _d in PINNED.items():
    if sha(_p) != _d:
        raise SystemExit(f'FAIL: pinned file changed: {_p}')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fq = load('mocha_freq1020b_build_for_menu', FQDIR / 'build.py')
assets = load('mocha_menu_assets', HERE / 'assets.py')
mt, d4, fw, ab, require = fq.mt, fq.d4, fq.fw, fq.ab, fq.require
W, H, L = assets.W, assets.H, assets.L


def priv_layout(work):
    """Offsets inside struct video_priv, from the compiler that builds the firmware."""
    fields = ('xsize', 'ysize', 'bpix', 'fb', 'line_length')
    src = work / 'offs.c'
    src.write_text('#include <config.h>\n#include <dm.h>\n#include <video.h>\n#include <sysreset.h>\n#include <linux/stddef.h>\n'
                   'const unsigned int mm_offs[] __attribute__((section(".mmoffs"), used)) = {'
                   + ','.join(f'offsetof(struct video_priv, {f})' for f in fields)
                   + ', VIDEO_BPP8, VIDEO_BPP16, VIDEO_BPP32, UCLASS_VIDEO, SYSRESET_POWER_OFF };\n')
    fw.compile_object('common/.main.o.cmd', src, work / 'offs.o')
    cc = (fw.BOARD / 'common/.main.o.cmd').read_text().split(' := ', 1)[1].split()[0]
    fw.run([re.sub(r'gcc$', 'objcopy', cc), '-O', 'binary', '-j', '.mmoffs', work / 'offs.o', work / 'offs.bin'])
    v = struct.unpack('<10I', (work / 'offs.bin').read_bytes())
    return dict(zip(fields, v[:5]), bpp8=v[5], bpp16=v[6], bpp32=v[7], uclass_video=v[8], sysreset_power_off=v[9])


def to565(img):
    from PIL import Image, ImageChops
    r, g, b = img.split()
    lo = ImageChops.add(g.point(lambda v: (v >> 2 & 7) << 5), b.point(lambda v: v >> 3))
    hi = ImageChops.add(r.point(lambda v: v >> 3 << 3), g.point(lambda v: v >> 5))
    return Image.merge('LA', (lo, hi)).tobytes()


def emulate(work, lay, spr):
    import handoff_check as hc
    from PIL import Image
    from unicorn import UC_HOOK_MEM_WRITE, UcError
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_SP
    board = hc.board
    symbols = board.syms(work / 'firmware.elf')
    image = (work / 'firmware.bin').read_bytes()
    pngs = {}

    def run(name, keys=(), bpp=32, video=0, size=(W, H), real=0, calls=1, chip=0x40, ram=200, card=1, off_works=False,
            keep=(), scratch=0x40000102, limit_ms=60000):
        """keys: (key, from_ms, to_ms) held intervals. keep: sync numbers (from 1) whose frame is kept."""
        vm = board.Replay(image, symbols)
        s, uc = vm.s, vm.uc
        for v in ('mocha_menu_ran', 'mocha_menu_choice', 'mm_fb', 'mm_stride', 'mm_wide'):
            if v in s:
                vm.put(s[v], 0)
        step = bpp // 8
        uc.mem_map(FB, W * H * 4)
        uc.mem_map(AUX, 0x1000)
        uc.mem_map(PMC_CNTRL & ~0xfff, 0x1000)
        vm.put(PMC_SCRATCH0, scratch)
        vm.put(PMC_CNTRL, 0x00000400)
        uc.mem_map(0x70000000, 0x1000)
        vm.put(0x70000804, 0x00110000 | chip << 8 | 0x11)
        priv, vid = AUX + 0x100, AUX + 0x40
        uc.mem_write(priv + lay['xsize'], struct.pack('<H', size[0]))
        uc.mem_write(priv + lay['ysize'], struct.pack('<H', size[1]))
        vm.put(priv + lay['bpix'], {8: lay['bpp8'], 16: lay['bpp16'], 32: lay['bpp32']}[bpp])
        vm.put(priv + lay['fb'], FB)
        vm.put(priv + lay['line_length'], W * step)
        handles = {DOWN: AUX + 0x200, UP: AUX + 0x210, POWER: AUX + 0x220}
        seen = dict(real=0, us=0, sync=0, frames={}, writes=[], off=0, labels=[], stopped=None)

        def held(dev, *_):
            ms = seen['us'] // 1000
            label = next(k for k, v in handles.items() if v == dev)
            return int(any(k == label and a <= ms < b for k, a, b in keys))

        def first_video(uclass, out, *_):
            require(uclass == lay['uclass_video'], 'uclass asked for')
            if video:
                return video
            vm.put(out, vid)
            return 0

        def get_priv(dev, *_):
            require(dev == vid, 'video handle')
            return priv

        def by_label(text, out, *_):
            label = bytes(uc.mem_read(text, 32)).split(b'\0')[0].decode()
            seen['labels'].append(label)
            vm.put(out, handles[label])
            return 0

        def delay(us, *_):
            seen['us'] += us
            if seen['us'] > limit_ms * 1000:
                seen['stopped'] = 'time limit'
                uc.emu_stop()
            return 0

        def sync(*_):
            seen['sync'] += 1
            if seen['sync'] in keep:
                seen['frames'][seen['sync']] = (seen['us'] // 1000, bytes(uc.mem_read(FB, W * H * step)))
            return 0

        def power_off(kind, *_):
            require(kind == lay['sysreset_power_off'], 'sysreset type')
            seen['off'] += 1
            if off_works:
                seen['stopped'] = 'power off'
                uc.emu_stop()
            return 0

        def real_init(*_):
            seen['real'] += 1
            return real

        def wr(uc_, op, addr, sz, value, _):
            require(sz == 4 and addr in (PMC_SCRATCH0, PMC_CNTRL), f'{name}: write to {addr:#x}')
            seen['writes'].append((addr, value & 0xffffffff))
            if addr == PMC_CNTRL and value & MAIN_RST:
                seen['stopped'] = 'reset'
                uc.emu_stop()
        for sym, fn in (('efi_smbios_register', real_init), ('uclass_first_device_err', first_video),
                        ('dev_get_uclass_priv', get_priv), ('button_get_by_label', by_label),
                        ('button_get_state', held), ('udelay', delay), ('video_sync_all', sync),
                        ('get_timer', lambda base, *_: seen['us'] // 1000 - base), ('sysreset_walk', power_off),
                        ('mocha_menu_card', lambda *_: card), ('mocha_menu_ram', lambda *_: ram)):
            vm.intercept(sym, fn)
        uc.hook_add(UC_HOOK_MEM_WRITE, wr, begin=0x40000000, end=0x7fffffff)
        rets = []
        for _ in range(calls):
            uc.reg_write(UC_ARM_REG_SP, board.SCRATCH + 0xf000)
            uc.reg_write(UC_ARM_REG_LR, board.RETURN)
            try:
                uc.emu_start(s['__wrap_efi_smbios_register'], board.RETURN, count=3_000_000_000)
            except UcError as e:
                require(False, f'{name}: {e}')
            if seen['stopped']:
                break
            require(uc.reg_read(board.UC_ARM_REG_PC) == board.RETURN, name + ': did not return')
            rets.append(uc.reg_read(board.REGS[0]))
        return dict(seen, rets=rets, choice=vm.get(s['mocha_menu_choice']), ran=vm.get(s['mocha_menu_ran']),
                    fb=bytes(uc.mem_read(FB, W * H * step)), scratch_end=vm.get(PMC_SCRATCH0))

    def same(frame, model, bpp, name):
        want = model.tobytes('raw', 'BGRX') if bpp == 32 else to565(model)
        if frame != want:
            step = len(want) // (W * H)
            bad = [i // step for i in range(0, len(want), step) if frame[i:i + step] != want[i:i + step]]
            xs, ys = [i % W for i in bad], [i // W for i in bad]
            require(False, f'{name}: the frame buffer differs from the model in {len(bad)} pixels, '
                           f'x {min(xs)}..{max(xs)}, y {min(ys)}..{max(ys)}')

    def model(**kw):
        return assets.Model(spr).screen(**kw)

    def png(key, frame):
        buf = io.BytesIO()
        Image.frombuffer('RGB', (W, H), frame, 'raw', 'BGRX', 0, 1).save(buf, 'PNG')
        pngs[key] = buf.getvalue()

    def press(key, at):
        return (key, at, at + 60)

    def summary(r, **extra):
        return dict(choice=r['choice'], stopped=r['stopped'], syncs=r['sync'], ended_ms=r['us'] // 1000,
                    writes=[[hex(a), hex(v)] for a, v in r['writes']], power_off_calls=r['off'], **extra)

    out = {}
    black = bytes(W * H * 4)

    # 1 no key: counts down, starts Windows. Frames: the first, and the one at 2.0 s.
    r = run('countdown', keep=(1, 21))
    require(r['rets'] == [0] and r['real'] == 1 and r['choice'] == WINDOWS and r['ran'] == 1 and not r['writes'] and
            not r['off'] and r['fb'] == black and 5000 <= r['us'] // 1000 <= 5020 and r['sync'] == 51 and
            sorted(r['labels']) == sorted((DOWN, UP, POWER)), f'countdown: {summary(r)}')
    require(r['frames'][21][0] == 2000, 'countdown: frame time')
    same(r['frames'][1][1], model(sel=0, secs=5), 32, 'first frame')
    same(r['frames'][21][1], model(sel=0, secs=3, bar=L['BAR_W'] - 2000 * L['BAR_W'] // 5000), 32, 'frame at 2.0 s')
    png('screen-countdown.png', r['frames'][21][1])
    out['no key'] = summary(r, frames_equal_model=['first', 'at 2.0 s'])

    # 2 first key stops the countdown only; volume down moves to Android; power resets with the mode bits cleared
    r = run('android', keys=(press(POWER, 1000), press(DOWN, 2000), press(POWER, 3000)), keep=(11, 12))
    require(r['stopped'] == 'reset' and r['choice'] == ANDROID and r['us'] // 1000 < 3100 and not r['off'] and
            r['writes'] == [(PMC_SCRATCH0, 0x00000100), (PMC_CNTRL, 0x410)], f'android: {summary(r)}')
    same(r['frames'][11][1], model(sel=0, secs=0, msg='MSG_STOP'), 32, 'stopped frame')
    same(r['frames'][12][1], model(sel=1, secs=0), 32, 'android frame')
    png('screen-stopped.png', r['frames'][11][1])
    png('screen-android.png', r['frames'][12][1])
    out['power stops, down, power: Android'] = summary(r, frames_equal_model=['stopped', 'Android selected'])

    # 3..5 the other reset entries
    for label, downs, choice, scratch in (('recovery', 2, RECOVERY, 0x80000100), ('fastboot', 3, FASTBOOT, 0x40000100),
                                          ('reboot', 4, REBOOT, 0x00000100)):
        keys = [press(UP, 500)] + [press(DOWN, 1000 + 300 * i) for i in range(downs)] + [press(POWER, 4000)]
        r = run(label, keys=tuple(keys))
        require(r['stopped'] == 'reset' and r['choice'] == choice and not r['off'] and
                r['writes'] == [(PMC_SCRATCH0, scratch), (PMC_CNTRL, 0x410)], f'{label}: {summary(r)}')
        out[label] = summary(r)

    # 6 power off: reached with volume up (wraps); if the call returns, a red line; down wraps to Windows; power starts it
    keys = (press(DOWN, 500), press(UP, 1000), press(POWER, 2000), press(DOWN, 3000), press(POWER, 4000))
    r = run('off fails', keys=keys, card=0, keep=(7, 8, 9))
    require(r['rets'] == [0] and r['choice'] == WINDOWS and r['off'] == 1 and not r['writes'] and r['fb'] == black,
            f'off fails: {summary(r)}')
    same(r['frames'][7][1], model(sel=5, secs=0, card=0), 32, 'off selected')
    same(r['frames'][8][1], model(sel=5, secs=0, msg='MSG_OFFFAIL', card=0), 32, 'off failed')
    same(r['frames'][9][1], model(sel=0, secs=0, card=0), 32, 'back on Windows')
    png('screen-off-failed.png', r['frames'][8][1])
    out['up wraps to power off, the call returns, down wraps to Windows, power'] = summary(
        r, frames_equal_model=['power off selected', 'failure line', 'Windows selected'])
    r = run('off works', keys=keys[:3], off_works=True)
    require(r['stopped'] == 'power off' and r['choice'] == OFF and r['off'] == 1 and not r['writes'], f'off: {summary(r)}')
    out['power off'] = summary(r)

    # 7 keys held from the start do nothing
    r = run('held', keys=((POWER, 0, 99999), (DOWN, 0, 99999)))
    require(r['rets'] == [0] and r['choice'] == WINDOWS and not r['writes'] and not r['off'] and
            5000 <= r['us'] // 1000 <= 5020, f'held: {summary(r)}')
    out['power and volume down held from the start'] = summary(r)

    # 8 16 bits per pixel, other values in the status row
    r = run('16 bpp', bpp=16, chip=0x35, ram=194, card=2, keep=(1,))
    require(r['rets'] == [0] and r['choice'] == WINDOWS and not r['writes'], f'16 bpp: {summary(r)}')
    same(r['frames'][1][1], model(sel=0, secs=5, k1=0, ram_centi_gb=194, card=2), 16, '16 bpp frame')
    out['16 bits per pixel, another chip id, 1.94 GB, card state unknown'] = summary(r, frames_equal_model=['first'])

    # 9 skipped: nothing drawn, nothing written, Windows goes on
    for label, kw in (('no video device', dict(video=-19 & 0xffffffff)), ('display 1280x800', dict(size=(1280, 800))),
                      ('8 bits per pixel', dict(bpp=8))):
        r = run(label, **kw)
        require(r['rets'] == [0] and r['choice'] == SKIPPED and r['ran'] == 1 and not r['writes'] and not r['sync'] and
                not r['us'] and r['fb'] == bytes(len(r['fb'])), f'{label}: {summary(r)}')
        out['skipped: ' + label] = summary(r)

    # 10 the wrapper: an error from the real function is passed on without a menu; the menu runs once
    r = run('real fails', real=0x80000009)
    require(r['rets'] == [0x80000009] and r['ran'] == 0 and not r['sync'] and not r['us'], f'real fails: {summary(r)}')
    out['efi_smbios_register fails'] = dict(returned=hex(r['rets'][0]), menu_ran=0)
    r = run('twice', calls=2)
    require(r['rets'] == [0, 0] and r['real'] == 2 and r['sync'] == 51, f'twice: {summary(r)}')
    out['called twice'] = dict(real_calls=2, menus=1)
    return out, pngs


def build(work):
    spr = assets.sprites()
    head = assets.header(spr)
    (work / 'menu_assets.h').write_text(head)
    lay = priv_layout(work)
    obj = work / 'menu.o'
    fw.compile_object('common/.main.o.cmd', HERE / 'menu.c', obj, ('-I' + str(work), '-Werror'))
    link, seen = fw.link, {}

    def with_menu(w, inputs, name, extra_wrap):
        if name == 'desk4':
            inputs = [*inputs[:-2], str(obj), *inputs[-2:]]
            extra_wrap = (*extra_wrap, 'efi_smbios_register')
            seen['inputs'] = list(inputs)
        return link(w, inputs, name, extra_wrap)
    fw.link, allowed = with_menu, fq.LOCAL
    fq.LOCAL = allowed | OURS | STATIC
    try:
        with contextlib.redirect_stdout(sys.stderr):
            base, files = fq.build(work)
    finally:
        fw.link, fq.LOCAL = link, allowed
    require(seen and seen['inputs'][-3] == str(obj) and sum(x == str(obj) for x in seen['inputs']) == 1, 'link inputs')
    prev = json.loads((FQDIR / 'receipt.json').read_text())
    base = json.loads(json.dumps(base))
    moved = sorted(k for k in prev if k not in ('link', 'outputs', 'desk4', 'sources', 'cpufreq') and base[k] != prev[k])
    freq = {k: v for k, v in base['cpufreq'].items() if k != 'wrapper_callers'}
    require(not moved and freq == {k: v for k, v in prev['cpufreq'].items() if k != 'wrapper_callers'} and
            base['link']['cpufreq_object_sha256'] == prev['link']['cpufreq_object_sha256'],
            f'../cpu-freq-1020-2 results differ on this link: {moved}')
    raw, nm = files['firmware.bin'], files['firmware.nm'].decode()
    old_nm = (ROOT / 'build/windows-triad-r7/ap-desk4-freq1020-2/firmware.nm').read_text()

    def table(text):
        return {f[2]: (int(f[0], 16), f[1]) for f in (line.split() for line in text.splitlines()) if len(f) == 3}
    a, b = table(old_nm), table(nm)
    gained = set(b) - set(a)
    require(OURS <= gained <= OURS | STATIC and not set(a) - set(b), f'symbols: {sorted(set(a) ^ set(b))}')
    lo, hi = b['__efi_runtime_start'][0], b['__efi_runtime_stop'][0]
    require(not any(lo <= b[k][0] < hi for k in gained), 'menu.c reached the run-time image')
    funcs = ab.objdump_functions(work / 'firmware.elf')
    mine = sorted(f for f in gained if f in funcs)
    calls = sorted(set().union(*(set(d4.callees(funcs, f)) for f in mine)) - set(mine))
    wrapper_callers = ab.callers_of(funcs, '__wrap_efi_smbios_register')
    permitted = {'efi_smbios_register', 'uclass_first_device_err', 'dev_get_uclass_priv', 'button_get_by_label',
                 'button_get_state', 'udelay', 'get_timer', 'video_sync_all', 'sysreset_walk',
                 'snprintf', 'ofnode_path', 'uclass_get_device_by_ofnode', 'mmc_get_mmc_dev', 'mmc_getcd',
                 '__aeabi_uidiv', '__aeabi_uidivmod', '__aeabi_idiv', '__aeabi_idivmod', '__aeabi_uldivmod', 'memset'}
    require(set(calls) <= permitted and {'button_get_state', 'get_timer', 'sysreset_walk', 'efi_smbios_register'} <= set(calls)
            and wrapper_callers == ['efi_init_obj_list'] and
            ab.callers_of(funcs, 'efi_smbios_register') == ['__wrap_efi_smbios_register'] and
            ab.callers_of(funcs, 'mocha_menu') == ['__wrap_efi_smbios_register'], f'calls: {calls} {wrapper_callers}')
    for f in mine:
        ops = [i[2] for i in funcs[f]]
        require(not any(re.fullmatch(r'svc|smc|hvc|mcr|mrc', o) for o in ops), f'{f}: privileged instruction')
    if os.environ.get('MOCHA_MENU_KEEP'):                       # debugging aid: keep the link for --emulate
        for n in ('firmware.elf', 'firmware.bin'):
            (Path(os.environ['MOCHA_MENU_KEEP']) / n).write_bytes((work / n).read_bytes())
    emulation, pngs = emulate(work, lay, spr)
    result = dict(
        schema='mocha-ap-desk4-menu-link/1',
        status='Host link and emulation only. No boot image was packed by this script; nothing ran on a device; '
               'no card was read or written.',
        sources={str(p.relative_to(ROOT)): sha(p) for p in (HERE / 'build.py', HERE / 'menu.c', HERE / 'assets.py')},
        pinned={str(p.relative_to(ROOT)): sha(p) for p in PINNED},
        assets=dict(header_sha256=hashlib.sha256(head.encode()).hexdigest(), pictures=len(spr),
                    packed_bytes=sum(len(assets.pack(v)) for v in spr.values()), fonts=assets.font_hashes(),
                    version_shown=assets.VERSION, screen=[W, H], seconds=assets.COUNT),
        baseline=dict(receipt=str((FQDIR / 'receipt.json').relative_to(ROOT)), raw_sha256=prev['link']['raw_sha256'],
                      note='the link inside image e0d66e76..., which ran on the board on 2026-12-22 01:41',
                      freq_results_equal_on_this_link=True),
        link=dict(added_to_baseline=['menu.o'], wrapped=['efi_smbios_register'], menu_object_sha256=sha(obj),
                  raw_sha256=hashlib.sha256(raw).hexdigest(), raw_bytes=len(raw), baseline_raw_bytes=prev['link']['raw_bytes'],
                  map_sha256=hashlib.sha256(nm.encode()).hexdigest(), symbols_gained=sorted(gained), symbols_lost=[]),
        menu=dict(calls=calls, wrapper_callers=wrapper_callers, in_runtime_image=False, video_priv=lay,
                  entries=['Windows', 'Android', 'recovery', 'fastboot', 'reboot', 'power off'],
                  keys=dict(volume_down='next', volume_up='previous', power='confirm',
                            first_press='stops the countdown only', held_from_start='ignored until released'),
                  actions={'Windows': 'returns; start-up goes on',
                           'Android, reboot': 'PMC_SCRATCH0 boot-mode bits cleared, PMC_CNTRL MAIN_RST',
                           'recovery': 'PMC_SCRATCH0 bit 31, MAIN_RST', 'fastboot': 'PMC_SCRATCH0 bit 30, MAIN_RST',
                           'power off': 'sysreset_walk(SYSRESET_POWER_OFF)'},
                  reference='tegra_assert_system_reset, Android kernel arch/arm/mach-tegra/common.c; '
                            'U-Boot drivers/sysreset/sysreset_palmas.c'),
        emulation=emulation,
        desk4=base['desk4'],
        limits=['The display, the three keys, the clock and the PMC are a model in emulation. What the board does is unknown until it runs.',
                'mocha_menu_card (card detect of the SD host) and mocha_menu_ram (gd->ram_size) were replaced by fixed values in emulation; their own code did not run.',
                'Whether the card-detect line reads correctly on this board is not known; the status row only shows it, it blocks nothing.',
                'Recovery and fastboot by PMC_SCRATCH0 are what the Android kernel does; that the tablet\'s boot loader honours them after this firmware is not verified.',
                'Power off through the Palmas driver has never run on this board.',
                'Android and reboot do the same thing while the firmware is started from RAM: a reset, after which the tablet starts Android.',
                'The status row shows the chip named by its ID register and the installed memory U-Boot reports, not the 1.94 GB Windows shows; no CPU count and no clock: the other cores are started and the clock is raised after the menu.',
                *prev['limits']])
    files = dict(files, **pngs)
    result['outputs'] = {k: hashlib.sha256(v).hexdigest() for k, v in sorted(files.items())}
    return result, files



def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--emulate', metavar='DIR', help='debugging aid: emulate a kept link only; not a receipt')
    args = ap.parse_args()
    if args.emulate:
        with tempfile.TemporaryDirectory(prefix='mocha-ap-menu-', dir='/var/tmp') as tmp, contextlib.redirect_stdout(sys.stderr):
            (Path(tmp) / 'menu_assets.h').write_text(assets.header())
            lay = priv_layout(Path(tmp))
        out, pngs = emulate(Path(args.emulate), lay, assets.sprites())
        for n, d in pngs.items():
            (Path(args.emulate) / n).write_bytes(d)
        print(json.dumps(out, indent=1))
        return
    with tempfile.TemporaryDirectory(prefix='mocha-ap-menu-', dir='/var/tmp') as tmp, \
            contextlib.redirect_stdout(sys.stderr):
        result, files = build(Path(tmp))
    text = json.dumps(result, indent=2) + '\n'
    if args.verify:
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        require(OUT.is_dir() and {p.name: p.read_bytes() for p in OUT.iterdir()} == files, 'output directory differs')
        print('OK: freq-1020-2 checks hold on this link; menu.o the only addition; %d cases emulated; raw %s' %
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
