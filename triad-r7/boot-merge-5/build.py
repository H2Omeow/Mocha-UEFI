#!/usr/bin/python3 -B
"""Link the firmware of ../boot-merge-4 with a panel that is put to sleep before it loses its power, and check it.

Fifth version of ../boot-merge. On 2026-12-27 the owner reported ghosts and flicker on every screen, with a photo: the status line of the
menu shows through the Windows desktop (README.md). None of the versions before ever told the panel to switch its picture off. The menu
and Windows' ResetSystem reset the board or switch it off with a picture on; the vendor's kernel never does.

What changes in that link:
  panel.o    new: takes the panel down in the vendor's order (panel_off.h), for the three places below
  links.o    U-Boot's driver of the two links as in the fourth version, with sleep.patch: before the panel is switched off and on at the
             start, it goes to sleep
  menu.o     ../boot-merge-2/menu.c with menu.patch and another number to show: the panel goes down before every reset and power-off
  map.o      the list of run-time register pages with 10 places instead of 5
  ld --wrap  efi_gop_register registers the five new pages; efi_runtime_detach puts mocha_panel_reset_system() in front of ResetSystem
start.o, card.o, reset.o and the panel driver are the very objects of the fourth version.

The build scripts of the versions before, loaded unchanged, do the link and run their checks on it. For the checks of the menu the call that
takes the panel down returns at once (one instruction changed in a copy). Added here (model.py):
  * the start-up of the display, all ends of the menu and all ends of Windows on the linked code, on models of the chips, with the panel's
    rules; the third and fourth version break them
  * the same with links that never become idle or never say that a command is out, a timer that stands still, clocks that are off, and
    register pages that are refused or missing: the tablet is still reset or switched off
  * each step of panel_off.h left out or cut short on its own is noticed

  build.py               print the receipt
  build.py --write       write receipt.json and the output directory (both must not exist)
  build.py --verify      rebuild and compare with both
  build.py --quick DIR   debugging aid: only link (minutes), and keep firmware.elf and firmware.bin in DIR
  build.py --emulate DIR debugging aid: only the checks added here, on a kept link; --part picks one. Not a receipt

MOCHA_TMP names another directory for the temporary build tree (default /var/tmp; it needs several GB).

Host only. No boot image is packed here; nothing runs on a device; no card is read or written.
"""
import argparse, contextlib, hashlib, importlib.util, inspect, json, os, re, shutil, struct, sys, tempfile, types
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
M4DIR = TRIAD / 'boot-merge-4'
OUT = ROOT / 'build/windows-triad-r7/ap-desk4-merge-5'
RECEIPT = HERE / 'receipt.json'
FOURTH = ROOT / 'build/windows-triad-r7/ap-desk4-merge-4'
SOURCES = ('build.py', 'model.py', 'panel.c', 'mocha_panel.h', 'panel_off.h', 'menu.patch', 'sleep.patch', 'assets.py')
FIELDS = {n: TRIAD / f'2026-12-24-ap-desk4-merge-4-{n}-field.json' for n in ('windows', 'restart', 'shutdown', 'volume-up', 'installed')}
PINNED = {
    M4DIR / 'build.py': 'b9ec374281366418ed93804b1fbdb6e86da7e0146861fdab490a5faf1c41a7eb',
    M4DIR / 'receipt.json': 'c01fa69e6e39fcb91a3d26242dc9dcb3da447a4ba96c3a0cd7391041767fe329',
    M4DIR / 'screen.py': 'dadf5cb8d6949f26ed0184feb02030e192d9777d7041f0919593a3d37dd10d5b',
    M4DIR / 'display.patch': 'c2b537a4a04ccc30b2bc45d6cfd32c49ca93aecaf0fd858c4ea86583603bd453',
    M4DIR / 'assets.py': '1357c5dde7ef5b031cf5b96083f789298b3ef90d96164aca92e209837ac65033',
    FOURTH / 'firmware.bin': 'c28f9ccd002adb75f0c3a0a7aad3a7d5d5075ce4c2937ece8634c6676da00d50',
    FOURTH / 'firmware.nm': '89256f7245b6995d32aad6ed243b684b5b422a5df6936cfc8a97daf653d6e4c8',
    FIELDS['windows']: 'ae29a31f05762d0898c37e160de18188778baf124bcb1b0ead2b08975a00f058',
    FIELDS['restart']: 'c3c2d6d044ad0114daae396e2b067f230c079725cf3e0b3873d7ed2c6667e42d',
    FIELDS['shutdown']: '4320904bb0f4d8d5eef64d8090664c617f83fbab72cf2d3936c6543a80e7175d',
    FIELDS['volume-up']: '9b2729d5c6ad5fd4c16f59a208b7689654616bd3949b7df98ddd40f2b5d3dc50',
    FIELDS['installed']: '165708b3219585355e45b1a9d130d1e16c11d237e126b038078d1678cbab4956',
}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


for _p, _d in PINNED.items():
    if hashlib.sha256(_p.read_bytes()).hexdigest() != _d:
        raise SystemExit(f'FAIL: pinned file changed: {_p}')
m4 = load('mocha_merge_build_4', M4DIR / 'build.py')
assets = load('mocha_merge_assets_5', HERE / 'assets.py')
model = load('mocha_merge_model_5', HERE / 'model.py')
m3, m2, screen, fw, d4, ab, hp = m4.m3, m4.m2, m4.screen, m4.fw, m4.d4, m4.m3.ab, m4.m3.hp
require, sha, together = m4.require, m4.sha, m4.together
UBOOT, LINKS, BASE, M32 = m4.UBOOT, m4.LINKS, m4.BASE, m3.M32
FOURTH_RECEIPT = json.loads((M4DIR / 'receipt.json').read_text())
four = types.SimpleNamespace(compile_objects=m4.compile_objects, with_ours=m4.with_ours)
Machine = model.machine(screen)
MENU_SLEEP, MENU_OFF, SERVICE = 'mocha_menu_panel_sleep', 'mocha_menu_panel_off', 'mocha_panel_reset_system'
GOP, DETACH, PAGES_AT = '__wrap_efi_gop_register', '__wrap_efi_runtime_detach', 'mocha_panel_pages'
OURS = {MENU_SLEEP, MENU_OFF, SERVICE, GOP, DETACH, PAGES_AT}
TABLE = 'mocha_panel_page.0'                      # what is registered, a constant
PLACES = 10
built = {}


# ---- the objects ----

def patched(work, source, patch, name):
    """source with the patch, under its own name in a directory of its own."""
    place = work / name
    place.mkdir()
    shutil.copyfile(source, place / source.name)
    fw.run(['patch', '--fuzz=0', '--no-backup-if-mismatch', '-s', place / source.name, '-i', patch])
    return place / source.name


