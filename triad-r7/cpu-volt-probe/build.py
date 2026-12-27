#!/usr/bin/python3 -B
"""Link the desktop firmware of ../mem-top plus vprobe.c, and check it on the host.

vprobe.c prints, once at start-up, the CPU supply registers of the PMIC and the CPU clock settings, and
holds them on screen for 25 seconds. It reads only. It is reached through ld --wrap=efi_watchdog_register.

Checks added here, on the linked image:
  * ../mem-top's own build and checks run unchanged on this link (its symbol allowance widened by ours)
  * symbols differ from ../mem-top's image only by vprobe.c's; nothing of it is in the run-time image
  * the wrapper is called only by efi_init_obj_list; the probe calls no write function
  * emulation of the real linked probe: the lines it prints for known register contents, that it writes
    to no device page, that the thermal block is not touched when its clock is off or it is in reset,
    and that no PMIC register is read when the PMIC is not found

  build.py            print the receipt
  build.py --write    write receipt.json and the output directory (both must not exist)
  build.py --verify   rebuild and compare with both

Host only. No boot image is packed here; nothing runs on a device; no card is read or written.
"""
import argparse, contextlib, hashlib, importlib.util, json, os, re, sys, tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
MTDIR = TRIAD / 'mem-top'
OUT = ROOT / 'build/windows-triad-r7/ap-desk4-vprobe-1'
RECEIPT = HERE / 'receipt.json'
PINNED = {
    MTDIR / 'build.py': '8787b603f243880e723d633d6301605d7146111611246702e6ae97ccc493e51e',
    MTDIR / 'memtop.c': '0114449a937eb393b8926a5f31f08017bcf1b7664677bea1b4a232b6ae421559',
    MTDIR / 'receipt.json': '8050ef01a69a6140bbdcd459b1ae55ae654d87212bbeb097e2a90d7cba85a74d',
}
OURS = {'__wrap_efi_watchdog_register', 'mocha_vprobe', 'mocha_vprobe_ran'}
LOCAL = {'line'}
CAR, FLOW, THERM = 0x60006000, 0x60007000, 0x700e2000
READS = {CAR + 0x050: 0xc0000000, CAR + 0x0e0: 0x4000ae01, CAR + 0x0e4: 0x00000400, CAR + 0x368: 0x20008888,
         CAR + 0x36c: 0x80000000, CAR + 0x370: 0x20004444, FLOW + 0x02c: 0x00000000}
THERM_READS = {THERM + 0x080: 0x11111111, THERM + 0x084: 0x22222222, THERM + 0x1c8: 0x33333333,
               THERM + 0x1cc: 0x44444444}
PMIC = [0x01, 0x00, 0x38, 0x3c, 0x01, 0x00, 0x00, 0x49]
HOLD = 25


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


mt = load('mocha_memtop_build_for_vprobe', MTDIR / 'build.py')
d4, fw, ab, require = mt.d4, mt.fw, mt.ab, mt.require


