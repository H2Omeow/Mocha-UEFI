#!/usr/bin/python3 -B
"""Link the desktop firmware of ../cpu-freq-1020-2 plus the code that shares the boot partition with Android, and check it.

Second version of ../boot-merge, whose image passed its four starts from RAM on 2026-12-23 and 24. New here: a shutdown of Windows
switches the tablet off, a restart of Windows starts Windows again, and Windows starts after a reset without a power cut.

What is added to that link:
  start.o  the decision after the boot loader: jump to Android's kernel, or go on (ld --wrap=save_boot_params_ret)
  menu.o   the menu with Android as the default, what a shutdown or restart of Windows asked for, and what happens
           when Windows does not start
  card.o   takes the place of the pinned sd-windows.o, as in ../boot-merge: the same object that ran there
  reset.o  takes the place of ../shutdown-reset's: ResetSystem leaves a note before the same reset

Checks added here, on the linked image:
  * ../cpu-freq-1020-2's own build and checks run on this link (its symbol allowance widened by ours). One of them cannot
    hold: ../shutdown-reset's emulation expects its own ResetSystem. It is replaced by the emulation of the new one
  * symbols differ from that image only by ours; nothing of it but ResetSystem is in the run-time image; start.c's state
    is in .data
  * ResetSystem has no call, no privileged instruction, no way out of itself, and one address in it that has to be moved
  * every function of card.o except the main loop is the pinned object's, instruction by instruction, and its data too
  * emulation of the real linked code:
      reset  as Windows reaches it, moved by the board's SetVirtualAddressMap: every type, quick and slow, with the count
             of quick restarts, the counter running over, and without the register page
      start  from _start, with the registers seen on the tablet: which way it goes, the registers at the jump, every
             device access in order, for notes, power-on patterns read on the tablet, keys, GPIO states, command
             lines, unusable trees, damaged and missing Android parts, and a firmware loaded at another address
      menu   the frame buffer equals assets.py's model pixel for pixel; each entry does its own action and nothing
             else; every device write in order; what each note leads to; the touch supply before Windows
      stop   the note and the reset after a failed start of Windows, for each kind of failure
      chain  the three together: what ResetSystem leaves in the registers goes into the next start, what that passes on
             goes into the menu, and what the menu hands to Windows goes into the next ResetSystem
  Android's real kernel is not needed here; check_android.py runs it.

  build.py               print the receipt
  build.py --write       write receipt.json and the output directory (both must not exist)
  build.py --verify      rebuild and compare with both
  build.py --emulate DIR debugging aid: emulate a kept link only; not a receipt (MOCHA_KEEP=DIR keeps one)

MOCHA_TMP names another directory for the temporary build tree (default /var/tmp; it needs several GB).

Host only. No boot image is packed here; nothing runs on a device; no card is read or written.
"""
import argparse, contextlib, hashlib, importlib.util, io, json, os, re, struct, sys, tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
FQDIR = TRIAD / 'cpu-freq-1020-2'
M1DIR = TRIAD / 'boot-merge'
OUT = ROOT / 'build/windows-triad-r7/ap-desk4-merge-2'
RECEIPT = HERE / 'receipt.json'
CARD_SOURCE = ROOT / 'build/mocha15035-storage/card.c'
CARD_OBJECT = ROOT / 'build/mocha15035-storage/objects/sd-windows.o'
READINGS = [TRIAD / n for n in ('2026-12-23-ap-desk4-hprobe-1-field.json', '2026-12-23T212938+0800-android-scratch.json',
                                '2026-12-23T213151+0800-android-scratch.json', '2026-12-23T213335+0800-android-scratch.json',
                                '2026-12-23T213654+0800-recovery-scratch.json')]
PINNED = {
    FQDIR / 'build.py': '912591a99ba95aa46f47ed4292c54856f79a957200f0affcfcc7491dd3125eef',
    FQDIR / 'cpufreq.c': '14331a584c63f884b3a258ee8e20dd5eb530190cd56310ef9f39f3e2a163ac42',
    FQDIR / 'receipt.json': '8a664eea19834428b027955c2141945d1ac100efa0dfd2dd155f28a0bbf05ce3',
    M1DIR / 'layout.py': 'fe8233465a3b5b6fc86074be285d29a51b4905715dc8a75e53acf07c22993c27',
    M1DIR / 'assets.py': '0259a77c5445aceab5ca390018c37a75f5701402910f0e109ad7848021fa7f9f',
    M1DIR / 'receipt.json': 'ea994b0dab79fc01f5d472a5bcb0b30820ddccc1a3e2bb508921a47cd8f39775',
    TRIAD / 'boot-menu/build.py': '54e5214815b9ff9e7c17bd333d563696f4d2ad41f4e8242d024a8a2f65beab2e',
    TRIAD / 'handoff-probe/build.py': 'bd610003495b8fdf799a4194a522beb4b3ed19c3da23c9f00179d524f0ded5ce',
    CARD_SOURCE: 'b2cfb68c703b07e030d0a556dcd9ad6bc122d1be732af925b17c2300ebe216fe',
    CARD_OBJECT: 'd42749576ca27bc5861a466dd99a7018a5d1c2eb9bd8be951dd03b4ab9a359b0',
    READINGS[0]: '7d62485c4ad49c4566b5c5f723f3a5feb07b2db3e3338c8e18a99c348843a51a',
    READINGS[1]: '22b81e2ee184dcb73ca34735dd72499afbb7d3261b4777d9d6ddd3743686ee55',
    READINGS[2]: '182b44348461e8c167eb4c76fa12f8e098571945403319a36e77f967f6987d6e',
    READINGS[3]: '5213fd8de48bd4eca932781c48f54a2bdf2989067eea5f697c5359c8809617df',
    READINGS[4]: 'ff2b44262b7a25ab23a8a1eee975080d9eaf2bbc8da162829d1a095cc14f62f4',
}

START_DATA = {'mocha_start_regs', 'mocha_start_android', 'mocha_start_note', 'mocha_start_why', 'mocha_start_stack',
              'mocha_start_stack_top'}
START_CODE = {'__wrap_save_boot_params_ret', 'mocha_start_decide'}
MENU_CODE = {'mocha_menu', 'mocha_menu_card', 'mocha_menu_ram', 'mocha_windows_stopped'}
OURS = START_DATA | START_CODE | MENU_CODE | {'mocha_menu_choice', 'mocha_menu_quick', 'menu_blob', 'menu_sprites'}
STATIC = {f'ms_{n}' for n in ('in_ram', 'android', 'take_note', 'volume_up', 'charger')}
STATIC |= {f'mm_{n}' for n in ('native', 'put', 'rect', 'blit', 'rrect', 'centered', 'glyph', 'glyphs', 'card', 'bar', 'digit',
                               'item', 'message', 'frame', 'reset_with', 'fb', 'stride', 'wide', 'note', 'android', 'screen',
                               'card_state', 'off', 'windows', 'touch_supply')}
STATIC |= {f'{n}.{i}' for n in ('icon', 'label', 'card_text', 'names', 'failed', 'CSWTCH') for i in range(40)}
STATIC |= {f'{n}.{s}.{i}' for n in STATIC | OURS for s in ('constprop', 'isra', 'part') for i in range(4)}

# the wrapper of the way back to start.S, instruction by instruction
ENTRY = [('sub', r'r3, pc, #8'), ('ldr', r'(?:ip|r12), \[pc, #\d+\]'), ('cmp', r'r3, (?:ip|r12)'), ('bne', r'\S+ <W\+0x5c>'),
         ('ldr', r'(?:ip|r12), \[pc, #\d+\]'), ('str', r'r1, \[(?:ip|r12)\]'), ('str', r'r2, \[(?:ip|r12), #4\]'),
         ('mrs', r'r3, (?:CPSR|cpsr)'), ('str', r'r3, \[(?:ip|r12), #8\]'), ('str', r'sp, \[(?:ip|r12), #12\]'),
         ('str', r'lr, \[(?:ip|r12), #16\]'), ('ldr', r'sp, \[pc, #\d+\]'), ('mov', r'r0, r2'), ('bl', r'\S+ <mocha_start_decide>'),
         ('ldr', r'(?:ip|r12), \[pc, #\d+\]'), ('ldr', r'r1, \[(?:ip|r12)\]'), ('ldr', r'r2, \[(?:ip|r12), #4\]'),
         ('ldr', r'sp, \[(?:ip|r12), #12\]'), ('ldr', r'lr, \[(?:ip|r12), #16\]'), ('movs', r'r3, r0'),
         ('beq', r'\S+ <save_boot_params_ret>'), ('mov', r'r0, #0'), ('bx', r'r3'),
         ('ldr', r'r4, \[pc, #\d+\]'), ('sub', r'r5, r3, (?:ip|r12)'), ('add', r'r5, r5, r4'), ('add', r'r6, r4, #8388608'),
         ('ldm', r'r5!, \{r0, r3, r7, r8, r9, sl, fp, ip\}'), ('stmia', r'r4!, \{r0, r3, r7, r8, r9, sl, fp, ip\}'),
         ('cmp', r'r4, r6'), ('bcc', r'\S+ <W\+0x6c>'), ('dsb', r'sy'), ('isb', r'sy'), ('mov', r'r0, #1'),
         ('ldr', r'pc, \[pc, #\d+\]')]

M32 = 0xffffffff
CAR, GPIO, PMC = 0x60006000, 0x6000d000, 0x7000e000
CLK, RST = CAR + 0x010, CAR + 0x004
CNF, OE, IN, MASKED_CNF = GPIO + 0x400, GPIO + 0x410, GPIO + 0x430, GPIO + 0x480
CNTRL, SCRATCH0, RST_STATUS, NOTE, NOTE_NOT = PMC + 0x400, PMC + 0x450, PMC + 0x5b4, PMC + 0xaf8, PMC + 0xafc
RTC, PAGE_USED = PMC + 0x008, 0xb00                 # the RTC's seconds are in the same page
CLOCKS_L, RTC_CLOCK = 0x88408131, 1 << 4            # the L clock word as the boot loader left it: first word of KEY,
                                                    # ../2026-12-23-ap-desk4-hprobe-1-field.json
NOTE_ANDROID, NOTE_FAILED, NOTE_OFF, NOTE_WINDOWS = 0x4d420100, 0x4d420200, 0x4d420400, 0x4d420500
QUICK_SECONDS, QUICK_LIMIT = 300, 3
COLD, WARM, SHUTDOWN, PLATFORM = 0, 1, 2, 3          # EFI_RESET_TYPE; Windows 15035 uses the first three
BY_NOTE, BY_KEY, BY_CHARGER = 1, 2, 3
MAIN_RST = 0x10
FB, AUX = 0x30000000, 0x2f000000
ANDROID, WINDOWS, RECOVERY, FASTBOOT, REBOOT, OFF, NO_SCREEN = 0, 1, 2, 3, 4, 5, 0x100
DOWN, UP, POWER = 'Volume Down', 'Volume Up', 'Power'
# as the tablet's boot loader handed over on 2026-12-23 (../handoff-probe)
R1, R2, SP0, LR0, CPSR = 0xffffffff, 0x83400000, 0x8030890c, 0x80161d1c, 0x000000d3
RAM_LO, RAM_HI = 0x80000000, 0xfd300000


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def digest(data):
    return hashlib.sha256(data).hexdigest()


for _p, _d in PINNED.items():
    if sha(_p) != _d:
        raise SystemExit(f'FAIL: pinned file changed: {_p}')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bm = load('mocha_menu_build_for_merge', TRIAD / 'boot-menu/build.py')
hp = load('mocha_probe_build_for_merge', TRIAD / 'handoff-probe/build.py')
assets = load('mocha_merge_assets', HERE / 'assets.py')
layout = load('mocha_merge_layout', M1DIR / 'layout.py')
fq, d4, fw, ab, require = bm.fq, bm.d4, bm.fw, bm.ab, bm.require
sr = fq.mt.sr                                    # ../shutdown-reset
W, H, L = assets.W, assets.H, assets.L