def compile_objects(work):
    spr, head, objs, card = four.compile_objects(work)
    ran = FOURTH_RECEIPT['link']['objects']
    require([n for n in objs if sha(objs[n]) != ran[n]] == ['menu'] and set(objs) == set(ran), 'objects of the fourth version')
    menu, near = m2.HERE / 'menu.c', ('-I' + str(m2.HERE), '-I' + str(HERE), '-Werror')
    other = work / 'menu-of-fourth'
    other.mkdir()
    (other / 'menu_assets.h').write_text(m4.assets.header(m4.assets.sprites()))
    fw.compile_object('common/.main.o.cmd', menu, other / 'menu.o', (*near[:1], '-I' + str(other), '-Werror'))
    require(sha(other / 'menu.o') == ran['menu'], 'menu.c with the pictures of the fourth version is not the object that ran')

    def compare(name, source, old, new, functions, more=()):
        a, b = ({f: [x for x in code if not x.startswith('Disassembly of section')] for f, code in m2.object_code(o)[0].items()} for o in (old, new))
        changed, came = sorted(f for f in a if a[f] != b.get(f)), sorted(set(b) - set(a))
        require(not set(a) - set(b) and came == list(more) and changed == functions, f'{name}: changed {changed}, new {came}')
        built[name] = dict(functions_changed=changed, no_longer_inlined=came, patched_source_sha256=sha(source))
    source, old = patched(work, menu, HERE / 'menu.patch', 'menu-5'), objs['menu']
    objs['menu'] = work / 'merge-menu-5.o'
    fw.compile_object('common/.main.o.cmd', source, objs['menu'], (*near[:2], '-I' + str(work), '-Werror'))
    compare('menu.c', source, old, objs['menu'], ['mm_reset_with', 'mocha_menu'], ['mm_off'])
    source, old = patched(work, work / 'display' / LINKS.relative_to(UBOOT), HERE / 'sleep.patch', 'links-5'), objs['links']
    objs['links'] = work / 'merge-links-5.o'
    fw.compile_object(m4.DRIVERS[LINKS][0], source, objs['links'], ('-I' + str(LINKS.parent), '-I' + str(HERE), '-Werror'))
    compare('dsi.c', source, old, objs['links'], ['tegra_dsi_bridge_probe'])
    objs['panel_off'] = work / 'merge-panel-5.o'
    compile_panel(HERE, objs['panel_off'])
    text, place = m3.MAP_SOURCE.read_text(), objs['map'].parent
    (place / 'ten').mkdir()
    (place / 'ten' / m3.MAP_SOURCE.name).write_text(text.replace(m3.PLACES[0], f'#define MAX_WINDOWS {PLACES}\n'))
    objs['map'] = place / 'merge-map-10.o'       # beside the object with four places, which with_ours() of the third version looks for
    fw.compile_object(fw.EFI / '.efi_var_common.o.cmd', place / 'ten' / m3.MAP_SOURCE.name, objs['map'],
                      (*fw.TOUCH_FLAGS, '-I' + str(m3.MAP_SOURCE.parent), '-I' + str(ROOT / 'touch-platform'), '-Werror'))
    return spr, head, objs, card


def compile_panel(place, target):
    fw.compile_object('common/.main.o.cmd', place / 'panel.c', target, ('-I' + str(LINKS.parent), '-Werror'))


def with_ours(inputs, extra_wrap, objs):
    inputs, extra_wrap = four.with_ours(inputs, extra_wrap, objs)
    return [*inputs[:-2], str(objs['panel_off']), *inputs[-2:]], (*extra_wrap, 'efi_gop_register', 'efi_runtime_detach')


def without_ours(nm):
    """The symbols without those that check_code() of the second version has no place for; check_panel() looks at them."""
    return ''.join(line + '\n' for line in nm.splitlines() if line.split()[-1] not in {*OURS, TABLE} - {MENU_SLEEP, MENU_OFF})


def quiet(work):
    """A copy of the link in which the call that takes the panel down returns at once, for the checks of the menu."""
    import handoff_check as hc
    place = work / 'quiet'
    if not place.exists():
        image, at = bytearray((work / 'firmware.bin').read_bytes()), hc.board.syms(work / 'firmware.elf')[MENU_OFF][0]
        image[at - BASE:at - BASE + 4] = struct.pack('<I', 0xe12fff1e)
        place.mkdir()
        (place / 'firmware.elf').symlink_to((work / 'firmware.elf').resolve())
        (place / 'firmware.bin').write_bytes(image)
    return place


RUN_TIME = {SERVICE, PAGES_AT}
NEW_ADDRESSES = [(SERVICE, n) for n in ('mocha_panel_pages', 'mocha_touch_hw', 'mocha_touch_mapping')]
older = types.SimpleNamespace(link=d4.build, all=m2.fq.build, mem_top=m2.fq.mt.build, require=m2.fq.mt.require)
full_list = {}


def link_for_older_checks(work, *args):
    """../mem-top-2 and ../cpu-freq-1020-2 want no new name at all in the run-time image. Two are there on purpose, and check_panel() looks at
    them: they are taken out of the list of names that those two scripts get, and all_older_checks() puts them back."""
    base, files = older.link(work, *args)
    rows = files['firmware.nm'].decode().splitlines(keepends=True)
    rest = [x for x in rows if x.split()[-1] not in RUN_TIME]
    require(len(rows) - len(rest) == len(RUN_TIME), 'the two names in the run-time image')
    full_list[work] = files['firmware.nm']
    return base, {**files, 'firmware.nm': ''.join(rest).encode()}


def all_older_checks(work, *args):
    base, files = older.all(work, *args)
    return base, {**files, 'firmware.nm': full_list.pop(work)}


def addresses(raw, symbols):
    """What the board's SetVirtualAddressMap has to change in the run-time image: (where it stands, what it points to), by name."""
    s = {k: v[0] for k, v in symbols.items()}
    lo, hi = s['__efi_runtime_start'], s['__efi_runtime_stop']
    names = sorted((a, n) for n, a in s.items() if lo <= a < hi and not n.startswith(('$', '__efi_runtime')))
    name = lambda at: max((a, n) for a, n in names if a <= at)[1]
    table, found = raw[s['__efi_runtime_rel_start'] - BASE:s['__efi_runtime_rel_stop'] - BASE], []
    for at, kind in struct.iter_unpack('<2I', table):
        value, = struct.unpack_from('<I', raw, at - BASE)
        found += [(name(at), name(value))] if lo <= value < hi else []
    return sorted(found)


def require_in_mem_top(ok, message):
    """../mem-top-2 wants as many of these addresses as its baseline has. This version has three more, all in the function in front of
    ResetSystem (check_panel); what counts is that the firmware has room for them."""
    number = re.fullmatch(r'(\d+) run-time fixups', message)
    if number:
        before = json.loads(m2.sr.RECEIPT.read_text())['reset']['runtime_relocations']['fixups']
        ok = int(number[1]) == before + len(NEW_ADDRESSES) <= m2.sr.FIXUP_LIMIT
    older.require(ok, message)


def mem_top_checks(work, *args):
    """../cpu-freq-1020-2 compares the result of ../mem-top-2 with its receipt, that number too."""
    base, files = older.mem_top(work, *args)
    base['memtop']['runtime_fixups'] -= len(NEW_ADDRESSES)
    return base, files


d4.build, m2.fq.build, m2.fq.mt.build, m2.fq.mt.require = link_for_older_checks, all_older_checks, mem_top_checks, require_in_mem_top
second = types.SimpleNamespace(menu_run=m2.menu_run, check_code=m2.check_code, check_list=m3.check_list)
m2.OURS |= {MENU_SLEEP, MENU_OFF}
m2.STATIC |= {*OURS, TABLE} - {MENU_SLEEP, MENU_OFF}      # for the checks of ../cpu-freq-1020-2, which only know a list of new names
m2.assets, m2.compile_objects, m2.with_ours = assets, compile_objects, with_ours
m2.check_code = lambda work, old_nm, nm: second.check_code(work, old_nm, without_ours(nm))
m2.menu_run = lambda work, lay: second.menu_run(quiet(work), lay)


# ---- the list of run-time register pages ----

PANEL_PAGES = [(model.TIMER, 4), (screen.DC, 0x10c), (screen.DC + 0x1000, 0xc04), (screen.DSI[0], 0x58), (screen.DSI[1], 0x58)]