def emulate(work):
    import handoff_check as hc
    from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
    board = hc.board
    symbols = board.syms(work / 'firmware.elf')
    out = {}
    for name, enb, rst, pmic_rc in (('thermal block on', 1 << 14, 0, 0), ('thermal clock off', 0, 0, 0),
                                    ('thermal block in reset', 1 << 14, 1 << 14, 0),
                                    ('PMIC not found', 1 << 14, 0, -19)):
        vm = hc.machine(work / 'firmware.bin', symbols)
        s = vm.s
        vm.put(s['mocha_vprobe_ran'], 0)
        therm_on = bool(enb) and not rst
        vm.uc.mem_map(CAR, 0x2000)                       # clock controller and flow controller pages
        for a, v in {**READS, CAR + 0x018: enb | 0x00010000, CAR + 0x00c: rst | 0x00000100}.items():
            vm.put(a, v)
        if therm_on:
            vm.uc.mem_map(THERM, 0x1000)
            for a, v in THERM_READS.items():
                vm.put(a, v)
        seen = dict(real=0, lines=[], pmic=[], names=[], delay=[], sync=0, io_reads=[], io_writes=[])
        handle = 0x7f000040

        def real(*_):
            seen['real'] += 1
            return 0

        def by_name(uclass, name, out, *_):
            seen['names'].append((uclass, bytes(vm.uc.mem_read(name, 12)).split(b'\0')[0].decode()))
            if not pmic_rc:
                vm.put(out, handle)
            return pmic_rc

        def pmic_read(dev, reg, *_):
            require(dev == handle, 'PMIC handle')
            seen['pmic'].append(reg)
            return PMIC[reg - 0x20]

        def puts(text, *_):
            seen['lines'].append(bytes(vm.uc.mem_read(text, 160)).split(b'\0')[0].decode())
            return 0

        def delay(us, *_):
            seen['delay'].append(us)
            return 0

        def sync(*_):
            seen['sync'] += 1
            return 0

        def io(uc, op, addr, size, value, _):
            if addr >= 0x60000000 and not (vm.base <= addr < vm.base + vm.image_size):
                seen['io_writes' if op == UC_MEM_WRITE else 'io_reads'].append(addr)
        for sym, fn in (('efi_watchdog_register', real), ('uclass_get_device_by_name', by_name),
                        ('pmic_reg_read', pmic_read), ('puts', puts), ('udelay', delay), ('video_sync_all', sync),
                        ('clock_get_rate', lambda *_: 696000000)):
            vm.intercept(sym, fn)
        hook = vm.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, io)
        require(vm.run(s['__wrap_efi_watchdog_register'], count=2_000_000) == 0, name + ': return value')
        vm.uc.hook_del(hook)
        require(seen['real'] == 1 and seen['sync'] == 1 and seen['delay'] == [1000000] * HOLD and
                vm.get(s['mocha_vprobe_ran']) == 1 and not seen['io_writes'], f'{name}: {seen}')
        require(seen['names'] == [(seen['names'][0][0], 'tps65913@58')], name + ': PMIC lookup')
        require(seen['pmic'] == ([] if pmic_rc else list(range(0x20, 0x28))), name + ': PMIC reads')
        want_io = sorted([*READS, CAR + 0x018, CAR + 0x00c, *(THERM_READS if therm_on else [])])
        require(sorted(seen['io_reads']) == want_io, f'{name}: device reads {[hex(x) for x in seen["io_reads"]]}')
        pm = ' '.join('%08x' % x for x in ([0] + PMIC if not pmic_rc else [pmic_rc & 0xffffffff] + [0xdeadbeef] * 8))
        want = ['MVP PMIC 20-27 ' + pm + '\n',
                'MVP CAR c0000000 4000ae01 00000400 20008888 80000000 20004444 00000000\n',
                'MVP XCPU HZ 297c1e00\n',
                ('MVP THERM %08x %08x 11111111 22222222 33333333 44444444\n' if therm_on else
                 'MVP THERM off %08x %08x\n') % (enb | 0x00010000, rst | 0x00000100)]
        require(seen['lines'] == want, f'{name}: lines {seen["lines"]}')
        out[name] = dict(lines=[x.rstrip('\n') for x in seen['lines']], pmic_registers_read=[hex(x) for x in seen['pmic']],
                         device_words_read=[hex(x) for x in sorted(seen['io_reads'])], device_writes=0,
                         hold_seconds=len(seen['delay']), pmic_uclass=seen['names'][0][0])
    return out