def together(jobs):
    """The results of independent checks, in order, worked out in several processes. The first failure is raised here."""
    import multiprocessing, queue
    ctx = multiprocessing.get_context('fork')
    turn, results = ctx.Value('i', 0), ctx.Queue()

    def work():
        while True:
            with turn.get_lock():
                i = turn.value
                turn.value += 1
            if i >= len(jobs):
                return
            try:
                results.put((i, None, jobs[i]()))
            except Exception as e:
                results.put((i, f'{type(e).__name__}: {e}', None))
    crew = [ctx.Process(target=work, daemon=True) for _ in range(max(1, min(len(jobs), 6, (os.cpu_count() or 2) - 2)))]
    for p in crew:
        p.start()
    out = {}
    try:
        while len(out) < len(jobs):
            try:
                i, error, value = results.get(timeout=1)
            except queue.Empty:
                require(any(p.is_alive() for p in crew) and not any(p.exitcode for p in crew), 'a check ended without a result')
                continue
            require(error is None, error)
            out[i] = value
    finally:
        for p in crew:
            p.terminate()
            p.join()
    return [out[i] for i in range(len(jobs))]


# ---- the objects ----

def card_source():
    """card.c with the menu in front of its main loop and mocha_windows_stopped() in place of the endless wait."""
    text = CARD_SOURCE.read_text()
    for old, new in (('#ifdef START_WINDOWS\nvoid start_windows(', '#include "merge.h"\n#ifdef START_WINDOWS\nvoid start_windows('),
                     ('\tputs("Mocha SDMMC3 external microSD\\n");\n', '\tmocha_menu();\n\tputs("Mocha SDMMC3 external microSD\\n");\n'),
                     ('\tvideo_sync_all();\n\tfor (;;)\n\t\tasm volatile("wfi");\n}\n', '\tvideo_sync_all();\n\tmocha_windows_stopped(ret);\n}\n')):
        require(text.count(old) == 1, f'card.c: {old!r}')
        text = text.replace(old, new)
    return text


def object_code(obj):
    """(function -> instructions with relocations, addresses taken out; section -> contents of the data sections)"""
    text = fw.run([d4.pfx + 'objdump', '-dr', '--no-show-raw-insn', obj])
    code, name = {}, None
    for line in text.splitlines():
        m = re.fullmatch(r'[0-9a-f]+ <(\S+)>:', line)
        if m:
            name = m[1]
            code[name] = []
        elif name and line.strip():
            line = re.sub(r'^\s*[0-9a-f]+:\s*', '', line)
            code[name].append(re.sub(r'\s+', ' ', re.sub(r'\b[0-9a-f]+ <', '<', line)).strip())
    dump = fw.run([d4.pfx + 'objdump', '-s', '-j', '.rodata', '-j', '.rodata.str1.1', '-j', '.rodata.str1.4', '-j', '.data',
                   '-j', '.bss', obj])
    return code, dump.split('\n', 3)[3]


def calls_in(code):
    return [m[1] for line in code for m in [re.search(r'R_ARM_(?:CALL|JUMP24|PC24) (\S+)', line)] if m]


def compile_objects(work):
    spr = assets.sprites()
    require(f'连续 {QUICK_LIMIT} 次' in assets.QUICK_TEXT, 'the number in the message')
    head = assets.header(spr)
    (work / 'menu_assets.h').write_text(head)
    source = work / 'card-merge.c'
    source.write_text(card_source())
    fw.compile_object('common/.main.o.cmd', HERE / 'start.c', work / 'merge-start.o', ('-I' + str(HERE), '-Werror'))
    fw.compile_object('common/.main.o.cmd', HERE / 'menu.c', work / 'merge-menu.o', ('-I' + str(HERE), '-I' + str(work), '-Werror'))
    fw.compile_object('common/.main.o.cmd', HERE / 'reset.c', work / 'merge-reset.o', ('-I' + str(HERE), '-Werror'))
    fw.compile_object('common/.main.o.cmd', source, work / 'merge-card.o', ('-DSTART_WINDOWS', '-I' + str(HERE)))
    fw.compile_object('common/.main.o.cmd', CARD_SOURCE, work / 'card-control.o', ('-DSTART_WINDOWS',))
    require(sha(work / 'card-control.o') == PINNED[CARD_OBJECT], 'card.c does not give the pinned object any more')
    (old, old_data), (new, new_data) = object_code(CARD_OBJECT), object_code(work / 'merge-card.o')
    loop = '__wrap_main_loop'
    require(set(old) == set(new) and loop in old, 'functions of card.o')
    changed = sorted(f for f in old if old[f] != new[f])
    require(changed == [loop] and old_data == new_data, f'card.o differs in {changed}, data {old_data == new_data}')
    a, b = calls_in(old[loop]), calls_in(new[loop])            # in the order of the code, not of time
    end = b.index('mocha_windows_stopped') if 'mocha_windows_stopped' in b else 0
    require(b[0] == 'mocha_menu' and b[1:end] + b[end + 1:] == a and b[end - 2:end] == ['printf', 'video_sync_all'] and
            'wfi' in old[loop] and 'wfi' not in new[loop], f'calls of the main loop: {b}')
    ran = json.loads((M1DIR / 'receipt.json').read_text())['card']
    require(sha(work / 'merge-card.o') == ran['object_sha256'], 'card.o is not the object of ../boot-merge')
    facts = dict(source=str(CARD_SOURCE.relative_to(ROOT)), unchanged_source_gives_pinned_object=True, same_object_as_boot_merge=True,
                 pinned_object_sha256=PINNED[CARD_OBJECT], source_sha256=digest(source.read_bytes()),
                 object_sha256=sha(work / 'merge-card.o'), functions_identical=sorted(set(old) - {loop}), data_identical=True,
                 main_loop='the same calls in the same places; mocha_menu added at its start, mocha_windows_stopped in place of the wait at its end',
                 main_loop_calls=b)
    return spr, head, {n: work / f'merge-{n}.o' for n in ('start', 'menu', 'card', 'reset')}, facts


def with_ours(inputs, extra_wrap, objs):
    inputs = list(inputs)
    pinned_reset = [x for x in inputs if Path(x).name == 'reset.o']
    require(inputs.count(str(CARD_OBJECT)) == 1 and len(pinned_reset) == 1, 'the pinned card and reset objects in the link')
    inputs[inputs.index(str(CARD_OBJECT))] = str(objs['card'])
    inputs[inputs.index(pinned_reset[0])] = str(objs['reset'])
    return [*inputs[:-2], str(objs['start']), str(objs['menu']), *inputs[-2:]], (*extra_wrap, 'save_boot_params_ret')


# ---- emulation: the decision after the boot loader ----

def zimage(size=0x9c00):
    """Something with the header of a zImage; its code is never run here."""
    body = bytearray((i * 0x9e3779b1 >> 13) & 0xff for i in range(size))
    struct.pack_into('<3I', body, 0x24, layout.ZIMAGE_MAGIC, 0, size)
    return bytes(body)


def start_case(work, own_tree):
    """(one start on the linked code as a function, what it works with)"""
    from unicorn import (Uc, UcError, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE)
    from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                                   UC_ARM_REG_R3, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_A15)
    import handoff_check as hc
    symbols = hc.board.syms(work / 'firmware.elf')
    s = {k: v[0] for k, v in symbols.items()}
    firmware = (work / 'firmware.bin').read_bytes()
    require(s['_start'] == layout.FIRMWARE_AT and s['_end'] == s['_start'] + len(firmware), 'firmware bounds')
    kernel = zimage()
    good, kernel_at = layout.kernel_section(firmware, own_tree, kernel)
    page = kernel_at - layout.ALIGN
    args = (b'tegraid=40.1.1.0.0 vmalloc=256M androidboot.serialno=XXXXXXXX console=none androidboot.mode=@ '
            b'lp0_vec=2064@0xf46ff000 vpr_resize androidboot.selinux=permissive buildvariant=userdebug')
    initrd = (layout.RAMDISK_AT, layout.RAMDISK_AT + 0x1f261f)

    def tree(mode=b'normal', text=None):
        text = args.replace(b'@', mode) if text is None else text
        return hp.small_tree(text + b'\0', initrd)

    def case(name, want, after=None, section=good, ram=None, note=None, held=(), clk=0x80000130, rst=0x200, cnf=0, oe=0, r2=R2, at=None,
            blocked=False, r0=0):
        """want: (goes to 'menu' or 'android', why, the note handed on). held: bits of port Q that are pressed."""
        at = layout.FIRMWARE_AT if at is None else at
        note = note if note is not None else readings()[1]
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
        uc.mem_map(RAM_LO, 0x6000000)
        uc.mem_write(at, section)
        for a, d in ({R2: tree()} if ram is None else ram).items():
            if not RAM_LO <= a < RAM_LO + 0x6000000:
                uc.mem_map(a & ~0xfff, (len(d) + (a & 0xfff) + 0xfff) & ~0xfff)
            uc.mem_write(a, d)
        lo, hi = s['mocha_start_stack'], s['mocha_start_stack_top']
        off = at - layout.FIRMWARE_AT
        uc.mem_write(lo + off, b'\xa5' * (hi - lo))
        reg = {CLK: clk, RST: rst, CNF: cnf, OE: oe, NOTE: note[0], NOTE_NOT: note[1]}
        ops, stray, count = [], [], [0, 0]

        def read(_, offset, size, base):
            a = base + offset
            require(size == 4 and not a & 3, f'{name}: device read of {size} at {a:#x}')
            if a == IN:                          # a pin that is not in GPIO mode reads 0, as seen on the tablet
                v = sum(1 << b for b in range(8) if reg[CNF] >> b & 1 and b not in held)
            else:
                require(a in reg, f'{name}: read of {a:#x}')
                v = reg[a]
            ops.append(('r', a, v))
            return v

        def write(_, offset, size, value, base):
            a = base + offset
            require(size == 4 and not a & 3, f'{name}: device write of {size} at {a:#x}')
            ops.append(('w', a, value))
            if a == MASKED_CNF:
                m = value >> 8 & 0xff
                reg[CNF] = reg[CNF] & ~m | value & m
            elif a in (NOTE, NOTE_NOT):
                if not blocked:
                    reg[a] = value
            else:
                require(False, f'{name}: write to {a:#x}')
        for base in (CAR, GPIO, PMC):
            uc.mmio_map(base, 0x1000, read, base, write, base)
        state = [(s[n], s[n] + symbols[n][2]) for n in ('mocha_start_regs', 'mocha_start_android', 'mocha_start_note', 'mocha_start_why')]
        may = [*state, (lo, hi), (s['from_spl'], s['from_spl'] + 1)]
        if off:
            may.append((layout.FIRMWARE_AT, layout.FIRMWARE_AT + layout.MOVE))
        bss = (s['__bss_start'], s['__bss_end'])
        seen_ram = []

        def access(_, op, a, size, value, __):
            if RAM_LO <= a < RAM_HI:
                count[1] += 1
                if a & (size - 1) and size in (2, 4):
                    stray.append(('unaligned', hex(a)))
                if op == UC_MEM_WRITE and not any(x <= a and a + size <= y for x, y in may):
                    stray.append(('write', hex(a)))
                if bss[0] <= a < bss[1] and not off:
                    stray.append(('bss', hex(a)))
                if a >= layout.FIRMWARE_AT + layout.MOVE and not off:
                    seen_ram.append(a)
        uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access)
        target = layout.FIRMWARE_AT + kernel_at
        reached = []

        def stop(_, a, *__):
            reached.append(a)
            uc.emu_stop()
        for a in (s['save_boot_params_ret'], target):
            uc.hook_add(UC_HOOK_CODE, stop, begin=a, end=a)
        steps = uc.hook_add(UC_HOOK_CODE, lambda *_: count.__setitem__(0, count[0] + 1)) if not off else None
        uc.reg_write(UC_ARM_REG_CPSR, CPSR)
        for r, v in ((UC_ARM_REG_R0, r0), (UC_ARM_REG_R1, R1), (UC_ARM_REG_R2, r2), (UC_ARM_REG_R3, 0x33333333),
                     (UC_ARM_REG_SP, SP0), (UC_ARM_REG_LR, LR0)):
            uc.reg_write(r, v)
        try:
            uc.emu_start(at, 0, count=20_000_000)
        except UcError as e:
            require(False, f'{name}: {e} at {uc.reg_read(UC_ARM_REG_PC):#x}')
        require(len(reached) == 1 and not stray, f'{name}: reached {[hex(x) for x in reached]}, stray {stray[:8]}')
        goes = 'android' if reached[0] == target else 'menu'
        word = {n: struct.unpack('<I', uc.mem_read(s[n], 4))[0] for n in ('mocha_start_android', 'mocha_start_note', 'mocha_start_why')}
        got = (goes, word['mocha_start_why'], word['mocha_start_note'])
        require(got == want, f'{name}: {got[0]} {got[1]} {got[2]:#x}, wanted {want[0]} {want[1]} {want[2]:#x}')
        require([uc.reg_read(r) for r in (UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP, UC_ARM_REG_LR)] == [R1, r2, SP0, LR0] and
                uc.reg_read(UC_ARM_REG_CPSR) & 0x1ff == CPSR and (goes == 'menu' or uc.reg_read(UC_ARM_REG_R0) == 0),
                f'{name}: registers at the jump')
        kept = struct.unpack('<5I', uc.mem_read(s['mocha_start_regs'], 20))
        require((kept[0], kept[1], kept[2] & 0x1ff, kept[3], kept[4]) == (R1, r2, CPSR, SP0, LR0), f'{name}: registers kept')
        if section is good:
            require(word['mocha_start_android'] == target, f'{name}: Android not found')
        require(all(r2 <= a < r2 + 0x200000 for a in seen_ram), f'{name}: RAM looked at outside the tree')

        # the device accesses, from the rules in start.c's head comment
        valid = note[1] == ~note[0] & M32 and (note[0] in (NOTE_ANDROID, NOTE_OFF) or note[0] & 0xffffff00 in (NOTE_FAILED, NOTE_WINDOWS))
        plan = [('r', NOTE), ('r', NOTE_NOT)]
        if valid:
            plan += [('w', NOTE, 0), ('w', NOTE_NOT, 0), ('r', NOTE_NOT)]
        if not (valid and note[0] == NOTE_ANDROID):
            plan.append(('r', CLK))
            if clk & 0x100:
                plan.append(('r', RST))
                if not rst & 0x100:
                    plan.append(('r', OE))
                    if not oe & 0x40:
                        plan += [('r', CNF), ('w', MASKED_CNF, 0x4040), *[('r', IN)] * 128, ('w', MASKED_CNF, 0x4000 | cnf & 0x40)]
        require([o[:2] if o[0] == 'r' else o for o in ops] == plan, f'{name}: device accesses {ops[:12]}')
        require(reg[CNF] == cnf and (blocked or not valid or (reg[NOTE], reg[NOTE_NOT]) == (0, 0)), f'{name}: registers left behind')
        stack = bytes(uc.mem_read(lo, hi - lo))
        used = len(stack.lstrip(b'\xa5'))
        if after:
            after(uc)
        return dict(goes_to=goes, why=['', 'note', 'volume up', 'charger'][got[1]] or None, handed_on=hex(got[2]) if got[2] else None,
                    android_found=bool(word['mocha_start_android']), stack_bytes_used=used,
                    device_writes=[[hex(o[1]), hex(o[2])] for o in ops if o[0] == 'w'],
                    instructions=count[0] if not off else None, ram_accesses=count[1] if not off else None)
    return case, argparse.Namespace(s=s, symbols=symbols, firmware=firmware, good=good, kernel_at=kernel_at, page=page, initrd=initrd, tree=tree)