def longer_list():
    """check_list() of the third version, for a list with 10 places: the same function with more registers to put in it."""
    text = inspect.getsource(second.check_list)
    for old, new in (
            ('slots = [hw + 4, hw + 8, hw, ours, ours + 4, ours + 8]', f"slots = [hw + 4, hw + 8, hw, ours, ours + 4, *range(s['{PAGES_AT}'], s['{PAGES_AT}'] + 20, 4), ours + 8]"),
            (' + [(0x70006000, 4)]\n', f' + {PANEL_PAGES!r} + [(0x70006000, 4)]\n'),
            ('[0x80000009] * (6 - places)', '[0x80000009] * (11 - places)'),
            ('if slot in slots[5:]', 'if slot in slots[10:]'),
            ('e[1] not in (PMC, BUS)] + [(11, BUS, 0x40080000, 2, True)]',
             f'e[1] not in (PMC, BUS, {screen.DC}, {screen.DC + 0x1000})] + [(11, BUS, 0x40180000, 2, True), (11, {screen.DC}, 0x40190000, 2, True)]')):
        require(text.count(old) == 1, f'check_list: {old}')
        text = text.replace(old, new)
    require(text.count('(slots[5], ') == 5, 'check_list: refusals')
    space = dict(vars(m3))
    exec(compile(text.replace('(slots[5], ', '(slots[10], '), 'check_list with 10 places', 'exec'), space)
    return space['check_list']


m3.check_list = lambda image, symbols, places: longer_list()(image, symbols, PLACES) if places == 5 else second.check_list(image, symbols, places)


# ---- the ends ----

def lay_out():
    return screen.layout(fw, d4.pfx, UBOOT)


def started(image, symbols, tree, state, **how):
    """The machine after U-Boot's own start-up of the display, from one of the states of ../boot-merge-4/build.py."""
    import handoff_check as hc
    screen.Machine = lambda lay, left: Machine(lay, left, **how)         # in this process only, see together()
    left = screen.boot_loader(lay_out(), m4.UNKNOWN[state['unknown']], state['early'], state['dsia_from_pll2'])
    return screen.start(hc.board, image, symbols, tree, lay_out(), left, m3.bus_layout()['bus_id'])


def not_started(image, symbols, tree, state, **how):
    """The same, but the display has not been touched yet: the picture is the boot loader's."""
    at = image.index(struct.pack('<2I', 0xe3a00000, 0xe12fff1e)) + BASE                          # a function that returns 0
    return started(image, {**symbols, 'uclass_first_device_err': (at, 'T', 8)}, tree, state, **how)


def finish(m, name, *args, extra=()):
    """Run a function of the linked code until the board is reset or off, or it returns."""
    from unicorn import UcError
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP
    import handoff_check as hc
    vm, uc, board = m.vm, m.vm.uc, hc.board
    m.stop = uc.emu_stop
    for sym, how in dict(extra).items():
        vm.intercept(sym, how)
    m.us += 1000
    begin = m.us
    for r, v in zip(board.REGS, args):
        uc.reg_write(r, v & M32)
    uc.reg_write(UC_ARM_REG_SP, board.SCRATCH + 0xf000)
    uc.reg_write(UC_ARM_REG_LR, board.RETURN)
    try:
        uc.emu_start(vm.s[name], board.RETURN, timeout=300_000_000)
    except UcError as e:
        raise m.failed or screen.Stopped(f'{name}: {e} at {uc.reg_read(UC_ARM_REG_PC):#x}') from None
    if m.failed:
        raise m.failed
    if not m.over:
        require(uc.reg_read(UC_ARM_REG_PC) == board.RETURN, f'{name}: no end')
    return begin


NOTES = (m2.NOTE, m2.NOTE_NOT, m2.SCRATCH0, m2.CNTRL)


def pmc_writes(m, begin):
    return [(at, value & M32) for us, kind, at, value in m.log if us >= begin and kind == 'w' and at in NOTES]