def build(work):
    obj = work / 'vprobe.o'
    fw.compile_object('common/.main.o.cmd', HERE / 'vprobe.c', obj, ('-Werror',))
    link, seen = fw.link, {}

    def with_probe(w, inputs, name, extra_wrap):
        if name == 'desk4':
            inputs = [*inputs[:-2], str(obj), *inputs[-2:]]
            extra_wrap = (*extra_wrap, 'efi_watchdog_register')
            seen['inputs'] = list(inputs)
        return link(w, inputs, name, extra_wrap)
    fw.link, allowed = with_probe, mt.LOCAL
    mt.LOCAL = allowed | OURS | LOCAL
    try:
        with contextlib.redirect_stdout(sys.stderr):
            base, files = mt.build(work)
    finally:
        fw.link, mt.LOCAL = link, allowed
    require(seen and seen['inputs'][-3] == str(obj) and sum(x == str(obj) for x in seen['inputs']) == 1, 'link inputs')
    prev = json.loads((MTDIR / 'receipt.json').read_text())
    base = json.loads(json.dumps(base))
    moved = sorted(k for k in prev if k not in ('link', 'outputs', 'desk4', 'memtop', 'sources') and base[k] != prev[k])
    require(not moved and base['memtop'] == prev['memtop'] and
            base['link']['memtop_object_sha256'] == prev['link']['memtop_object_sha256'] and
            base['link']['reset_object_sha256'] == prev['link']['reset_object_sha256'],
            f'../mem-top results differ on this link: {moved}')
    raw, nm = files['firmware.bin'], files['firmware.nm'].decode()
    old_nm = (ROOT / 'build/windows-triad-r7/ap-desk4-memtop-1/firmware.nm').read_text()

    def table(text):
        return {f[2]: (int(f[0], 16), f[1]) for f in (line.split() for line in text.splitlines()) if len(f) == 3}
    a, b = table(old_nm), table(nm)
    gained = set(b) - set(a)
    require(OURS <= gained <= OURS | LOCAL and not set(a) - set(b), f'symbols: {set(a) ^ set(b)}')
    lo, hi = b['__efi_runtime_start'][0], b['__efi_runtime_stop'][0]
    require(not any(lo <= b[k][0] < hi for k in gained), 'vprobe.c reached the run-time image')
    funcs = ab.objdump_functions(work / 'firmware.elf')
    calls = sorted(set(d4.callees(funcs, 'mocha_vprobe')) |
                   (set(d4.callees(funcs, 'line')) if 'line' in funcs else set()))
    allowed_calls = {'uclass_get_device_by_name', 'pmic_reg_read', 'snprintf', 'puts', 'clock_get_rate',
                     'video_sync_all', 'udelay', 'line'}
    require(set(calls) <= allowed_calls and {'pmic_reg_read', 'puts', 'udelay'} <= set(calls) and
            sorted(set(d4.callees(funcs, '__wrap_efi_watchdog_register'))) == ['efi_watchdog_register', 'mocha_vprobe'] and
            ab.callers_of(funcs, '__wrap_efi_watchdog_register') == ['efi_init_obj_list'] and
            ab.callers_of(funcs, 'efi_watchdog_register') == ['__wrap_efi_watchdog_register'] and
            ab.callers_of(funcs, 'mocha_vprobe') == ['__wrap_efi_watchdog_register'], f'calls: {calls}')
    for f in ('mocha_vprobe', '__wrap_efi_watchdog_register', *(['line'] if 'line' in funcs else [])):
        ops = [i[2] for i in funcs[f]]
        require(not any(re.fullmatch(r'svc|smc|hvc|mcr|mrc', o) for o in ops), f'{f}: {ops}')
    result = dict(
        schema='mocha-ap-desk4-vprobe-link/1',
        status='Host link and emulation only. No boot image was packed by this script; nothing ran on a device; '
               'no card was read or written.',
        sources={str(p.relative_to(ROOT)): sha(p) for p in (HERE / 'build.py', HERE / 'vprobe.c')},
        pinned={str(p.relative_to(ROOT)): sha(p) for p in PINNED},
        baseline=dict(receipt=str((MTDIR / 'receipt.json').relative_to(ROOT)), raw_sha256=prev['link']['raw_sha256'],
                      note='the link inside image 8337a01b..., which ran on the board on 2026-12-21 22:37',
                      mem_top_results_equal_on_this_link=True),
        link=dict(added_to_baseline=['vprobe.o'], wrapped=['efi_watchdog_register'], vprobe_object_sha256=sha(obj),
                  raw_sha256=hashlib.sha256(raw).hexdigest(), raw_bytes=len(raw),
                  baseline_raw_bytes=prev['link']['raw_bytes'],
                  map_sha256=hashlib.sha256(nm.encode()).hexdigest(), symbols_gained=sorted(gained), symbols_lost=[]),
        probe=dict(calls=calls, wrapper_callers=['efi_init_obj_list'], in_runtime_image=False,
                   reads=dict(pmic='tps65913@58 registers 0x20..0x27 (SMPS12 CTRL, TSTEP, FORCE, VOLTAGE; SMPS3 the same)',
                              clock_controller=['OSC_CTRL 0x050', 'PLLX_BASE 0x0e0', 'PLLX_MISC 0x0e4',
                                                'CCLKG_BURST_POLICY 0x368', 'SUPER_CCLKG_DIVIDER 0x36c',
                                                'CCLKLP_BURST_POLICY 0x370', 'CLK_OUT_ENB_U 0x018', 'RST_DEVICES_U 0x00c'],
                              flow_controller=['CLUSTER_CONTROL 0x02c'],
                              thermal_only_if_clock_on_and_out_of_reset=['0x080', '0x084', '0x1c8', '0x1cc']),
                   writes='none', hold_seconds=HOLD),
        emulation=emulate(work),
        desk4=base['desk4'],
        limits=['The PMIC and the registers are stand-ins in emulation. What the board returns is unknown until it runs.',
                'The lines go to U-Boot\'s console; that they are readable on the panel at that moment has not been tried.',
                'Start-up is 25 seconds longer in this image. It is a probe, not a firmware to keep.',
                *prev['limits']])
    files = dict(files)
    result['outputs'] = {k: hashlib.sha256(v).hexdigest() for k, v in sorted(files.items())}
    return result, files


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-ap-vprobe-', dir='/var/tmp') as tmp, \
            contextlib.redirect_stdout(sys.stderr):
        result, files = build(Path(tmp))
    text = json.dumps(result, indent=2) + '\n'
    if args.verify:
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        require(OUT.is_dir() and {p.name: p.read_bytes() for p in OUT.iterdir()} == files, 'output directory differs')
        print('OK: mem-top checks hold on this link; vprobe.o the only addition; probe emulated, reads only; raw %s' %
              result['link']['raw_sha256'][:16])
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