def words(note):
    return note, ~note & M32


def emulate_start(work, own_tree):
    case, c = start_case(work, own_tree)
    s, symbols, firmware, good, kernel_at, page, initrd, tree = (
        c.s, c.symbols, c.firmware, c.good, c.kernel_at, c.page, c.initrd, c.tree)
    jobs, names = [], []

    def run(name, want, **kw):
        names.append(name)
        jobs.append(lambda: case(name, want, **kw))

    menu = ('menu', 0, 0)
    run('nothing asked for', menu)
    for i, pair in enumerate(readings()):
        run(f'power-on pattern {i + 1} of {len(readings())} read on the tablet', menu, note=pair)
    run('note: Android', ('android', BY_NOTE, 0), note=words(NOTE_ANDROID))
    run('note: Android, volume up held too', ('android', BY_NOTE, 0), note=(NOTE_ANDROID, ~NOTE_ANDROID & M32), held=(6,))
    for reason in (1, 2, 3, 4):
        word = NOTE_FAILED | reason
        run(f'note: Windows failed, reason {reason}', ('menu', 0, word), note=words(word))
    word, charger = NOTE_FAILED | 2, {R2: tree(b'charger')}
    run('note: Windows failed, volume up held', ('android', BY_KEY, word), note=words(word), held=(6,))
    run('note: Windows failed, switched on by a charger', ('android', BY_CHARGER, word), note=words(word), ram=charger)
    for label, word in (('Windows was shut down', NOTE_OFF), *((f'Windows was restarted, {n} quick restarts', NOTE_WINDOWS | n) for n in (0, 1, 2, 3, 255))):
        run('note: ' + label, ('menu', 0, word), note=words(word))
        run(f'note: {label}, volume up held', ('android', BY_KEY, word), note=words(word), held=(6,))
        run(f'note: {label}, on a charger', ('menu', 0, word), note=words(word), ram=charger)
        run(f'note: {label}, one bit wrong', menu, note=(word, ~word & M32 ^ 1))
        run(f'note: {label}, cannot be cleared', ('menu', 0, word), note=words(word), blocked=True)
        run(f'note: {label}, no Android part in the image', ('menu', 0, word), note=words(word), section=firmware + own_tree)
    for label, pair in (('second word missing', (NOTE_ANDROID, 0)), ('first word missing', (0, ~NOTE_ANDROID & M32)),
                         ('one bit wrong', (NOTE_ANDROID, ~NOTE_ANDROID & M32 ^ 0x10000)), ('both zero', (0, 0)),
                         ('both ones', (M32, M32)), ('complement of something else', (0x12345678, ~0x12345678 & M32)),
                         *((f'unknown kind {k:#x}', words(k)) for k in (0x4d420000, 0x4d420300, 0x4d420600, 0x4d430400, 0x4d420400 << 1)),
                         ('Android with a number', words(NOTE_ANDROID | 1)), ('shut down with a number', words(NOTE_OFF | 1))):
        run('not a note: ' + label, menu, note=pair)
    run('note that cannot be cleared', ('android', BY_NOTE, 0), note=(NOTE_ANDROID, ~NOTE_ANDROID & M32), blocked=True)
    run('volume up held', ('android', BY_KEY, 0), held=(6,))
    run('volume down and power held', menu, held=(0, 7))
    run('volume up held, port already in GPIO mode', ('android', BY_KEY, 0), held=(6,), cnf=0xc1)
    run('nothing held, port already in GPIO mode', menu, cnf=0xc1)
    run('volume up held, GPIO clock off', menu, held=(6,), clk=0x80000030)
    run('volume up held, GPIO in reset', menu, held=(6,), rst=0x300)
    run('volume up pin driven', menu, held=(6,), oe=0x40)
    run('switched on by a charger', ('android', BY_CHARGER, 0), ram={R2: tree(b'charger')})
    for label, text, hit in (('charger at the start', b'androidboot.mode=charger quiet', True), ('charger at the end', b'a=b androidboot.mode=charger', True),
                             ('charger alone', b'androidboot.mode=charger', True), ('longer word', b'androidboot.mode=chargers a=b', False),
                             ('another prefix', b'x.androidboot.mode=charger a=b', False), ('cut word', b'a=b androidboot.mode=charge', False),
                             ('empty', b'', False)):
        run('command line: ' + label, ('android', BY_CHARGER, 0) if hit else menu, ram={R2: tree(text=text)})
    run('tree without /chosen', menu, ram={R2: hp.small_tree(chosen=False)})
    run('tree without a command line', menu, ram={R2: hp.small_tree(None, initrd)})
    broken = bytearray(tree(b'charger'))
    broken[4:8] = struct.pack('>I', 0x7fffffff)
    for label, r2, ram in (('zero', 0, {}), ('below RAM', 0x100, {}), ('at the end of RAM', RAM_HI, {}), ('all ones', M32, {}),
                           ('unaligned', R2 + 2, {R2: tree(b'charger')}), ('at something else', R2, {R2: bytes(range(1, 65))}),
                           ('at a tree with a bad size', R2, {R2: bytes(broken)})):
        run('r2 ' + label, menu, r2=r2, ram=ram)

    def damaged(offset, data):
        x = bytearray(good)
        x[offset:offset + len(data)] = data
        return bytes(x)
    numbers = struct.unpack_from('<4I', good, page + 16)

    def numbered(kernel_offset, size, end):
        return damaged(page + 16, struct.pack('<4I', kernel_offset, size, end, ~(kernel_offset + size + end) & M32))
    lost = {'no Android part in the image': firmware + own_tree, 'firmware without its tree': firmware,
            'mark damaged': damaged(page, b'X'), 'numbers damaged': damaged(page + 20, b'\1'),
            'end missing: not all of it was loaded': good[:-0x800], 'kernel without its magic': damaged(kernel_at + 0x24, bytes(4)),
            'kernel that does not run anywhere': damaged(kernel_at + 0x28, b'\0\x80\0\x80'), 'kernel of another size': damaged(kernel_at + 0x2c, b'\1'),
            'kernel offset unaligned': numbered(numbers[0] + 2, *numbers[1:3]), 'kernel offset in the numbers': numbered(16, *numbers[1:3]),
            'kernel larger than the part': numbered(numbers[0], numbers[2] + 0x1000, numbers[2]), 'part too large': numbered(numbers[0], numbers[1], 0x1000010)}
    for label, section in lost.items():
        for how, kw in (('note', dict(note=(NOTE_ANDROID, ~NOTE_ANDROID & M32))), ('volume up', dict(held=(6,)))):
            run(f'{label}; {how}', ('menu', BY_NOTE if how == 'note' else BY_KEY, 0), section=section, **kw)

    def moved(uc):
        now = bytearray(uc.mem_read(layout.FIRMWARE_AT, len(good)))
        for n in ('mocha_start_regs', 'mocha_start_android', 'mocha_start_note', 'mocha_start_why', 'mocha_start_stack', 'from_spl'):
            a, size = s[n] - layout.FIRMWARE_AT, symbols[n][2] or 2048
            now[a:a + size] = good[a:a + size]
        require(bytes(now) == good, 'loaded elsewhere: the copy differs')
        require(uc.mem_read(s['from_spl'], 1) == b'\1', 'loaded elsewhere: from_spl')
    for at in (0x80008000, 0x84000000):
        for label, want, kw in (('menu', menu, {}), ('Android', ('android', BY_NOTE, 0), dict(note=words(NOTE_ANDROID))),
                                ('Windows was restarted', ('menu', 0, NOTE_WINDOWS), dict(note=words(NOTE_WINDOWS)))):
            run(f'loaded at {at:#x} instead: {label}', want, at=at, after=moved, **kw)
    require(len(set(names)) == len(names), 'two cases with one name')
    out = dict(zip(names, together(jobs)))
    require(not any(out[f'{label}; {how}']['android_found'] for label in lost for how in ('note', 'volume up')), 'damaged Android part accepted')
    deepest = max(c.pop('stack_bytes_used') for c in out.values())
    require(deepest <= 1024, f'stack: {deepest} of 2048 bytes used')
    return dict(cases=out, stack_bytes_used=deepest, stack_bytes=2048, kernel_section=dict(
        firmware_bytes=len(firmware), own_tree_bytes=len(own_tree), android_page=hex(layout.FIRMWARE_AT + page),
        android_kernel=hex(layout.FIRMWARE_AT + kernel_at)))


_readings = []


def readings():
    """SCRATCH118 and 119 as read on the tablet: four power-on patterns and one after a reset."""
    if not _readings:
        for p in READINGS:
            d = json.loads(p.read_text())
            words = d.get('scratch') or d['decoded']['scratch']
            _readings.append((int(words['118'], 16), int(words['119'], 16)))
        require(len(set(_readings)) >= 4 and all(a != ~b & M32 for a, b in _readings), 'readings')
    return _readings