def menu_ends(image, symbols, tree):
    """Every way out of the menu, on the linked code from the first picture on: how the panel goes down, and that what the menu did before
    (the note, the kind of reset) comes after that as it did."""
    s = {k: v[0] for k, v in symbols.items()}
    buttons = {'Volume Down': m2.AUX + 0x200, 'Volume Up': m2.AUX + 0x210, 'Power': m2.AUX + 0x220}
    state, scratch = m4.STATES[0], 0xc0000102
    clean = scratch & ~0xc0000002 & M32

    def one(name, want, moves=None, note=0, display=True, entry='mocha_menu', args=(), idle=False):
        """moves: how often volume down is pressed before the power key; None: no key."""
        m = (started if display else not_started)(image, symbols, tree, state)
        vm = m.vm
        m.vm.put(s['mocha_start_android'], 0x80b60000)
        m.vm.put(s['mocha_start_note'], note)
        m.regs.update({m2.SCRATCH0: scratch, m2.CNTRL: 0x00030a00, 0x70000804: 0x00114011, m2.RST_STATUS: 0})
        presses = [('Volume Down', 1000 + 300 * i, 1100 + 300 * i) for i in range(moves or 0)]
        presses += [('Power', 1000 + 300 * moves, 1100 + 300 * moves)] if moves is not None else []
        if moves is not None:                    # the first press only stops the countdown
            presses = [('Volume Down', 500, 600)] + presses
        since = m.us + 1000

        def by_label(text, out, *_):
            vm.put(out, buttons[bytes(vm.uc.mem_read(text, 32)).split(b'\0')[0].decode()])
            return 0

        def pressed(dev, *_):
            label = next(k for k, v in buttons.items() if v == dev)
            return int(any(k == label and a <= (m.us - since) // 1000 < b for k, a, b in presses))

        def power(kind, *_):
            m.end('power off')
            return 0
        begin = finish(m, entry, *args, extra=dict(button_get_by_label=by_label, button_get_state=pressed, mocha_menu_card=lambda *_: 1,
                                                   mocha_menu_ram=lambda *_: 200, sysreset_walk=power))
        down = next(e[0] for e in m.events if e[0] >= begin and e[1:] == ['backlight supply', 0])
        broken = model.judge(m.events, down)
        how, note, mode = want
        writes = pmc_writes(m, begin)
        expected = ([(m2.NOTE, note), (m2.NOTE_NOT, ~note & M32)] if note else []) + (
            [] if how == 'power off' else [(m2.SCRATCH0, clean | mode), (m2.CNTRL, 0x00030a10)])
        require(m.over == how and not broken and writes == expected, f'{name}: {m.over}, {broken}, {[(hex(a), hex(v)) for a, v in writes]}')
        return name, dict(ends=how, takes_ms=round((m.us - down) / 1000, 1), panel=model.story(m.events, down))
    android = ('reset', m2.NOTE_ANDROID, 0)
    cases = [
        ('nothing pressed: Android', android), ('Android chosen', android, 0), ('recovery', ('reset', 0, 0x80000000), 2),
        ('fastboot', ('reset', 0, 0x40000000), 3), ('restart', ('reset', 0, 0), 4), ('power off', ('power off', 0, 0), 5),
        ('Windows was shut down but the tablet stayed on: power off, the boot loader\'s picture is on', ('power off', 0, 0), None, m2.NOTE_OFF, False),
        ('Windows did not start', ('reset', m2.NOTE_FAILED | 4, 0), None, 0, True, 'mocha_windows_stopped', (0,))]
    done = dict(together([lambda c=c: one(*c) for c in cases]))
    first = done['nothing pressed: Android']['panel']
    return dict(cases={n: {k: v for k, v in r.items() if k != 'panel'} for n, r in done.items()}, panel=first)


WINDOWS_PAGES = {**{n: v for n, v in m3.PAGES.items()},
                 'timer': (model.TIMER, 4, 0x47000010), 'controller': (screen.DC, 0x10c, 0x48000000), 'controller output': (screen.DC + 0x1000, 0xc04, 0x48001000),
                 'link 0': (screen.DSI[0], 0x58, 0x49000000), 'link 1': (screen.DSI[1], 0x58, 0x4a000000)}
OURS_AT = ('timer', 'controller', 'controller output', 'link 0', 'link 1')


def windows_end(work, held, kind, refused=(), missing=(), touch=True, moved=True, clocks=None, bus=None, order=None, timer_runs=True, **how):
    """ResetSystem as Windows reaches it, from the registration of the pages on, with the display as U-Boot left it (held). Returns the machine
    and the number of accesses to the display. moved: Windows has given its own addresses (SetVirtualAddressMap); otherwise the firmware's hold."""
    import handoff_check as hc
    from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
    from unicorn.arm_const import UC_ARM_REG_PC
    board, desc = hc.board, struct.Struct('<IIQQQQ')
    symbols = board.syms(work / 'firmware.elf')
    vm = hc.machine(work / 'firmware.bin', symbols)
    s, uc, added = vm.s, vm.uc, []
    m = Machine(lay_out(), lambda at: 0, **how)
    m.vm, m.stop, m.seconds = vm, uc.emu_stop, 5000
    m.regs.update(held['regs'])
    m.chips = {chip: dict(regs) for chip, regs in held['chips'].items()}
    m.active = {'windows': {4}, 'mode': 1, 'out': 1}
    m.regs.update({m2.SCRATCH0: 0xc0000102, m2.CNTRL: 0x00030a00, m3.WHY_AT: 0x33333333})
    m.regs.update(clocks or {})
    m.look()
    m.us = 1_000_000
    for name in ('__efi_entry_check', '__efi_exit_check', 'puts', 'printf', 'mocha_touch_platform_init', 'mocha_touch_decoder_init',
                 'mocha_touch_decoder_evidence', 'efi_gop_register'):
        vm.intercept(name, lambda *_: 0)
    vm.intercept('mocha_touch_platform_stage', lambda *_: 17)
    pages = WINDOWS_PAGES

    def add(base, high, size, memory):
        added.append((base, size))
        return 0x80000009 if any(pages[p][0] == base for p in refused) else 0
    vm.intercept('efi_add_memory_map', add)
    vm.run(s['mocha_touch_init'])                # the same order as in the firmware, see check_panel()
    hw, ours, mine = s['mocha_touch_hw'], s['mocha_reset_pmc'], s[PAGES_AT]
    slots = dict(clocks=hw + 4, keys=hw + 8, touch=hw, pmc=ours, power=ours + 12, **{p: mine + 4 * i for i, p in enumerate(OURS_AT)})
    for p in m3.TOUCH_PAGES:
        vm.put(slots[p], pages[p][0])
        if touch:
            vm.run(s['mocha_touch_add_mmio'], (slots[p], pages[p][1]))
    known = len(added)
    require(vm.run(s[GOP]) == 0 and added[known:] == [pages[p][:2] for p in OURS_AT], f'pages registered: {added[known:]}')
    for p in (m2.CAR, m2.PMC):
        uc.mem_map(p, 0x1000)
    vm.put(m2.RTC, 1000)
    vm.put(m2.CAR + 0x10, m2.CLOCKS_L)
    require(vm.run(s['efi_reset_system_init']) == 0, 'the start of ResetSystem')
    for p in (m2.CAR, m2.PMC):
        uc.mem_unmap(p, 0x1000)
    asked = touch and 'clocks' not in refused
    listed = [p for p in pages if p not in refused and (touch or p not in m3.TOUCH_PAGES) and (asked or p != 'power')]
    require(vm.get(s['nwin']) == len(listed), f'{vm.get(s["nwin"])} pages in the list, not {len(listed)}')
    vm.run(s['efi_variables_boot_exit_notify'])
    vm.run(s[DETACH])
    rt = s['efi_runtime_services']
    vm.crc(rt)
    require(vm.get(rt + 64) == s[SERVICE] and vm.get(rt + 40) == s['winprobe_set_virtual_address_map'], 'detached run-time slots')
    old, alias, delta = vm.base, 0xa1000000, 0
    n = (s['__efi_runtime_stop'] - old + 4095) // 4096
    where = {p: pages[p][0] for p in pages}
    if moved:
        maps = [desc.pack(5, 0, old, alias, n, 1 << 63 | 8), desc.pack(6, 0, board.POOL, 0x30000000, 1, 1 << 63 | 8)]
        for p in listed:                         # neighbours in one entry, as U-Boot joins them
            if p in missing or p in ('pmc', 'controller output') and {'pmc': 'power', 'controller output': 'controller'}[p] in listed:
                continue
            two = p == 'power' or p == 'controller' and 'controller output' in listed
            maps.append(desc.pack(11, 0, pages[p][0] & ~4095, pages[p][2] & ~4095, 2 if two else 1, 1 << 63 | 1))
        if order:
            maps = [maps[i] for i in order(len(maps))]
        uc.mem_write(board.DESC, b''.join(maps))
        require(vm.run(vm.get(rt + 40), (len(maps) * desc.size, desc.size, 1, board.DESC)) == 0, 'the board SetVirtualAddressMap failed')
        uc.mem_map(alias, 4096 * n)
        uc.mem_write(alias, bytes(uc.mem_read(old, 4096 * n)))
        uc.mem_unmap(old, vm.image_size)
        delta, rt = alias - old, vm.get(s['systab'] + alias - old + 56)
        vm.crc(rt)
        whole = not set(missing) & set(listed)
        got = {p: vm.get(slots[p] + delta) for p in pages}
        require(got == {p: pages[p][2] * whole if p in listed else pages[p][0] if p in m3.TOUCH_PAGES else 0 for p in pages}, f'moved slots {got}')
        listed = listed if whole else []
        where = {p: pages[p][2] for p in pages}
    target = vm.get(rt + 64)
    require(target == s[SERVICE] + delta, 'ResetSystem slot after the map')
    display = [0]
    if 'power' in listed:
        power = types.SimpleNamespace(bus=bus, log=m3.Log())
        connect = types.SimpleNamespace(mmio_map=uc.mmio_map, emu_stop=lambda: m.end('power off'))
        m3.connect(connect, where['power'] & ~4095, power)
    for p in listed:
        if p == 'power':
            continue
        physical, virtual = pages[p][0] & ~4095, where[p] & ~4095
        if p == 'timer' and not timer_runs:      # always the same number
            uc.mem_map(virtual, 0x1000)
            continue

        def read(_, offset, size, base, p=p):
            display[0] += p in OURS_AT
            try:
                require(size == 4, f'{size} bytes read at {base + offset:#x}')
                return m.read(base + offset)
            except (screen.Stopped, SystemExit, Exception) as e:
                m.failed = m.failed or e
                uc.emu_stop()
                return 0

        def write(_, offset, size, value, base, p=p):
            display[0] += p in OURS_AT
            try:
                require(size == 4, f'{size} bytes written at {base + offset:#x}')
                m.us += 0 if timer_runs else 1_000_000       # then only the order can be looked at
                m.write(base + offset, value)
            except (screen.Stopped, SystemExit, Exception) as e:
                m.failed = m.failed or e
                uc.emu_stop()
        uc.mmio_map(virtual, 0x1000, read, physical, write, physical)
    spans = sorted((s[f] + delta, s[f] + delta + symbols[f][2]) for f in (SERVICE, 'efi_reset_system'))
    around = [(old + delta, spans[0][0]), (spans[0][1], spans[1][0]), (spans[1][1], old + delta + 4096 * n)]

    def outside(_, a, *__):
        m.failed = m.failed or screen.Stopped(f'ResetSystem runs at {a:#x}')
        uc.emu_stop()

    def written(_, __, a, *___):
        m.failed = m.failed or screen.Stopped(f'ResetSystem writes to {a:#x}')
        uc.emu_stop()
    uc.hook_add(UC_HOOK_MEM_WRITE, written, begin=old + delta, end=old + delta + 4096 * n - 1)
    for a, b in around:                          # a range the wrong way round would mean everything
        if a < b:
            uc.hook_add(UC_HOOK_CODE, outside, begin=a, end=b - 1)
    m.us += 1000
    begin = m.us
    from unicorn import UcError
    for r, v in zip(board.REGS, (kind, 0, 0, 0)):
        uc.reg_write(r, v)
    uc.reg_write(board.UC_ARM_REG_SP, board.SCRATCH + 0xf000)
    uc.reg_write(board.UC_ARM_REG_LR, board.RETURN)
    try:
        uc.emu_start(target, board.RETURN, timeout=300_000_000)
    except UcError as e:
        raise m.failed or screen.Stopped(f'ResetSystem: {e} at {uc.reg_read(UC_ARM_REG_PC):#x}') from None
    if m.failed:
        raise m.failed
    if not m.over:
        require(uc.reg_read(UC_ARM_REG_PC) == board.RETURN, 'ResetSystem: no end')
        m.over = 'returned'
    return m, begin, display[0]


def windows_ends(work, image, symbols, tree):
    """Every way out of Windows on the linked code: the panel goes down first, then ResetSystem of the third version does what it did."""
    m = started(image, symbols, tree, m4.STATES[0])
    held = dict(regs=dict(m.regs), chips=m.chips)
    clock = {n: screen.CAR + screen.CLOCK_ON[number // 32] for n, number in (('controller', screen.DISP1), ('link 0', screen.DSIA), ('link 1', screen.DSIB))}
    number = {'controller': screen.DISP1, 'link 0': screen.DSIA, 'link 1': screen.DSIB}
    off = lambda n: {clock[n]: held['regs'][clock[n]] & ~(1 << number[n] % 32)}
    into = lambda n: {(at := screen.CAR + screen.IN_RESET[number[n] // 32]): held['regs'][at] | 1 << number[n] % 32}
    asleep, no_black, only_supplies = {}, dict(picture=False), dict(picture=False, links=False)

    def one(name, kind, rules, left=None, **how):
        """rules: what judge() is asked; None: the panel is left alone. left: the end, if it is not the usual one."""
        bus = m3.PowerBus(mask=0x21)
        r, begin, display = windows_end(work, held, kind, bus=bus, **how)
        want = left or ('power off' if kind == m2.SHUTDOWN else 'reset')
        require(r.over == want, f'{name}: {r.over}, not {want}')
        writes = pmc_writes(r, begin)
        ran = 5000 + int(r.us) // 1000000
        note = m2.NOTE_WINDOWS | (1 if ran - 1000 < m2.QUICK_SECONDS else 0)
        expected = [(a, v) for k, a, v, _ in m3.with_note(note)if k == 'w'] if want == 'reset' and kind != m2.SHUTDOWN else [
            (a, v) for k, a, v, _ in m3.with_note(m2.NOTE_OFF) if k == 'w'] if want == 'reset' else []
        require(writes == expected, f'{name}: {[(hex(a), hex(v)) for a, v in writes]}')
        if kind == m2.SHUTDOWN and want == 'power off':
            require(bus.chips == {m3.FIRST: {m3.DEV_CTRL: 0}, m3.SECOND_PAGE: {m3.INT3_MASK: 0x21 | m3.VBUS}}, f'{name}: the power chip {bus.chips}')
        seen = [e for e in r.events if e[0] >= begin and e[1] != 'end']
        broken = model.judge(r.events, begin, **rules) if rules is not None else [f'the panel sees {seen}'] if seen or display else []
        require(not broken, f'{name}: {broken}')
        return name, dict(ends=r.over, panel_goes_down='only its supplies' if rules is only_supplies else 'in the vendor\'s order' if rules is asleep else 'without black, but asleep' if rules is no_black else 'no',
                          takes_ms=round((r.us - begin) / 1000, 1) if how.get('timer_runs', True) else 'only the order was looked at'), model.story(r.events, begin)
    jobs = []
    for name, kind in (('cold', m2.COLD), ('warm', m2.WARM), ('platform', m2.PLATFORM), ('shutdown', m2.SHUTDOWN)):
        jobs.append(lambda n=name, k=kind: one(n, k, asleep))
        jobs.append(lambda n=name, k=kind: one(n + ', before Windows has given its addresses', k, asleep, moved=False))
    for name, kind in (('restart', m2.WARM), ('shutdown', m2.SHUTDOWN)):
        for what, how, rules in (
                ('the entries of the map in another order', dict(order=lambda n: range(n - 1, -1, -1)), asleep),
                ('the links never say that they are idle', dict(idle_after=None), asleep),
                ('the links never say that a command is out', dict(sent_after=None), asleep),
                ('both, and the timer stands still', dict(idle_after=None, sent_after=None, timer_runs=False), asleep),
                *((f'{n}: clock off', dict(clocks=off(n)), no_black if n == 'controller' else only_supplies) for n in number),
                *((f'{n}: in reset', dict(clocks=into(n)), no_black if n == 'controller' else only_supplies) for n in number),
                *((f'page of {p} refused', dict(refused=(p,)), None) for p in OURS_AT)):
            jobs.append(lambda n=f'{name}, {what}', k=kind, r=rules, h=how: one(n, k, r, **h))
        for p in WINDOWS_PAGES:
            if p not in ('pmc', 'controller output'):
                jobs.append(lambda p=p, n=name, k=kind: one(f'{n}, page of {p} missing from Windows\' map', k, None, left='returned', missing=(p,)))
    jobs.append(lambda: one('restart, touch pages not registered', m2.WARM, None, touch=False))
    done = together(jobs)
    require(len({n for n, *_ in done}) == len(jobs), 'two cases with one name')
    return dict(cases={n: r for n, r, _ in done}, panel_at_a_restart=next(p for n, _, p in done if n == 'warm'),
                panel_at_a_shutdown=next(p for n, _, p in done if n == 'shutdown'))


def starts(image, symbols, tree):
    """The panel goes to sleep before the start-up of the display switches it off, whatever the boot loader left."""
    def one(state, **how):
        m = started(image, symbols, tree, state, **how)
        begin = next(e[0] for e in m.events if e[1:] == ['step', 'display'])
        return model.judge(m.events, begin, ends=False), model.story(m.events, begin)
    jobs = [lambda s=s: one(s) for s in m4.STATES]
    jobs += [lambda h=h: one(m4.STATES[0], **h) for h in (dict(idle_after=None), dict(sent_after=None), dict(idle_after=None, sent_after=None))]
    done = together(jobs)
    require(all(broken == [] for broken, _ in done), f'at the start: {[b for b, _ in done if b][:1]}')
    return dict(states=len(m4.STATES), with_links_that_do_not_answer=3, panel=done[0][1])


def before(image, symbols, tree):
    """What the fourth version, which is in the boot partition, breaks at its start and when the menu goes to Android."""
    old = (FOURTH / 'firmware.bin').read_bytes(), m3.nm_symbols((FOURTH / 'firmware.nm').read_text())

    def start():
        m = started(*old, tree, m4.STATES[0])
        return model.judge(m.events, next(e[0] for e in m.events if e[1:] == ['step', 'display']), ends=False)

    def menu():
        m = started(*old, tree, m4.STATES[0])
        m.vm.put(m.vm.s['mocha_start_android'], 0x80b60000)
        m.vm.put(m.vm.s['mocha_start_note'], 0)
        m.regs.update({m2.SCRATCH0: 0xc0000102, m2.CNTRL: 0x00030a00, 0x70000804: 0x00114011})
        begin = finish(m, 'mocha_menu', extra=dict(button_get_by_label=lambda *_: 1, mocha_menu_card=lambda *_: 1, mocha_menu_ram=lambda *_: 200))
        require(m.over == 'reset', 'the menu of the fourth version')
        return model.judge(m.events, begin)
    a, b = together([start, menu])
    require(a and b, 'the fourth version breaks no rule')
    return dict(at_its_start=a, when_the_menu_starts_android=b)


def faults(image, symbols, tree):
    """panel_off.h with one thing wrong, compiled and put in place of the linked function: each has to be noticed."""
    text = (HERE / 'panel_off.h').read_text()
    cases = {
        'the backlight stays on': ('\tpanel_pin_low(at, PIN_LIGHT);\n', ''),
        'the windows stay on': ('\twritel(0, &out->win.win_opt);\n', ''),
        'black is not asked for': ('\twritel(GENERAL_UPDATE | WIN_A_UPDATE | WIN_B_UPDATE | WIN_C_UPDATE, &dc->cmd.state_ctrl);\n', ''),
        'one frame of black': ('#define PANEL_BLACK_MS\t50', '#define PANEL_BLACK_MS\t17'),
        'the controller goes on': ('\twritel(CTRL_MODE_STOP << CTRL_MODE_SHIFT, &dc->cmd.disp_cmd);\n\twritel(0, &out->disp.disp_win_opt);\n', ''),
        'the links stop in the middle of a frame': ('#define PANEL_STOP_MS\t34', '#define PANEL_STOP_MS\t2'),
        'the links go on sending pictures': ('writel(readl(&link->dsi_ctrl) & ~DSI_CONTROL_VIDEO_ENABLE, &link->dsi_ctrl);', ';'),
        'the links stay off': ('\tpanel_link_power(at, DSI_POWER_CONTROL_ENABLE);\n', ''),
        'a command right after the link is on': (('\tat->wait(at->timer, 5);\n', ''), ('\t\tat->wait(at->timer, 1);\n\t\twritel(DSI_HOST', '\t\twritel(DSI_HOST')),
        'no commands but pictures': ('\t\twritel(DSI_CONTROL_LANES(0) | DSI_CONTROL_HOST_ENABLE, &link->dsi_ctrl);\n', ''),
        'commands at high speed': ('DSI_HOST_CONTROL_CS | DSI_HOST_CONTROL_ECC,', 'DSI_HOST_CONTROL_CS | DSI_HOST_CONTROL_ECC | DSI_HOST_CONTROL_HS,'),
        'one link only': ('for (i = 0; i < 2; i++) {\n\t\tlink = &((struct dsi_ctlr *)at->dsi[i])->misc;\n\t\twritel(MIPI_DSI_DCS_SHORT_WRITE',
                          'for (i = 0; i < 1; i++) {\n\t\tlink = &((struct dsi_ctlr *)at->dsi[i])->misc;\n\t\twritel(MIPI_DSI_DCS_SHORT_WRITE'),
        'no "display off"': ('\tpanel_command(at, MIPI_DCS_SET_DISPLAY_OFF);\n', ''),
        'no "sleep"': ('\tpanel_command(at, MIPI_DCS_ENTER_SLEEP_MODE);\n', ''),
        'the other order': None,
        '10 ms from "display off" to "sleep"': ('at->wait(at->timer, 100);', 'at->wait(at->timer, 10);'),
        '15 ms of falling asleep': ('at->wait(at->timer, 150);', 'at->wait(at->timer, 15);'),
        'the links stay on': ('\tat->wait(at->timer, 150);\n\tpanel_link_power(at, 0);\n', '\tat->wait(at->timer, 150);\n'),
        'the panel is not reset': ('\tpanel_pin_low(at, PIN_RESET);\n', ''),
        'VSP before VSN': None,
        'VSN stays on': ('\tpanel_pin_low(at, PIN_VSN);\n', ''),
        'VSP stays on': ('\tpanel_pin_low(at, PIN_VSP);\n', ''),
        '1 ms between the supplies': ('at->wait(at->timer, 10);', 'at->wait(at->timer, 1);'),
        'supplies off, but no sleep': None,
    }
    swap = {'the other order': ('MIPI_DCS_SET_DISPLAY_OFF', 'MIPI_DCS_ENTER_SLEEP_MODE'), 'VSP before VSN': ('panel_pin_low(at, PIN_VSN)', 'panel_pin_low(at, PIN_VSP)')}
    place = {n: v[0] for n, v in symbols.items()}
    room = 0x20800000                            # not used by the emulator

    def one(name):
        with tempfile.TemporaryDirectory(prefix='mocha-fault-', dir=os.environ.get('MOCHA_TMP', '/var/tmp')) as tmp:
            tmp = Path(tmp) / 'triad-r7/x'
            tmp.mkdir(parents=True)
            for link in ('touch-efi', 'touch-platform'):
                (tmp.parent.parent / link).symlink_to(ROOT / link)
            shutil.copyfile(HERE / 'mocha_panel.h', tmp / 'mocha_panel.h')
            source, changed = (HERE / 'panel.c').read_text(), text
            if name in swap:
                a, b = swap[name]
                require(text.count(a) == text.count(b) == 1, f'{name}: not there once')
                changed = text.replace(a, '@').replace(b, a).replace('@', b)
            elif name == 'supplies off, but no sleep':
                old = '\tpanel_sleep(&at);\n\tpanel_supplies_off(&at);\n}\n\nstatic struct'
                require(source.count(old) == 1, name)
                source = source.replace(old, '\tpanel_supplies_off(&at);\n}\n\nstatic struct')
            else:
                for old, new in cases[name] if isinstance(cases[name][0], tuple) else (cases[name],):
                    require(text.count(old) == (3 if name == '1 ms between the supplies' else 1), f'{name}: {text.count(old)} places')
                    changed = changed.replace(old, new)
            (tmp / 'panel.c').write_text(source)
            (tmp / 'panel_off.h').write_text(changed)
            fw.compile_object('common/.main.o.cmd', tmp / 'panel.c', tmp / 'panel.o', ('-I' + str(LINKS.parent), '-Wno-error'))
            names = ['efi_reset_system', 'efi_runtime_services', 'efi_update_table_header_crc32', 'mocha_touch_add_mmio', 'mocha_touch_hw',
                     'mocha_touch_mapping', 'udelay']
            fw.run([d4.pfx + 'ld', '--gc-sections', '-e', MENU_OFF, '-u', MENU_OFF, f'-Ttext={room:#x}', *(f'--defsym={n}={place[n]:#x}' for n in names),
                    '--defsym=__real_efi_gop_register=0', '--defsym=__real_efi_runtime_detach=0', '-o', tmp / 'fault.elf', tmp / 'panel.o'])
            fw.run([d4.pfx + 'objcopy', '-O', 'binary', '-j', '.text', tmp / 'fault.elf', tmp / 'fault.bin'])
            rows = [line.split() for line in fw.run([d4.pfx + 'nm', tmp / 'fault.elf']).splitlines()]
            code, at = (tmp / 'fault.bin').read_bytes(), next(int(r[0], 16) for r in rows if r[-1] == MENU_OFF)
        try:
            m = started(image, symbols, tree, m4.STATES[0])
            uc = m.vm.uc
            uc.mem_map(room, 0x10000)
            uc.mem_write(room, code)
            veneer = room + 0x8000               # udelay is out of reach of a direct call from here
            jump = struct.pack('<2I', 0xe51ff004, place['udelay'])
            uc.mem_write(veneer, jump)
            m.vm.s['a faulty one'] = at
            begin = finish(m, 'a faulty one')
            m.end('reset')
            return name, model.judge(m.events, begin)
        except screen.Stopped as e:
            return name, [str(e)]
    found = dict(together([lambda n=n: one(n) for n in cases]))
    missed = [n for n, broken in found.items() if not broken]
    require(not missed, f'not noticed: {missed}')
    return found


def check_panel(funcs, raw, nm):
    """The new code on the linked image: where it is, who calls it, and what the part that runs under Windows consists of."""
    rows = [f for f in (line.split() for line in nm.splitlines()) if len(f) == 3]
    at = {f[2]: (int(f[0], 16), f[1]) for f in rows}
    require(all(sum(f[2] == n for f in rows) == 1 for n in OURS), 'names')
    lo, hi = at['__efi_runtime_start'][0], at['__efi_runtime_stop'][0]
    require([n for n in sorted(OURS) if lo <= at[n][0] < hi] == sorted((SERVICE, PAGES_AT)) and at[PAGES_AT][0] <= hi - 20, 'what is in the run-time image')
    require(raw[at[PAGES_AT][0] - BASE:][:20] == bytes(20), 'the pages in the image')
    callers = {n: ab.callers_of(funcs, n) for n in (MENU_SLEEP, MENU_OFF, GOP, DETACH, 'efi_gop_register', 'efi_runtime_detach', SERVICE, 'efi_reset_system')}
    require(callers[MENU_SLEEP] == ['tegra_dsi_bridge_probe'] and callers[MENU_OFF] == ['mm_off', 'mm_reset_with'] and
            callers[GOP] == ['efi_init_obj_list'] and callers['efi_gop_register'] == [GOP] and callers['efi_runtime_detach'] == [DETACH] and
            len(callers[DETACH]) == 1 and callers[SERVICE] == [] and callers['efi_reset_system'] == [SERVICE], f'callers: {callers}')
    order = [x for x in re.findall(r'<(\w+)>', ' '.join(i[3] for i in funcs['efi_init_obj_list'] if i[2] == 'bl')) if x in (GOP, 'mocha_touch_init', 'efi_reset_system_init')]
    require(order == ['mocha_touch_init', GOP, 'efi_reset_system_init'], f'order of the registrations: {order}')
    body = funcs[SERVICE]
    end = next(i for i, x in enumerate(body) if x[2] == '.word')
    code = body[:end]
    require(not any(re.fullmatch(r'blx?|svc|smc|hvc|mcr\w*|mrc\w*|mrrc\w*|msr|mrs|cps\w*|wf[ei]', x[2]) for x in code), 'instructions of the run-time part')
    jumps = [x for x in code if re.fullmatch(r'b(?!x|ic|f)\w*', x[2])]
    out = [x for x in jumps if not re.search(rf'<{SERVICE}(\+0x[0-9a-f]+)?>', x[3])]
    require(out and all('<efi_reset_system>' in x[3] for x in out) and not any(x[2].startswith('bx') for x in code), 'jumps of the run-time part')
    used = {x[0] + 8 + int(m[1]) for x in code for m in [re.search(r'\[pc, #(\d+)\]', x[3])] if m}
    literals = [struct.unpack_from('<I', raw, a - BASE)[0] for a in sorted(used)]
    moved = sorted(v for v in literals if BASE <= v < at['__bss_end'][0])
    require(moved == sorted(at[n][0] for n in ('mocha_touch_hw', 'mocha_touch_mapping', PAGES_AT)), f'addresses in the run-time part: {[hex(v) for v in literals]}')
    require(not any('pc' in re.sub(r'\[pc, #\d+\]', '', x[3]) and x[2] != 'pop' for x in code), 'the run-time part works out an address')
    old = m3.nm_symbols((FOURTH / 'firmware.nm').read_text())
    was, now = addresses((FOURTH / 'firmware.bin').read_bytes(), old), addresses(raw, m3.nm_symbols(nm))
    rest = list(now)
    for x in NEW_ADDRESSES:
        require(x in rest, f'not among the addresses that SetVirtualAddressMap changes: {x}')
        rest.remove(x)
    require(rest == was and len(now) <= m2.sr.FIXUP_LIMIT, 'addresses that SetVirtualAddressMap changes')
    return dict(callers=callers, order_of_the_registrations=order, run_time_part=dict(
        instructions=len(code), calls=['efi_reset_system, as its last step'], privileged=[], constants=[hex(v) for v in literals],
        addresses_to_be_moved=['mocha_touch_hw', 'mocha_touch_mapping', PAGES_AT]),
        addresses_changed_by_set_virtual_address_map=dict(this_version=len(now), fourth_version=len(was), room_for=m2.sr.FIXUP_LIMIT),
        runtime_image=dict(bytes=hi - lo, fourth_version=old['__efi_runtime_stop'][0] - old['__efi_runtime_start'][0], last_page=hex(hi - 1 & ~4095),
                           last_page_fourth_version=hex(old['__efi_runtime_stop'][0] - 1 & ~4095)))


# ---- everything together ----

def check_display(image, symbols, tree):
    """The checks of the fourth version on the start-up of the display. Its rules begin with the reset: the two commands that put the panel to
    sleep before are taken out of what they look at. One fault it makes on purpose is none any more: left out, the reset of the links
    does no harm, because they have stopped sending when the panel went to sleep."""
    judge, faults_of_four, gone = screen.judge, m4.made_wrong, []

    def still_wrong(*args):
        cases = faults_of_four(*args)
        gone.extend(c for c in cases if c[0] == 'the links are not put in reset')
        return [c for c in cases if c not in gone]
    screen.judge, m4.made_wrong = (lambda events: judge(model.awake(events))), still_wrong
    try:
        found = m4.check_display(image, symbols, tree)
        (_, spoilt, _), = gone
        without = together([lambda: m4.one_start(spoilt, symbols, tree, m4.STATES[0])])[0]
    finally:
        screen.judge, m4.made_wrong = judge, faults_of_four
    require(without['broken'] == [], f'without the reset of the links: {without["broken"]}')
    return found


def new_limits(old):
    """The limits of the fourth version, brought up to what it has shown on the board since, and those of the panel's sleep."""
    changed = {
        'WHY the screen was garbled is inferred, not shown':
            f'Why the screen was garbled with the third version is inferred. The fourth version started from the boot partition without that fault (../{FIELDS["installed"].name}).',
        'The menu runs on every default start.':
            'The menu runs on every default start. If this start-up hung, Android would not come up either. That is what a start from RAM has to show before anything is written.'}
    out = []
    for text in old:
        hit = [k for k in changed if text.startswith(k)]
        out.append(changed.pop(hit[0]) if hit else text)
    require(not changed, f'limits that are gone: {list(changed)}')
    return ['Why the pictures stay and the screen flickers is inferred from what the firmware does and the vendor\'s kernel does not (README.md). Whether this version cures it shows only on the '
            'tablet. A ghost that is already there fades with time; it does not go at once.',
            'Only ends that pass through this firmware put the panel to sleep: the menu, and Windows\' ResetSystem. Holding the power key until the tablet goes off, an empty '
            'battery, a stop screen that hangs, or a hang of Windows cut the panel as before. So do the errors of U-Boot\'s own boot manager, which resets the board itself.',
            'That Windows has stopped drawing and that nothing else touches the display when it calls ResetSystem is expected, not known. A graphics driver that switches the display clocks off is '
            'noticed by their clock and reset bits; then only the supplies go down in order.',
            'If switching off from the menu fails, the screen stays dark; the menu goes on and starts Android after its countdown.',
            'The ends take about 0.4 s longer than before, and so does the start of the display.',
            *out]


def build(work):
    m3.bus_layout()                              # once, for every process that comes from this one
    lay_out()
    result, files = m3.build(work)
    image, nm = files['firmware.bin'], files['firmware.nm'].decode()
    symbols, tree = m3.nm_symbols(nm), files['board-touch.dtb']
    panel = check_panel(ab.objdump_functions(work / 'firmware.elf'), image, nm)
    display = check_display(image, symbols, tree)
    began, menu, windows = starts(image, symbols, tree), menu_ends(image, symbols, tree), windows_ends(work, image, symbols, tree)
    old, wrong = before(image, symbols, tree), faults(image, symbols, tree)
    link, ran = result['link'], FOURTH_RECEIPT['link']
    plain, last = json.loads(json.dumps(result)), json.loads(json.dumps(FOURTH_RECEIPT))
    places = [{k: r['decision']['emulation']['kernel_section'].pop(k) for k in ('firmware_bytes', 'android_page', 'android_kernel')} for r in (plain, last)]
    moved = [{k: int(str(v), 0) for k, v in p.items()} for p in places]
    require([moved[0][k] - moved[1][k] for k in ('android_page', 'android_kernel')] == [4096, 4096] and
            0 < moved[0]['firmware_bytes'] - moved[1]['firmware_bytes'] <= 8192, f'where Android\'s kernel is: {places}')
    same = [k for k in ('card', 'calls', 'decision', 'menu', 'windows_did_not_start', 'main_loop', 'windows_ends', 'register_pages') if plain[k] == last[k]]
    require(set(same) >= {'card', 'decision', 'menu', 'windows_did_not_start', 'main_loop'}, f'only these are as in the fourth version: {same}')
    require(tree == (FOURTH / 'board-touch.dtb').read_bytes(), 'the board tree')
    new = dict(
        schema='mocha-ap-desk4-merge-link/5', status=result.pop('status'),
        sources={str((HERE / n).relative_to(ROOT)): sha(HERE / n) for n in SOURCES},
        pinned={str(p.relative_to(ROOT)): sha(p) for p in {**m2.PINNED, **m3.PINNED, **m4.PINNED, **PINNED}}, assets=result.pop('assets'),
        baseline=result.pop('baseline'), first_version=result.pop('first_version'), second_version=result.pop('second_version'),
        fourth_version=dict(receipt=str((M4DIR / 'receipt.json').relative_to(ROOT)), raw_sha256=ran['raw_sha256'], in_the_boot_partition_since='2026-12-24',
                            same_objects=[n for n in ran['objects'] if link['objects'][n] == ran['objects'][n]], results_equal_on_this_link=same,
                            only_other_numbers_in_decision=dict(this_version=places[0], fourth_version=places[1]),
                            breaks=old),
        sources_changed=built, taken_out_of_the_names_for_mem_top_2_and_cpu_freq_1020_2=sorted(RUN_TIME),
        number_of_run_time_addresses_in_mem_top_2='three more than there, see panel.code; the rest of its result is as in its receipt',
        link=dict(link, added_to_baseline=[*link['added_to_baseline'], 'panel_off.o'], wrapped=[*link['wrapped'], 'efi_gop_register', 'efi_runtime_detach'],
                  replaced={**ran['replaced'], 'dsi.o': 'dsi.c with display.patch and sleep.patch', 'mocha_touch_map.o': f'the same source with MAX_WINDOWS {PLACES}'}),
        panel=dict(code=panel, at_the_start=began, ends_of_the_menu=menu, ends_of_windows=windows, made_wrong_on_purpose=wrong),
        display=display, card=result.pop('card'), calls=result.pop('calls'), decision=result.pop('decision'), menu=result.pop('menu'),
        windows_did_not_start=result.pop('windows_did_not_start'), main_loop=result.pop('main_loop'), windows_ends=result.pop('windows_ends'),
        register_pages=result.pop('register_pages'), desk4=result.pop('desk4'), limits=new_limits(m4.new_limits(result.pop('limits'))), outputs=result.pop('outputs'))
    for k in ('schema', 'sources', 'pinned', 'link'):
        result.pop(k)
    require(not result and new['fourth_version']['same_objects'] == ['start', 'card', 'reset', 'panel'],
            f"left over: {list(result)}; same objects {new['fourth_version']['same_objects']}")
    return new, files


class Linked(Exception):
    pass


def quick(target):
    """Only the link, for --emulate."""
    link = fw.link

    def stop(work, inputs, name, extra_wrap=()):
        got = link(work, inputs, name, extra_wrap)
        if name == 'desk4':
            for ending in ('elf', 'bin'):
                shutil.copyfile(work / f'desk4.{ending}', target / f'firmware.{ending}')
            raise Linked
        return got
    fw.link = stop
    with tempfile.TemporaryDirectory(prefix='mocha-ap-merge5-', dir=os.environ.get('MOCHA_TMP', '/var/tmp')) as tmp, contextlib.redirect_stdout(sys.stderr):
        try:
            m3.build(Path(tmp))
        except Linked:
            return
    require(False, 'no link')


def emulate(kept, part):
    import handoff_check as hc
    m3.bus_layout()
    lay_out()
    image, symbols, tree = (kept / 'firmware.bin').read_bytes(), hc.board.syms(kept / 'firmware.elf'), (FOURTH / 'board-touch.dtb').read_bytes()
    parts = dict(code=lambda: check_panel(ab.objdump_functions(kept / 'firmware.elf'), image, fw.run([d4.pfx + 'nm', '-n', '--defined-only', kept / 'firmware.elf'])),
                 display=lambda: check_display(image, symbols, tree), start=lambda: starts(image, symbols, tree), menu=lambda: menu_ends(image, symbols, tree),
                 windows=lambda: windows_ends(kept, image, symbols, tree), before=lambda: before(image, symbols, tree),
                 faults=lambda: faults(image, symbols, tree), list=lambda: m3.check_list(image, symbols, 5))
    return {n: check() for n, check in parts.items() if part in (None, n)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--quick', metavar='DIR')
    ap.add_argument('--emulate', metavar='DIR')
    ap.add_argument('--part', choices=('code', 'display', 'start', 'menu', 'windows', 'before', 'faults', 'list'))
    args = ap.parse_args()
    sys.path[:0] = [str(ROOT / 'windows-desktop/touch-board'), str(ROOT / 'windows-desktop')]
    if args.quick:
        return quick(Path(args.quick))
    if args.emulate:
        return print(json.dumps(emulate(Path(args.emulate), args.part), indent=1))
    with tempfile.TemporaryDirectory(prefix='mocha-ap-merge5-', dir=os.environ.get('MOCHA_TMP', '/var/tmp')) as tmp, contextlib.redirect_stdout(sys.stderr):
        result, files = build(Path(tmp))
    text = json.dumps(result, indent=2) + '\n'
    if args.verify:
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        require(OUT.is_dir() and {p.name: p.read_bytes() for p in OUT.iterdir()} == files, 'output directory differs')
        shown = result['panel']
        print('OK: the checks of the versions before hold on this link; the panel goes to sleep at %d starts, %d ends of the menu and %d of Windows; '
              '%d faults made on purpose are noticed; raw %s' % (shown['at_the_start']['states'] + shown['at_the_start']['with_links_that_do_not_answer'],
                                                                 len(shown['ends_of_the_menu']['cases']), len(shown['ends_of_windows']['cases']),
                                                                 len(shown['made_wrong_on_purpose']), result['link']['raw_sha256'][:16]))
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