# ---- emulation: the menu, and a failed start of Windows ----

def pmic_uclass(work):
    """The number of UCLASS_PMIC, from the compiler that builds the firmware."""
    (work / 'uclass.c').write_text('#include <config.h>\n#include <dm.h>\n'
                                   'const unsigned int mm_uclass __attribute__((section(".mmoffs"), used)) = UCLASS_PMIC;\n')
    fw.compile_object('common/.main.o.cmd', work / 'uclass.c', work / 'uclass.o')
    fw.run([d4.pfx + 'objcopy', '-O', 'binary', '-j', '.mmoffs', work / 'uclass.o', work / 'uclass.bin'])
    return struct.unpack('<I', (work / 'uclass.bin').read_bytes())[0]


def menu_run(work, lay):
    """One run of the linked menu, or of mocha_windows_stopped, as a function."""
    import handoff_check as hc
    from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE, UcError
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_SP
    board = hc.board
    symbols = board.syms(work / 'firmware.elf')
    image = (work / 'firmware.bin').read_bytes()

    def run(name, entry='mocha_menu', args=(), keys=(), bpp=32, video=0, size=(W, H), chip=0x40, ram=200, card=1, off_works=False,
            keep=(), scratch=0xc0000102, limit_ms=60000, android=0x80b60000, passed=0, note_works=True, status=0, ldo3=0):
        """keys: (key, from_ms, to_ms) held intervals. card: a value or a function of the time in ms. passed: the note
        start.c hands on. status: PMC_RST_STATUS. ldo3: its control register, or 'gone' (no PMIC), 'no answer', 'stays on'.
        keep: sync numbers (from 1) whose frame is kept."""
        vm = board.Replay(image, symbols)
        s, uc = vm.s, vm.uc
        for v in ('mocha_menu_choice', 'mm_fb', 'mm_stride', 'mm_wide'):
            if v in s:
                vm.put(s[v], 0)
        vm.put(s['mocha_start_android'], android)
        vm.put(s['mocha_start_note'], passed)
        vm.put(s['mocha_menu_quick'], 0x5a5a5a5a)
        step = bpp // 8
        uc.mem_map(FB, W * H * 4)
        uc.mem_map(AUX, 0x1000)
        uc.mem_map(PMC, 0x1000)
        uc.mem_map(0x70000000, 0x1000)
        vm.put(SCRATCH0, scratch)
        vm.put(CNTRL, 0x00030a00)
        vm.put(RST_STATUS, status)
        vm.put(NOTE, 0x11111111)
        vm.put(NOTE_NOT, 0x22222222)
        vm.put(0x70000804, 0x00110000 | chip << 8 | 0x11)
        priv, vid = AUX + 0x100, AUX + 0x40
        uc.mem_write(priv + lay['xsize'], struct.pack('<H', size[0]))
        uc.mem_write(priv + lay['ysize'], struct.pack('<H', size[1]))
        vm.put(priv + lay['bpix'], {8: lay['bpp8'], 16: lay['bpp16'], 32: lay['bpp32']}[bpp])
        vm.put(priv + lay['fb'], FB)
        vm.put(priv + lay['line_length'], W * step)
        handles = {DOWN: AUX + 0x200, UP: AUX + 0x210, POWER: AUX + 0x220}
        seen = dict(us=0, sync=0, frames={}, writes=[], reads=[], off=0, labels=[], stopped=None, delays=[], card_calls=0, pmic=[])
        chip_at, rail = AUX + 0x300, dict(ctrl=0x11 if ldo3 == 'stays on' else ldo3, off_at=None)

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
            if us == 1000000:
                seen['delays'].append(us)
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

        def card_now(*_):
            seen['card_calls'] += 1
            return card(seen['us'] // 1000) if callable(card) else card

        def pmic(uclass, path, out, *_):
            require(uclass == lay['uclass_pmic'] and bytes(uc.mem_read(path, 32)).split(b'\0')[0] == b'/i2c@7000d000/tps65913@58', 'PMIC asked for')
            seen['pmic'].append('device')
            if ldo3 == 'gone':
                return -19 & M32
            vm.put(out, chip_at)
            return 0

        def pmic_read(dev, register, *_):
            require((dev, register) == (chip_at, 0x54), f'{name}: PMIC read of {register:#x}')
            if ldo3 == 'no answer':
                seen['pmic'].append('read: no answer')
                return -121 & M32
            if rail['off_at'] is not None and seen['us'] >= rail['off_at'] and ldo3 != 'stays on':
                rail['ctrl'] &= ~0x10                # the status bit follows the switch a little later
            seen['pmic'].append(f'read {rail["ctrl"]:#x}')
            return rail['ctrl']

        def pmic_write(dev, register, value, *_):
            require((dev, register) == (chip_at, 0x54), f'{name}: PMIC write to {register:#x}')
            seen['pmic'].append(f'write {value:#x} at {seen["us"]} us')
            rail.update(ctrl=value, off_at=seen['us'] + 15000)
            return 0

        def pmc(uc_, op, addr, sz, value, _):
            require(sz == 4, f'{name}: {sz} bytes at {addr:#x}')
            if op != UC_MEM_WRITE:
                require(addr in (SCRATCH0, CNTRL, NOTE, NOTE_NOT, RST_STATUS), f'{name}: read of {addr:#x}')
                seen['reads'].append(addr)
                return
            require(addr in (SCRATCH0, CNTRL, NOTE, NOTE_NOT), f'{name}: write to {addr:#x}')
            seen['writes'].append((addr, value & M32))
            if addr == CNTRL and value & MAIN_RST:
                seen['stopped'] = 'reset'
                uc.emu_stop()

        def unblock(uc_, op, addr, sz, value, _):    # a blocked register keeps what it had
            vm.put(NOTE, 0x11111111)
            vm.put(NOTE_NOT, 0x22222222)
        if entry == 'mocha_menu':
            for sym, fn in (('uclass_first_device_err', first_video), ('dev_get_uclass_priv', get_priv),
                            ('button_get_by_label', by_label), ('button_get_state', held), ('sysreset_walk', power_off),
                            ('get_timer', lambda base, *_: seen['us'] // 1000 - base),
                            ('mocha_menu_card', card_now), ('mocha_menu_ram', lambda *_: ram), ('uclass_get_device_by_of_path', pmic),
                            ('pmic_reg_read', pmic_read), ('pmic_reg_write', pmic_write)):
                vm.intercept(sym, fn)
        vm.intercept('udelay', delay)
        vm.intercept('video_sync_all', sync)
        uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, pmc, begin=PMC, end=PMC + 0xfff)
        uc.hook_add(UC_HOOK_MEM_WRITE, lambda u, op, a, *_: require(False, f'{name}: write to {a:#x}'), begin=0x40000000, end=PMC - 1)
        uc.hook_add(UC_HOOK_MEM_WRITE, lambda u, op, a, *_: require(False, f'{name}: write to {a:#x}'), begin=PMC + 0x1000, end=0x7fffffff)
        if not note_works:
            uc.hook_add(UC_HOOK_MEM_READ, unblock, begin=NOTE, end=NOTE_NOT + 3)
        for r, v in zip(board.REGS, args):
            uc.reg_write(r, v & M32)
        uc.reg_write(UC_ARM_REG_SP, board.SCRATCH + 0xf000)
        uc.reg_write(UC_ARM_REG_LR, board.RETURN)
        try:
            uc.emu_start(s[entry], board.RETURN, timeout=300_000_000)    # microseconds; counting instructions is slow
        except UcError as e:
            require(False, f'{name}: {e}')
        if not seen['stopped']:
            require(uc.reg_read(board.UC_ARM_REG_PC) == board.RETURN, name + ': did not return')
            seen['stopped'] = 'returned'
        return dict(seen, choice=vm.get(s['mocha_menu_choice']), quick=vm.get(s['mocha_menu_quick']), fb=bytes(uc.mem_read(FB, W * H * step)))
    return run


UNSET = 0x5a5a5a5a


def emulate_menu(work, lay, spr):
    from PIL import Image
    run = menu_run(work, lay)

    def same(frame, model, bpp, name):
        want = model.tobytes('raw', 'BGRX') if bpp == 32 else bm.to565(model)
        if frame != want:
            step = len(want) // (W * H)
            bad = [i // step for i in range(0, len(want), step) if frame[i:i + step] != want[i:i + step]]
            xs, ys = [i % W for i in bad], [i // W for i in bad]
            require(False, f'{name}: the frame buffer differs from the model in {len(bad)} pixels, '
                           f'x {min(xs)}..{max(xs)}, y {min(ys)}..{max(ys)}')

    def model(**kw):
        return assets.Model(spr).screen(**kw)

    def png(pngs, key, frame):
        buf = io.BytesIO()
        Image.frombuffer('RGB', (W, H), frame, 'raw', 'BGRX', 0, 1).save(buf, 'PNG')
        pngs[key] = buf.getvalue()

    def press(key, at):
        return (key, at, at + 60)

    def summary(r, **extra):
        require((r['quick'] == UNSET) == (r['choice'] != WINDOWS) and (r['choice'] == WINDOWS or not r['pmic']),
                f'handed to Windows: {r["quick"]:#x} {r["pmic"]}')
        return dict(ended=r['stopped'], choice=r['choice'], syncs=r['sync'], ended_ms=r['us'] // 1000,
                    writes=[[hex(a), hex(v)] for a, v in r['writes']], power_off_calls=r['off'],
                    **(dict(quick_restarts_handed_on=r['quick'], pmic=r['pmic']) if r['choice'] == WINDOWS else {}), **extra)

    def reset(mode=0, scratch=0xc0000102):
        return [(SCRATCH0, scratch & ~0xc0000002 & M32 | mode), (CNTRL, 0x00030a10)]
    to_android = [(NOTE, NOTE_ANDROID), (NOTE_NOT, ~NOTE_ANDROID & M32), *reset()]
    parts = []
    black = bytes(W * H * 4)

    # 1 no key: counts down, leaves the note, resets. Frames: the first, and the one at 2.0 s.
    @parts.append
    def _(out, stop, pngs):
        r = run('countdown', keep=(1, 21))
        require(r['stopped'] == 'reset' and r['choice'] == ANDROID and r['writes'] == to_android and not r['off'] and
                5000 <= r['us'] // 1000 <= 5020 and r['sync'] == 50 and sorted(r['labels']) == sorted((DOWN, UP, POWER)),
                f'countdown: {summary(r)}')
        require(r['frames'][21][0] == 2000, 'countdown: frame time')
        same(r['frames'][1][1], model(sel=0, secs=5), 32, 'first frame')
        same(r['frames'][21][1], model(sel=0, secs=3, bar=L['BAR_W'] - 2000 * L['BAR_W'] // 5000), 32, 'frame at 2.0 s')
        png(pngs, 'screen-countdown.png', r['frames'][21][1])
        out['no key'] = summary(r, frames_equal_model=['first', 'at 2.0 s'])

    # 2 the first key stops the countdown only; power then starts Android
    @parts.append
    def _(out, stop, pngs):
        r = run('android', keys=(press(DOWN, 1000), press(POWER, 2000)), keep=(11,))
        require(r['stopped'] == 'reset' and r['choice'] == ANDROID and r['writes'] == to_android and r['us'] // 1000 < 2100,
                f'android: {summary(r)}')
        same(r['frames'][11][1], model(sel=0, secs=0, msg='MSG_STOP'), 32, 'stopped frame')
        png(pngs, 'screen-stopped.png', r['frames'][11][1])
        out['a key stops the countdown, power: Android'] = summary(r, frames_equal_model=['stopped'])

    # 3 Windows: returns, nothing written, screen black
    @parts.append
    def _(out, stop, pngs):
        keys = (press(POWER, 1000), press(DOWN, 2000), press(POWER, 3000))
        r = run('windows', keys=keys, keep=(12,))
        require(r['stopped'] == 'returned' and r['choice'] == WINDOWS and not r['writes'] and not r['off'] and r['fb'] == black and
                r['quick'] == 0 and not r['pmic'], f'windows: {summary(r)}')
        same(r['frames'][12][1], model(sel=1, secs=0), 32, 'Windows frame')
        png(pngs, 'screen-windows.png', r['frames'][12][1])
        out['down, power: Windows'] = summary(r, frames_equal_model=['Windows selected'])
        r = run('windows, card unknown', keys=keys, card=2)
        require(r['stopped'] == 'returned' and r['choice'] == WINDOWS and not r['writes'], f'card unknown: {summary(r)}')
        out['Windows, card state unknown'] = summary(r)

    # 4 no card: a red line, the menu stays; the card is put in, the status row follows, Windows starts
    @parts.append
    def _(out, stop, pngs):
        keys = (press(POWER, 1000), press(DOWN, 2000), press(POWER, 3000), press(POWER, 6000))
        r = run('no card', keys=keys, card=lambda ms: int(ms >= 5000), keep=(13, 14))
        require(r['stopped'] == 'returned' and r['choice'] == WINDOWS and not r['writes'] and 6000 <= r['us'] // 1000 < 6100,
                f'no card: {summary(r)}')
        same(r['frames'][13][1], model(sel=1, secs=0, card=0, msg='MSG_NOCARD'), 32, 'no card frame')
        same(r['frames'][14][1], model(sel=1, secs=0, card=1, msg='MSG_NOCARD'), 32, 'card put in frame')
        require(5000 <= r['frames'][14][0] <= 5500, 'time until the status row follows')
        png(pngs, 'screen-no-card.png', r['frames'][13][1])
        out['Windows with no card, card put in, Windows again'] = summary(r, frames_equal_model=['no card', 'card put in'])

    # 5..7 the other reset entries leave no note
    for args in (('recovery', 2, RECOVERY, 0x80000000), ('fastboot', 3, FASTBOOT, 0x40000000), ('reboot', 4, REBOOT, 0)):
        @parts.append
        def _(out, stop, pngs, args=args):
            label, downs, choice, mode = args
            sel = [press(UP, 500)] + [press(DOWN, 1000 + 300 * i) for i in range(downs)] + [press(POWER, 4000)]
            r = run(label, keys=tuple(sel))
            require(r['stopped'] == 'reset' and r['choice'] == choice and not r['off'] and r['writes'] == reset(mode), f'{label}: {summary(r)}')
            out[label] = summary(r)

    # 8 power off: reached with volume up (wraps); if the call returns, a red line; down wraps to Android
    @parts.append
    def _(out, stop, pngs):
        keys = (press(DOWN, 500), press(UP, 1000), press(POWER, 2000), press(DOWN, 3000), press(POWER, 4000))
        r = run('off fails', keys=keys, card=0, keep=(7, 8, 9))
        require(r['stopped'] == 'reset' and r['choice'] == ANDROID and r['off'] == 1 and r['writes'] == to_android, f'off fails: {summary(r)}')
        same(r['frames'][7][1], model(sel=5, secs=0, card=0), 32, 'off selected')
        same(r['frames'][8][1], model(sel=5, secs=0, msg='MSG_OFFFAIL', card=0), 32, 'off failed')
        same(r['frames'][9][1], model(sel=0, secs=0, card=0), 32, 'back on Android')
        out['up wraps to power off, the call returns, down wraps to Android, power'] = summary(
            r, frames_equal_model=['power off selected', 'failure line', 'Android selected'])
        r = run('off works', keys=keys[:3], off_works=True)
        require(r['stopped'] == 'power off' and r['choice'] == OFF and r['off'] == 1 and not r['writes'], f'off: {summary(r)}')
        out['power off'] = summary(r)

    # 9 keys held from the start do nothing
    @parts.append
    def _(out, stop, pngs):
        r = run('held', keys=((POWER, 0, 99999), (DOWN, 0, 99999)))
        require(r['stopped'] == 'reset' and r['writes'] == to_android and 5000 <= r['us'] // 1000 <= 5020, f'held: {summary(r)}')
        out['power and volume down held from the start'] = summary(r)

    # 10 left alone after a key: counts down again, from the highlight where it was
    @parts.append
    def _(out, stop, pngs):
        r = run('left alone', keys=(press(DOWN, 1000), press(DOWN, 2000), press(DOWN, 2300)), keep=(14,), limit_ms=200000)
        require(r['stopped'] == 'reset' and r['choice'] == ANDROID and r['writes'] == to_android and
                (2300 + assets.IDLE * 1000 + 5000) <= r['us'] // 1000 <= (2320 + assets.IDLE * 1000 + 5020), f'left alone: {summary(r)}')
        same(r['frames'][14][1], model(sel=0, secs=5), 32, 'counting again')
        out[f'left alone for {assets.IDLE} s with recovery selected'] = summary(r, frames_equal_model=['counting again'])

    # 11 the note cannot be left: told in red, no reset; tried again only after the idle time
    @parts.append
    def _(out, stop, pngs):
        r = run('note blocked', note_works=False, limit_ms=8000, keep=(51,))
        require(r['stopped'] == 'time limit' and r['writes'] == to_android[:2], f'note blocked: {summary(r)}')
        same(r['frames'][51][1], model(sel=0, secs=0, msg='MSG_NOTE'), 32, 'note blocked frame')
        png(pngs, 'screen-note-failed.png', r['frames'][51][1])
        out['the note cannot be left'] = summary(r, frames_equal_model=['red line'])
        r = run('note blocked, power', note_works=False, limit_ms=4000, keys=(press(UP, 1000), press(POWER, 2000)), keep=(12,))
        require(r['stopped'] == 'time limit' and r['writes'] == to_android[:2], f'note blocked, power: {summary(r)}')
        same(r['frames'][12][1], model(sel=0, secs=0, msg='MSG_NOTE'), 32, 'note blocked frame, power')
        out['the note cannot be left, Android chosen by hand'] = summary(r, frames_equal_model=['red line'])

    # 12 the firmware alone in RAM: no Android kernel behind it, so no note
    @parts.append
    def _(out, stop, pngs):
        r = run('no Android here', android=0)
        require(r['stopped'] == 'reset' and r['choice'] == ANDROID and r['writes'] == reset(), f'no Android here: {summary(r)}')
        out['no Android kernel in the image'] = summary(r)

    # 13 why the last start of Windows failed; it still counts down to Android
    for args in enumerate(assets.FAILED, 1):
        @parts.append
        def _(out, stop, pngs, args=args):
            reason, msg = args
            r = run(f'failed {reason}', passed=NOTE_FAILED | reason, keep=(1,))
            require(r['stopped'] == 'reset' and r['writes'] == to_android, f'failed {reason}: {summary(r)}')
            same(r['frames'][1][1], model(sel=0, secs=5, msg=msg), 32, f'failed {reason} frame')
            out[f'the last start of Windows failed, reason {reason}'] = summary(r, frames_equal_model=['first'])
            if reason == 2:
                png(pngs, 'screen-windows-failed.png', r['frames'][1][1])

    @parts.append
    def _(out, stop, pngs):
        for reason in (0, 5):
            r = run(f'failed {reason}', passed=NOTE_FAILED | reason, keep=(1,), limit_ms=100)
            same(r['frames'][1][1], model(sel=0, secs=5), 32, f'unknown reason {reason}')
            out[f'unknown reason {reason}'] = summary(r, frames_equal_model=['first'])

    # 14 16 bits per pixel, other values in the status row
    @parts.append
    def _(out, stop, pngs):
        r = run('16 bpp', bpp=16, chip=0x35, ram=194, card=2, keep=(1,))
        require(r['stopped'] == 'reset' and r['writes'] == to_android, f'16 bpp: {summary(r)}')
        same(r['frames'][1][1], model(sel=0, secs=5, k1=0, ram_centi_gb=194, card=2), 16, '16 bpp frame')
        out['16 bits per pixel, another chip id, 1.94 GB, card state unknown'] = summary(r, frames_equal_model=['first'])

    # 15 no usable screen: Android at once, nothing drawn
    @parts.append
    def _(out, stop, pngs):
        for label, kw in (('no video device', dict(video=-19 & M32)), ('display 1280x800', dict(size=(1280, 800))), ('8 bits per pixel', dict(bpp=8))):
            r = run(label, **kw)
            require(r['stopped'] == 'reset' and r['choice'] == ANDROID and r['writes'] == to_android and not r['sync'] and
                    not r['us'] and r['fb'] == bytes(len(r['fb'])), f'{label}: {summary(r)}')
            out['no usable screen: ' + label] = summary(r)
        r = run('no screen, note blocked', video=-19 & M32, note_works=False)
        require(r['stopped'] == 'returned' and r['choice'] == ANDROID and r['writes'] == to_android[:2], f'no screen, note blocked: {summary(r)}')
        out['no usable screen and the note cannot be left: goes on to Windows'] = summary(r)

    # 16 Windows was shut down: off, with nothing drawn; if that does not work, the menu says so and goes to Android
    @parts.append
    def _(out, stop, pngs):
        r = run('shut down', passed=NOTE_OFF, off_works=True, card=0, status=3)
        require(r['stopped'] == 'power off' and r['choice'] == OFF and r['off'] == 1 and not r['writes'] and not r['us'] and
                not r['sync'] and not r['labels'] and r['fb'] == black, f'shut down: {summary(r)}')
        out['Windows was shut down'] = summary(r)
        r = run('shut down, off fails', passed=NOTE_OFF, keep=(1,), status=3)
        require(r['stopped'] == 'reset' and r['choice'] == ANDROID and r['off'] == 1 and r['writes'] == to_android and
                r['delays'] == [1000000] and 6000 <= r['us'] // 1000 <= 6020, f'shut down, off fails: {summary(r)}')
        same(r['frames'][1][1], model(sel=0, secs=5, msg='MSG_OFFFAIL'), 32, 'shut down, off fails')
        out['Windows was shut down, the tablet does not switch off'] = summary(r, frames_equal_model=['first'])

    # 17 Windows was restarted: straight to Windows, nothing drawn, the count handed on
    @parts.append
    def _(out, stop, pngs):
        for n in range(QUICK_LIMIT):
            for label, kw in (('', {}), (', card unknown', dict(card=2)), (', no video device', dict(video=-19 & M32))):
                r = run(f'restarted {n}{label}', passed=NOTE_WINDOWS | n, status=3, **kw)
                require(r['stopped'] == 'returned' and r['choice'] == WINDOWS and r['quick'] == n and not r['writes'] and not r['off'] and
                        not r['us'] and not r['sync'] and not r['labels'] and r['fb'] == black and r['pmic'] == ['device', 'read 0x0'],
                        f'restarted {n}{label}: {summary(r)}')
                out[f'Windows was restarted, {n} quick restarts{label}'] = summary(r)

    # 18 too many quick restarts, or no card: the menu says why; Windows by hand starts the count again
    @parts.append
    def _(out, stop, pngs):
        for n in (QUICK_LIMIT, QUICK_LIMIT + 1, 255):
            r = run(f'restarted {n}', passed=NOTE_WINDOWS | n, status=3, keep=(1,))
            require(r['stopped'] == 'reset' and r['choice'] == ANDROID and r['writes'] == to_android, f'restarted {n}: {summary(r)}')
            same(r['frames'][1][1], model(sel=0, secs=5, msg='MSG_QUICK'), 32, f'restarted {n}')
            out[f'Windows was restarted, {n} quick restarts'] = summary(r, frames_equal_model=['first'])
        png(pngs, 'screen-quick-restarts.png', r['frames'][1][1])

    @parts.append
    def _(out, stop, pngs):
        r = run('restarted 3, by hand', passed=NOTE_WINDOWS | QUICK_LIMIT, status=3, keys=(press(POWER, 1000), press(DOWN, 2000), press(POWER, 3000)))
        require(r['stopped'] == 'returned' and r['choice'] == WINDOWS and r['quick'] == 0 and not r['writes'], f'restarted 3, by hand: {summary(r)}')
        out['too many quick restarts, then Windows by hand'] = summary(r)
        r = run('restarted, no card', passed=NOTE_WINDOWS, status=3, card=0, keep=(1,))
        require(r['stopped'] == 'reset' and r['choice'] == ANDROID and r['writes'] == to_android, f'restarted, no card: {summary(r)}')
        same(r['frames'][1][1], model(sel=0, secs=5, card=0, msg='MSG_NOCARD_LAST'), 32, 'restarted, no card')
        out['Windows was restarted, no card'] = summary(r, frames_equal_model=['first'])

    # 19 the touch supply before Windows: looked at only after a reset, switched off only if it is on
    @parts.append
    def _(out, stop, pngs):
        look, off = ['device', 'read 0x0'], ['device', 'read 0x11', 'write 0x10 at 0 us', 'read 0x10', 'read 0x0']
        for label, kw, want, ms in (
                ('power-on start, supply on', dict(status=0, ldo3=0x11), [], 0),
                ('power-on start, other bits set', dict(status=0xfffffff8, ldo3=0x11), [], 0),
                ('reset, supply off', dict(status=3), look, 0),
                ('reset, supply on', dict(status=3, ldo3=0x11), off, 120),
                ('watchdog reset, supply on', dict(status=1, ldo3=0x11), off, 120),
                ('reset, supply on, other bits kept', dict(status=3, ldo3=0x95), ['device', 'read 0x95', 'write 0x94 at 0 us', 'read 0x94', 'read 0x84'], 120),
                ('reset, switched on but not up', dict(status=3, ldo3=0x01), ['device', 'read 0x1', 'write 0x0 at 0 us', 'read 0x0'], 110),
                ('reset, supply does not go off', dict(status=3, ldo3='stays on'), off[:3] + ['read 0x10'] * 20, 300),
                ('reset, no PMIC device', dict(status=3, ldo3='gone'), ['device'], 0),
                ('reset, PMIC does not answer', dict(status=3, ldo3='no answer'), ['device', 'read: no answer'], 0)):
            r = run('touch supply: ' + label, passed=NOTE_WINDOWS, **kw)
            require(r['stopped'] == 'returned' and r['choice'] == WINDOWS and r['pmic'] == want and r['us'] == ms * 1000 and not r['writes'],
                    f'touch supply: {label}: {summary(r)}')
            out['touch supply: ' + label] = summary(r)
        r = run('touch supply: by hand', status=3, ldo3=0x11, keys=(press(POWER, 1000), press(DOWN, 2000), press(POWER, 3000)))
        require(r['stopped'] == 'returned' and [x.split(' at ')[0] for x in r['pmic']] == [x.split(' at ')[0] for x in off] and not r['writes'] and
                r['fb'] == black, f'touch supply: by hand: {summary(r)}')
        out['touch supply: reset, supply on, Windows by hand'] = summary(r)

    # 20 Windows did not start
    @parts.append
    def _(out, stop, pngs):
        for rc, reason in ((0, 4), (-123, 1), (-22, 3), (-2, 3), (-93, 3), (-38, 3), (-110, 2), (-5, 2), (-19, 2), (-95, 2)):
            r = run(f'stop {rc}', entry='mocha_windows_stopped', args=(rc,))
            note = NOTE_FAILED | reason
            require(r['stopped'] == 'reset' and r['delays'] == [1000000] * 8 and r['us'] == 8000000 and
                    r['writes'] == [(NOTE, note), (NOTE_NOT, ~note & M32), *reset()], f'stop {rc}: {summary(r)}')
            stop[str(rc)] = dict(reason=reason, line=assets.FAILED[reason - 1], seconds_before_the_reset=8,
                                 writes=[[hex(a), hex(v)] for a, v in r['writes']])

    def job(part):
        def do():
            found = {}, {}, {}
            part(*found)
            return found
        return do
    done = together([job(p) for p in parts])
    out, stop, pngs = ({k: v for d in done for k, v in d[i].items()} for i in range(3))
    require(sum(len(d[i]) for d in done for i in range(3)) == len(out) + len(stop) + len(pngs), 'two cases with one name')
    return out, stop, pngs


def reset_machine(work, started=1000, quick=0, page_mapped=True, clocks=CLOCKS_L):
    """The linked ResetSystem as Windows reaches it: registered at boot, moved by the board's SetVirtualAddressMap, and the
    firmware's own addresses gone. From ../shutdown-reset/build.py. Returns a function that calls it once, and facts."""
    import handoff_check as hc
    from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
    board = hc.board
    symbols = board.syms(work / 'firmware.elf')
    desc = struct.Struct('<IIQQQQ')
    vm = hc.machine(work / 'firmware.bin', symbols)
    s = vm.s
    for name in ('__efi_entry_check', '__efi_exit_check', 'puts', 'printf', 'mocha_touch_platform_init', 'mocha_touch_decoder_init',
                 'mocha_touch_decoder_evidence'):
        vm.intercept(name, lambda *_: 0)
    vm.intercept('mocha_touch_platform_stage', lambda *_: 17)
    vm.run(s['mocha_touch_init'])
    added, seen = [], []
    vm.intercept('efi_add_memory_map', lambda r0, r1, r2, r3: added.append((r0, r1, r2, r3)) or 0)
    hw = s['mocha_touch_hw']
    pages = [(hw + 4, 0x60006358, 0x70, 0x41000000), (hw + 8, 0x6000d434, 4, 0x42000000), (hw, 0x7000c700, 0x70, 0x43000000)]
    for slot, pa, length, _ in pages:
        vm.put(slot, pa)
        require(vm.run(s['mocha_touch_add_mmio'], (slot, length)) == 0, 'touch MMIO registration')
    slot, before = s['mocha_reset_pmc'], len(added)
    require(vm.get(slot) == PMC, 'the slot is not the physical address before the map')
    for p in (CAR, PMC):
        vm.uc.mem_map(p, 0x1000)
    vm.put(RTC, started)
    vm.put(s['mocha_menu_quick'], quick)
    vm.put(CAR + 0x10, clocks)
    switch_on = [('read', CAR + 0x10), ('write', CAR + 0x10)] + [('read', CAR + 0x10)] * 64
    note_io = lambda u, op, a, n, *_: seen.append(('write' if op == UC_MEM_WRITE else 'read', a))
    hooks = [vm.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, note_io, begin=p, end=p + 0xfff) for p in (CAR, PMC)]
    require(vm.run(s['efi_reset_system_init']) == 0 and added[before:] == [(PMC, 0, PAGE_USED, 0)] and vm.get(slot) == PMC and
            seen == [('read', CAR + 0x10), *([] if clocks & RTC_CLOCK else switch_on), ('read', RTC)] and vm.get(CAR + 0x10) == clocks | RTC_CLOCK and
            [vm.get(slot + 4), vm.get(slot + 8)] == [started, quick], f'registration: {added[before:]} {seen}')
    for h in hooks:
        vm.uc.hook_del(h)
    for p in (CAR, PMC):
        vm.uc.mem_unmap(p, 0x1000)
    pages.append((slot, PMC, PAGE_USED, 0x44000000))
    rt, systab = s['efi_runtime_services'], s['systab']
    vm.run(s['efi_variables_boot_exit_notify'])
    vm.run(s['efi_runtime_detach'])
    require(vm.get(rt + 64) == s['efi_reset_system'] and vm.get(rt + 40) == s['winprobe_set_virtual_address_map'], 'detached run-time slots')
    old, alias = vm.base, 0xa1000000
    n = (s['__efi_runtime_stop'] - old + 4095) // 4096
    maps = [desc.pack(5, 0, old, alias, n, 1 << 63 | 8), desc.pack(6, 0, board.POOL, 0x30000000, 1, 1 << 63 | 8)]
    maps += [desc.pack(11, 0, pa & ~4095, va, 1, 1 << 63 | 1) for _, pa, _, va in (pages if page_mapped else pages[:-1])]
    vm.uc.mem_write(board.DESC, b''.join(maps))
    require(vm.run(vm.get(rt + 40), (len(maps) * desc.size, desc.size, 1, board.DESC)) == 0, 'the board SetVirtualAddressMap failed')
    vm.uc.mem_map(alias, 4096 * n)
    vm.uc.mem_write(alias, bytes(vm.uc.mem_read(old, 4096 * n)))
    vm.uc.mem_unmap(old, vm.image_size)
    delta = alias - old
    rt = vm.get(systab + delta + 56)
    vm.crc(rt)
    target = vm.get(rt + 64)
    require(target == s['efi_reset_system'] + delta, 'ResetSystem slot after the map')
    slots = [vm.get(sl + delta) for sl, *_ in pages]
    require(slots == ([va + (pa & 4095) for _, pa, _, va in pages] if page_mapped else [0] * 4), f'moved slots {[hex(x) for x in slots]}')
    lo, hi, page = target, target + symbols['efi_reset_system'][2], 0x44000000
    if page_mapped:
        vm.uc.mem_map(page, 4096)

    def call(kind, now):
        """(the registers after it or None if it returned, device accesses in order, instructions)"""
        pcs, mem = [], []
        if page_mapped:
            for a, v in ((RTC, now), (SCRATCH0, 0xc0000102), (CNTRL, 0x00030a00), (NOTE, 0x11111111), (NOTE_NOT, 0x22222222)):
                vm.put(a - PMC + page, v)

        def access(uc, op, a, size, value, _):
            writes = op == UC_MEM_WRITE
            mem.append(('w' if writes else 'r', a, size, value & M32 if writes else vm.get(a)))
            if writes and a == CNTRL - PMC + page and value & MAIN_RST:
                uc.emu_stop()                    # the board resets here
        hooks = [vm.uc.hook_add(UC_HOOK_CODE, lambda uc, pc, *_: pcs.append(pc)), vm.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access)]
        try:
            vm.run(target, (kind, 0, 0, 0), count=400)
            returned = True
        except ValueError:                       # Replay.run: it did not come back
            returned = False
        for h in hooks:
            vm.uc.hook_del(h)
        io = [(k, a - page + PMC, v) for k, a, _, v in mem if page <= a < page + 0x1000]
        require(all(lo <= pc < hi for pc in pcs), 'ResetSystem left its own body')
        require(all(size == 4 and (page <= a < page + PAGE_USED or alias <= a < alias + 4096 * n and k == 'r') for k, a, size, _ in mem),
                f'ResetSystem touched other memory: {mem}')
        return (None if returned else (vm.get(NOTE - PMC + page), vm.get(NOTE_NOT - PMC + page))), io, len(pcs)
    return call, dict(registered=[hex(PMC), hex(PAGE_USED)], slots_after_map=[hex(x) for x in slots],
                      before_windows=['read clock word' + ('' if clocks & RTC_CLOCK else ', switch the RTC clock on, wait'), 'read RTC seconds'])


def emulate_reset(work):
    """Every type, quick and slow, with the count, on the real linked code."""
    out, facts = {}, {}
    reset = [('r', SCRATCH0, 0xc0000102), ('w', SCRATCH0, 0x00000100), ('r', CNTRL, 0x00030a00), ('w', CNTRL, 0x00030a10)]
    jobs = []
    for quick in (0, 1, 2, 3, 254, 255):
        for label, started, ran in (('at once', 1000, 0), ('after 299 s', 1000, 299), ('after 300 s', 1000, 300), ('after a day', 1000, 86400),
                                    ('counter runs over, 40 s', M32 - 9, 40), ('counter runs over, 400 s', M32 - 9, 400)):
            def one(quick=quick, label=label, started=started, ran=ran, clocks=CLOCKS_L):
                call, made = reset_machine(work, started, quick, clocks=clocks)
                now, found = started + ran & M32, {}
                for kind, name in ((COLD, 'cold'), (WARM, 'warm'), (SHUTDOWN, 'shutdown'), (PLATFORM, 'platform')):
                    note = NOTE_OFF if kind == SHUTDOWN else NOTE_WINDOWS | (quick + 1 & 0xff if ran < QUICK_SECONDS else 0)
                    want = ([] if kind == SHUTDOWN else [('r', RTC, now)]) + [('w', NOTE, note), ('w', NOTE_NOT, ~note & M32)] + reset
                    left, io, steps = call(kind, now)
                    require(left == words(note) and io == want, f'ResetSystem {name}, {quick} quick before, {label}: {io}')
                    found[name] = dict(note=hex(note), instructions=steps)
                return {f'{quick} quick restarts before, {label}': found}, made
            jobs.append(one)
    jobs.append(lambda: one(0, 'after 40 s, RTC clock found off', 1000, 40, CLOCKS_L & ~RTC_CLOCK))

    def missing():
        call, made = reset_machine(work, page_mapped=False)
        found = {}
        for kind in range(4):
            left, io, steps = call(kind, 0)
            require(left is None and not io and steps <= 10, f'without the page: {io} {steps}')
            found[str(kind)] = dict(returned=True, instructions=steps)
        return {'register page missing from the map': found}, made
    jobs.append(missing)
    for found, made in together(jobs):
        out.update(found)
        first = next(iter(found))
        facts['page missing' if 'register' in first else 'RTC clock found off' if 'clock found off' in first else 'page mapped'] = made
    return dict(cases=out, registration=facts, device_accesses=[
        'RTC seconds (not for a shutdown)', 'write note', 'write its complement', 'read SCRATCH0', 'write it without the boot-mode bits',
        'read CNTRL', 'write it with MAIN_RST'])


def emulate_chain(work, own_tree, lay):
    """Windows ends, the tablet starts, and so on: what each piece leaves in the registers goes into the next one."""
    case, c = start_case(work, own_tree)
    run = menu_run(work, lay)

    def story(name, steps):
        """steps: (reset type, seconds since Windows was started, what is different at the next start, what must come of it)"""
        quick, seen = 0, []
        for i, (kind, ran, other, want) in enumerate(steps):
            call, _ = reset_machine(work, 5000 * (i + 1), quick)
            left, _, _ = call(kind, 5000 * (i + 1) + ran)
            held, ram = other.get('held', ()), {R2: c.tree(b'charger')} if other.get('charger') else None
            by_key = 6 in held
            started = case(f'{name}, step {i + 1}', ('android', BY_KEY, left[0]) if by_key else ('menu', 0, left[0]), note=left, held=held, ram=ram)
            if by_key:
                came = 'Android'
            else:
                r = run(f'{name}, step {i + 1}', passed=int(started['handed_on'], 16), status=3, ldo3=0x11, off_works=True, card=other.get('card', 1))
                came = {('power off', OFF): 'off', ('returned', WINDOWS): 'Windows', ('reset', ANDROID): 'menu, then Android'}[r['stopped'], r['choice']]
                if came == 'Windows':
                    quick = r['quick']
                    require(quick < QUICK_LIMIT and len(r['pmic']) == 5, f'{name}: {quick} {r["pmic"]}')
                elif came != 'off':
                    kept = dict(r['writes'])
                    case(f'{name}, after the menu', ('android', BY_NOTE, 0), note=(kept[NOTE], kept[NOTE_NOT]))
            require(came == want and (came == 'Windows' or i == len(steps) - 1), f'{name}, step {i + 1}: {came}, wanted {want}')
            seen.append(dict(reset_type=['cold', 'warm', 'shutdown'][kind], seconds=ran, note=hex(left[0]), comes_to=came,
                             **(dict(quick_restarts=quick) if came == 'Windows' else {}), **{k: v for k, v in other.items()}))
        return seen
    again, on = (WARM, 40, {}, 'Windows'), {}
    stories = {
        'shut down': [(SHUTDOWN, 4000, on, 'off')],
        'shut down soon after the start': [(SHUTDOWN, 20, on, 'off')],
        'shut down on a charger': [(SHUTDOWN, 4000, dict(charger=True), 'off')],
        'shut down, volume up held': [(SHUTDOWN, 4000, dict(held=(6,)), 'Android')],
        'restarted': [(WARM, 4000, on, 'Windows')],
        'restarted on a charger': [(WARM, 4000, dict(charger=True), 'Windows')],
        'restarted, volume up held': [(WARM, 4000, dict(held=(6,)), 'Android')],
        'restarted, card taken out': [(WARM, 4000, dict(card=0), 'menu, then Android')],
        'stops soon after every start': [again, again, (WARM, 40, on, 'menu, then Android')],
        'stops soon after every start, cold type': [(COLD, 40, on, 'Windows')] * 2 + [(COLD, 40, on, 'menu, then Android')],
        'two quick restarts, a long run, and quick ones again': [again, again, (WARM, 300, on, 'Windows'), again, again, (WARM, 299, on, 'menu, then Android')],
        'restarted ten times after long runs': [(WARM, 3000, on, 'Windows')] * 10,
        'a quick restart, then shut down': [again, (SHUTDOWN, 40, on, 'off')],
    }
    return dict(zip(stories, together([lambda n=n, st=st: story(n, st) for n, st in stories.items()])))


def emulate_loop(work):
    """The real main loop with what it calls replaced: the menu comes first, a refusal ends in mocha_windows_stopped."""
    import handoff_check as hc
    board = hc.board
    symbols = board.syms(work / 'firmware.elf')
    out = {}
    for label, machine, start in (('board not recognised', 0, None), ('card detect says no', 1, 0)):
        vm = board.Replay((work / 'firmware.bin').read_bytes(), symbols)
        seen = []

        def note(name, value):
            def f(*args):
                seen.append(name if name != 'mocha_windows_stopped' else [name, args[0] - (args[0] >> 31 << 32)])
                if name == 'mocha_windows_stopped':
                    vm.uc.emu_stop()
                if name == 'uclass_get_device_by_ofnode' or name == 'mmc_get_mmc_dev':
                    return value
                return value
            return f
        # structures are returned in the caller's way (ofnode is one word here)
        for sym, value in (('mocha_menu', 0), ('puts', 0), ('printf', 0), ('video_sync_all', 0), ('of_machine_is_compatible', machine),
                           ('ofnode_is_enabled', machine), ('ofnode_device_is_compatible', machine), ('uclass_get_device_by_ofnode', 0),
                           ('mmc_get_mmc_dev', board.SCRATCH + 0x4000), ('mmc_getcd', start or 0), ('mocha_windows_stopped', 0)):
            if sym in vm.s:
                vm.intercept(sym, note(sym, value))
        node = iter((8, -1))
        if 'ofnode_path' in vm.s:
            vm.intercept('ofnode_path', lambda *_: next(node))
        if 'ofnode_get_addr' in vm.s:
            vm.intercept('ofnode_get_addr', lambda *_: 0x700b0400)
        vm.uc.reg_write(board.UC_ARM_REG_SP, board.SCRATCH + 0xf000)
        vm.uc.reg_write(board.UC_ARM_REG_LR, board.RETURN)
        vm.uc.emu_start(vm.s['__wrap_main_loop'], board.RETURN, count=100000)
        require(seen[0] == 'mocha_menu' and seen[1] == 'puts' and seen.count('mocha_menu') == 1 and seen[-1][0] == 'mocha_windows_stopped',
                f'{label}: {seen}')
        want = -19 if not machine else -123
        require(seen[-1][1] == want, f'{label}: {seen}')
        out[label] = dict(calls=seen)
    return out


# ---- the link ----

def entry_view(funcs):
    """funcs with our wrapper taken out of the entry path, once it is instruction by instruction the one expected."""
    wrap = '__wrap_save_boot_params_ret'
    if wrap not in funcs:
        return funcs
    ins = funcs[wrap]
    code = [i for i in ins if i[2] != '.word']
    require(len(ins) == len(ENTRY) + 5 and [i[2] for i in ins[len(ENTRY):]] == ['.word'] * 5 and
            all(i[2] == op and re.fullmatch(args.replace('W\\+', wrap + '\\+'), i[3]) for i, (op, args) in zip(code, ENTRY)),
            'entry wrapper: ' + str([i[2:] for i, (op, args) in zip(code, ENTRY)
                                     if i[2] != op or not re.fullmatch(args.replace('W\\+', wrap + '\\+'), i[3])] or len(ins)))
    real = funcs['save_boot_params']
    require([i[2] for i in real[:6]] == ['ldr', 'subs', 'movne', 'ldr', 'strb', 'b'] and
            sum(f'<{wrap}>' in i[3] for i in real) == 1 and f'<{wrap}>' in real[5][3], f'save_boot_params: {real}')
    users = sorted(f for f, body in funcs.items() if any(f'<{wrap}>' in i[3] for i in body))
    require(users == ['save_boot_params'], f'entry wrapper used by {users}')
    return {**funcs, 'save_boot_params': [(*i[:3], i[3].replace(f'<{wrap}>', '<save_boot_params_ret>')) for i in real]}


def reach(funcs, root):
    """Every function called from root, directly or not; calls through a register are counted."""
    seen, todo, indirect = set(), [root], 0
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        seen.add(f)
        indirect += sum(op in ('blx', 'bx') and '<' not in args and not args.startswith('lr') for _, _, op, args in funcs[f])
        todo += [x for x in d4.callees(funcs, f) if x in funcs]
    return seen, indirect


def check_code(work, old_nm, nm):
    """The symbols that came in, where they are, and who calls whom."""
    def table(text):
        return {f[2]: (int(f[0], 16), f[1]) for f in (line.split() for line in text.splitlines()) if len(f) == 3}
    a, b = table(old_nm), table(nm)
    gained = set(b) - set(a)
    odd = gained - OURS - STATIC
    require(OURS <= gained and not odd and not set(a) - set(b),
            f'symbols: missing {sorted(OURS - gained)}, unexpected {sorted(odd)}, lost {sorted(set(a) - set(b))}')
    lo, hi = b['__efi_runtime_start'][0], b['__efi_runtime_stop'][0]
    require(lo < hi and not any(lo <= b[k][0] < hi for k in gained), 'our code reached the run-time image')
    require(all(b[k][1] in 'Dd' for k in START_DATA), f'not in .data: {[k for k in START_DATA if b[k][1] not in "Dd"]}')
    require(all(b['__image_copy_start'][0] <= b[k][0] < b['__image_copy_end'][0] for k in START_DATA | START_CODE), 'outside the image')
    funcs = ab.objdump_functions(work / 'firmware.elf')
    require(entry_view(funcs) is not funcs, 'entry wrapper is not there')
    mine = sorted(f for f in gained if f in funcs)
    parts = (('start', ('ms_', 'mocha_start_', '__wrap_save')), ('menu', ('mm_', 'mocha_menu', 'mocha_windows_')))
    require(all(any(f.startswith(prefix) for _, prefix in parts) for f in mine), f'functions: {mine}')
    calls = {part: sorted(set().union(*(set(d4.callees(funcs, f)) for f in mine if f.startswith(prefix))) - set(mine))
             for part, prefix in parts}
    require(set(calls['start']) <= {'save_boot_params', 'save_boot_params_ret', 'fdt_check_header', 'fdt_path_offset', 'fdt_getprop', 'memcmp'} and
            set(calls['menu']) <= {'uclass_first_device_err', 'dev_get_uclass_priv', 'button_get_by_label', 'button_get_state', 'udelay',
                                   'get_timer', 'video_sync_all', 'sysreset_walk', 'snprintf', 'ofnode_path', 'uclass_get_device_by_ofnode',
                                   'uclass_get_device_by_of_path', 'pmic_reg_read', 'pmic_reg_write',
                                   'mmc_get_mmc_dev', 'mmc_getcd', '__aeabi_uidiv', '__aeabi_uidivmod', '__aeabi_idiv', '__aeabi_idivmod',
                                   '__aeabi_uldivmod', 'memset'}, f'calls: {calls}')
    callers = {f: ab.callers_of(funcs, f) for f in ('__wrap_save_boot_params_ret', 'mocha_start_decide', 'mocha_menu', 'mocha_windows_stopped',
                                                    '__wrap_main_loop', 'start_windows')}
    require(callers == {'__wrap_save_boot_params_ret': ['save_boot_params'], 'mocha_start_decide': ['__wrap_save_boot_params_ret'],
                        'mocha_menu': ['__wrap_main_loop'], 'mocha_windows_stopped': ['__wrap_main_loop'],
                        '__wrap_main_loop': ['board_init_r'], 'start_windows': ['__wrap_main_loop']}, f'callers: {callers}')
    early, indirect = reach(funcs, 'mocha_start_decide')
    privileged = r'svc|smc|hvc|mcr\w*|mrc\w*|mrrc|msr|cps\w*'
    for f in sorted(set(mine) | early):
        ops = [i[2] for i in funcs[f]]
        require(not any(re.fullmatch(privileged, o) for o in ops), f'{f}: privileged instruction')
    require(not indirect, 'a call through a register before the menu')
    return gained, dict(calls, callers=callers, before_the_menu=sorted(early), in_runtime_image=False)


def check_reset(funcs, raw, nm):
    """ResetSystem on the linked image: where it is, what is in it, and when its registration runs."""
    at = {f[2]: (int(f[0], 16), f[1]) for f in (line.split() for line in nm.splitlines()) if len(f) == 3}
    lo, hi = at['__efi_runtime_start'][0], at['__efi_runtime_stop'][0]
    require(lo <= at['efi_reset_system'][0] < hi and lo <= at['mocha_reset_pmc'][0] <= hi - 12 and not lo <= at['efi_reset_system_init'][0] < hi and
            at['efi_reset_system'][1] == at['efi_reset_system_init'][1] == 'T', 'placement of ResetSystem')
    body = funcs['efi_reset_system']
    end = next(i for i, x in enumerate(body) if x[2] == '.word')
    code = body[:end]
    ops = [x[2] for x in code]
    require(not any(re.fullmatch(r'blx?|svc|smc|hvc|mcr\w*|mrc\w*|mrrc|msr|mrs|cps\w*', o) for o in ops) and ops[-1] == 'b' and
            all('<efi_reset_system' in x[3] for x in code if re.fullmatch(r'b(?!x|ic)\w*', x[2])), f'ResetSystem instructions: {ops}')
    used = {x[0] + 8 + int(m[1]) for x in code for m in [re.search(r'\[pc, #(\d+)\]', x[3])] if m}
    literals = [struct.unpack_from('<I', raw, a - at['_start'][0])[0] for a in sorted(used)]
    require(not any('pc' in re.sub(r'\[pc, #\d+\]', '', x[3]) for x in code), 'ResetSystem works out an address')
    moved = [v for v in literals if at['_start'][0] <= v < at['__bss_end'][0]]
    require(moved == [at['mocha_reset_pmc'][0]], f'addresses in ResetSystem: {[hex(v) for v in literals]}')
    starts = ab.callers_of(funcs, 'efi_init_obj_list')
    before, _ = reach({**funcs, '__wrap_main_loop': []}, 'board_init_r')      # by direct calls, up to the menu
    require('__wrap_main_loop' in before and len(before) > 100, 'start-up path')
    require(d4.callees(funcs, 'efi_reset_system_init') == ['mocha_touch_add_mmio'] and
            ab.callers_of(funcs, 'efi_reset_system_init') == ['efi_init_obj_list'] and 'efi_init_obj_list' not in before,
            'EFI start-up is reached before the menu')
    return dict(in_runtime_image=True, instructions=len(code), calls=[], privileged=[], constants=[hex(v) for v in literals],
                addresses_to_be_moved=['mocha_reset_pmc'], registered_by='efi_init_obj_list',
                efi_init_obj_list_callers=starts, efi_start_up_reached_before_the_menu_by_direct_calls=False)


def build(work):
    spr, head, objs, card = compile_objects(work)
    lay = dict(bm.priv_layout(work), uclass_pmic=pmic_uclass(work))
    link, entry_path, seen = fw.link, ab.entry_path, {'views': 0}

    def ours(w, inputs, name, extra_wrap):
        if name == 'desk4':
            inputs, extra_wrap = with_ours(inputs, extra_wrap, objs)
            seen['inputs'] = inputs
        return link(w, inputs, name, extra_wrap)

    def through(funcs):
        view = entry_view(funcs)
        seen['views'] += view is not funcs
        return entry_path(view)

    def new_reset(w, rows):                      # the pinned emulation expects the pinned ResetSystem: ours runs in its place
        seen['reset'] = emulate_reset(w)
        return json.loads(sr.RECEIPT.read_text())['emulation']
    old_reset = sr.emulate
    fw.link, ab.entry_path, sr.emulate, allowed = ours, through, new_reset, fq.LOCAL
    fq.LOCAL = allowed | OURS | STATIC
    try:
        with contextlib.redirect_stdout(sys.stderr):
            base, files = fq.build(work)
    finally:
        fw.link, ab.entry_path, sr.emulate, fq.LOCAL = link, entry_path, old_reset, allowed
    require(seen.get('inputs') and all(seen['inputs'].count(str(o)) == 1 for o in objs.values()) and seen.get('reset') and
            str(CARD_OBJECT) not in seen['inputs'] and str(work / 'reset.o') not in seen['inputs'] and seen['views'] >= 1,
            f'link inputs, views {seen["views"]}')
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

    gained, calls = check_code(work, old_nm, nm)
    resident = check_reset(ab.objdump_functions(work / 'firmware.elf'), raw, nm)
    tree = files['board-touch.dtb']
    started = emulate_start(work, tree)
    menu, stop, pngs = emulate_menu(work, lay, spr)
    loop = emulate_loop(work)
    chain = emulate_chain(work, tree, lay)
    result = dict(
        schema='mocha-ap-desk4-merge-link/2',
        status='Host link and emulation only. No boot image was packed by this script; nothing ran on a device; '
               'no card was read or written.',
        sources={str(p.relative_to(ROOT)): sha(p) for p in (HERE / n for n in ('build.py', 'start.c', 'menu.c', 'reset.c', 'merge.h', 'assets.py'))},
        pinned={str(p.relative_to(ROOT)): sha(p) for p in PINNED},
        assets=dict(header_sha256=digest(head.encode()), pictures=len(spr), packed_bytes=sum(len(assets.pack(v)) for v in spr.values()),
                    fonts=assets.font_hashes(), version_shown=assets.VERSION, screen=[W, H], seconds=assets.COUNT,
                    counts_down_again_after=assets.IDLE),
        baseline=dict(receipt=str((FQDIR / 'receipt.json').relative_to(ROOT)), raw_sha256=prev['link']['raw_sha256'],
                      note='the link inside image e0d66e76..., which ran on the board on 2026-12-22 01:41',
                      freq_results_equal_on_this_link=True, entry_path_checked_with_our_wrapper_taken_out=seen['views'],
                      not_run_on_this_link='../shutdown-reset/build.py emulate(): it expects the ResetSystem that is replaced here; see windows_ends'),
        first_version=dict(receipt=str((M1DIR / 'receipt.json').relative_to(ROOT)),
                           raw_sha256=json.loads((M1DIR / 'receipt.json').read_text())['link']['raw_sha256'],
                           note='the firmware inside the image that ran on the board on 2026-12-23 and 24 (../boot-merge/README.md)'),
        link=dict(added_to_baseline=['start.o', 'menu.o'], replaced={'sd-windows.o': 'card.o', 'reset.o': 'reset.o of this directory'},
                  wrapped=['save_boot_params_ret'],
                  objects={n: sha(o) for n, o in objs.items()}, raw_sha256=digest(raw), raw_bytes=len(raw),
                  baseline_raw_bytes=prev['link']['raw_bytes'], map_sha256=digest(nm.encode()), symbols_gained=sorted(gained), symbols_lost=[]),
        card=card,
        calls=calls,
        decision=dict(note=dict(registers=[hex(NOTE), hex(NOTE_NOT)], android=hex(NOTE_ANDROID), windows_failed=hex(NOTE_FAILED) + ' + reason',
                                windows_shut_down=hex(NOTE_OFF), windows_restarted=hex(NOTE_WINDOWS) + ' + quick restarts in a row'),
                      emulation=started),
        menu=dict(entries=['Android', 'Windows', 'recovery', 'fastboot', 'reboot', 'power off'], default='Android', video_priv=lay,
                  emulation=menu),
        windows_did_not_start=stop, main_loop=loop,
        windows_ends=dict(reset_system=resident, quick_seconds=QUICK_SECONDS, quick_limit=QUICK_LIMIT, emulation=seen['reset'], chains=chain),
        desk4=base['desk4'],
        limits=['The boot loader, the display, the keys, the clock and the PMC are a model in emulation. What the board does is unknown until it runs.',
                'That a note survives this firmware\'s own reset was seen on the board with ../boot-merge. That it survives when ResetSystem '
                'writes it, called by Windows, is expected and has not run on the board.',
                'Which reset types Windows 15035 asks for was read from its hal.dll and ntoskrnl.exe (README.md), not seen on the board.',
                'That the RTC counts on this board has not been checked. If it stands still, every restart counts as quick and the third one in '
                'a row ends in the menu. Windows\' own timer extension reads the same seconds and never writes them (README.md, from its code).',
                'Windows has not been started on the board after a reset without a power cut, as far as the records tell. What the PMIC, the '
                'card and the other CPUs keep over such a reset is not in this emulation; only LDO3 is looked at.',
                'What LDO3 is after a power-on start has not been read on the board; there nothing is changed.',
                'The tablet is switched off by the next start, a few seconds after Windows: the boot loader\'s logo shows once more.',
                'That the boot loader puts the kernel section at 0x80a00000 also when it starts the boot partition is inferred from the RAM disk, '
                'which is at the same address both ways.',
                'That the boot loader says androidboot.mode=charger is inferred from Android\'s own start-up files, which wait for that word.',
                'Without a note and without a key, looking for the charger word walks all of Android\'s tree with the caches off, about 1.6 million '
                'instructions (android.json): a fraction of a second is expected before the menu, not measured.',
                'mocha_menu_card (card detect of the SD host) and mocha_menu_ram (gd->ram_size) were replaced by fixed values in emulation. '
                'Whether the card-detect line changes when the card is taken out has not been seen on this board.',
                'After five seconds without a key the board is reset once more on the way to Android: the boot loader\'s logo shows twice.',
                *[x for x in prev['limits'] if not x.startswith('A shutdown is a reset in this version')]])
    files = dict(files, **pngs)
    result['outputs'] = {k: digest(v) for k, v in sorted(files.items())}
    return result, files


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--emulate', metavar='DIR')
    ap.add_argument('--part', choices=('start', 'menu', 'loop', 'reset', 'chain'), help='with --emulate: only this part')
    args = ap.parse_args()
    tmpdir = os.environ.get('MOCHA_TMP', '/var/tmp')
    if args.emulate:
        kept = Path(args.emulate)
        sys.path[:0] = [str(ROOT / 'windows-desktop/touch-board'), str(ROOT / 'windows-desktop')]
        out, tree = {}, (ROOT / 'build/windows-triad-r7/ap-desk4-freq1020-2/board-touch.dtb').read_bytes()
        if args.part in (None, 'start'):
            out['start'] = emulate_start(kept, tree)
        if args.part in (None, 'reset'):
            out['reset'] = emulate_reset(kept)
        if args.part in (None, 'loop'):
            out['loop'] = emulate_loop(kept)
        if args.part in (None, 'menu', 'chain'):
            with tempfile.TemporaryDirectory(prefix='mocha-merge-', dir=tmpdir) as tmp, contextlib.redirect_stdout(sys.stderr):
                lay = dict(bm.priv_layout(Path(tmp)), uclass_pmic=pmic_uclass(Path(tmp)))
        if args.part in (None, 'chain'):
            out['chain'] = emulate_chain(kept, tree, lay)
        if args.part in (None, 'menu'):
            out['menu'], out['stop'], pngs = emulate_menu(kept, lay, assets.sprites())
            for n, d in pngs.items():
                (kept / n).write_bytes(d)
        print(json.dumps(out, indent=1))
        return
    with tempfile.TemporaryDirectory(prefix='mocha-ap-merge-', dir=tmpdir) as tmp, contextlib.redirect_stdout(sys.stderr):
        result, files = build(Path(tmp))
    text = json.dumps(result, indent=2) + '\n'
    if args.verify:
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        require(OUT.is_dir() and {p.name: p.read_bytes() for p in OUT.iterdir()} == files, 'output directory differs')
        print('OK: freq-1020-2 checks hold on this link; %d resets, %d starts, %d menus, %d failures and %d chains emulated; raw %s' %
              (4 * len(result['windows_ends']['emulation']['cases']), len(result['decision']['emulation']['cases']), len(result['menu']['emulation']),
               len(result['windows_did_not_start']), len(result['windows_ends']['chains']), result['link']['raw_sha256'][:16]))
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
