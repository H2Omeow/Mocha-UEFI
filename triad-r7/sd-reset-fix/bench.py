"""The test machine: Windows 15035 PE from a USB disk, four processors, and a blank SD card behind the TF card's host driver.

QEMU only. The SD host is the model that booted the card's Windows before (build/mocha15035-storage/pio-1m/
enterprise-fixed-driver/board-2g/model): registers at 0x700b0400 as on the board, but interrupt 42 instead of 51. Its
ACPI device is ../../windows-desktop/sdmmc3-driver/SDC3.asl with that one number changed; the clock and GPIO registers
which the methods of that table read are two reserved pages of RAM here.
"""
import contextlib
import fcntl
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lab = load('mocha_pe_lab', TRIAD / 'qemu-halext-timer/run.py')
need, run = lab.need, lab.run                                    # run: one of the project's own copies of wimlib, mtools and so on
LAB = lab.HERE
QEMU = ROOT / 'build/mocha15035-storage/pio-1m/enterprise-fixed-driver/board-2g/model/qemu-system-arm'
QEMU_SHA = '1b58a3f41863d1415181059fd2117bc910d5e7c6521765f21c7049d325139d41'
SDC3 = ROOT / 'windows-desktop/sdmmc3-driver/SDC3.asl'
CARD_SYSTEM = ROOT / 'build/windows-triad-r7/card-wifi-1/read1/SYSTEM'      # a copy of the registry on the card
CARD_SYSTEM_SHA = '0b98a17aba3da70fd57acfcd977b2f91498035db57756f0881cfa309c18d3598'
STORE = 'mochasd3.inf_arm_472901d8424ccce8'
CLOCK = '2026-11-29T12:00:00'
CARD_BYTES = 122138624 * 512                                     # as the real card; the file is sparse
SDHC = 0x700b0400
CLOCK_REGISTER, PIN = 0x600061bc, 0x6000d534                     # both in RAM here
NT_BYTES, BUGCHECK_DATA, MODULES, BUGCHECK = 0x5bb000, 0x20e2a0, 0x20d438, 0xf392c     # ntoskrnl 15035: size, KiBugCheckData, PsLoadedModuleList, KeBugCheckEx; all exported
FIRMWARE_TAIL = r'''
#undef winprobe_install_acpi
/* ---- QEMU only from here on ---- */
phys_addr_t board_get_usable_ram_top(phys_size_t total_size)
{
	return 0xc0100000;	/* the end of the second RAM bank; the first one ends below the SD host's registers */
}
efi_status_t winprobe_install_acpi(struct winprobe_acpi *acpi, struct efi_event **timer_event)
{
	static const u32 page[] = { 0x60006000, 0x6000d000 };	/* RAM in the place of the clock and GPIO registers */

	for (int i = 0; i < ARRAY_SIZE(page); i++) {
		if (efi_add_memory_map(page[i], EFI_PAGE_SIZE, EFI_RESERVED_MEMORY_TYPE) != EFI_SUCCESS)
			return EFI_OUT_OF_RESOURCES;
		memset((void *)(ulong)page[i], 0, EFI_PAGE_SIZE);
	}
	*(vu_long *)0x600061bc = 32;	/* PLLP, 816 MHz / (32 + 2) = 24 MHz */
	*(vu_long *)0x6000d504 = 4;	/* PV2 is a GPIO, */
	*(vu_long *)0x6000d534 = 4;	/* an input, and high: a card is present */
	return qemu_publisher(acpi, timer_event);
}
'''


def sha(data):
    return hashlib.sha256(data).hexdigest()


def firmware(work):
    """../qemu-halext-timer's firmware for four processors with the SD host in its DSDT. A shutdown really stops this
    machine; a restart, as after a crash, does not, so the two cannot be mixed up."""
    build, reset = load('mocha_build_fw', LAB / 'build_fw.py'), load('shutdown_repro', LAB / 'shutdown_repro.py').RESET_C
    asl, end = SDC3.read_text(), '    }\n}\n'
    device = asl[asl.index('        Device (SDC3)'):asl.rindex(end)]
    need(device.count('{ 51 }') == 1 and build.CPU_ASL.endswith(end), 'SDC3.asl or CPU_ASL')
    build.CPU_ASL = build.CPU_ASL[:-len(end)] + device.replace('{ 51 }', '{ 42 }') + end
    choice = '\tu8 line = reset_type == EFI_RESET_SHUTDOWN ? 1 : 2;\n'
    need(reset.count(choice) == 1, 'shutdown code')
    reset = reset.replace(choice, '\tu8 line = 1;\n\n\tif (reset_type != EFI_RESET_SHUTDOWN)\n\t\tfor (;;)\n\t\t\t;\n')
    build.HERE = work                                            # its output goes there, not into its own folder
    (work / 'park.S').write_bytes((LAB / 'park.S').read_bytes())
    source = build.smp4_source((build.OLD / 'firmware-src/cmd/mocha_winacpi.c').read_text(), work)
    built = build.build(work, 'sd', '#define winprobe_install_acpi qemu_publisher\n' + source + FIRMWARE_TAIL + reset)
    need((work / 'park-boot.bin').read_bytes() == (LAB / 'park-boot.bin').read_bytes(), 'park-boot.bin')
    return work / 'fw-sd/u-boot.bin', built['acpi_source_sha256']


def program(work, source):
    """A console program for the guest, without a C runtime."""
    sys.path.insert(0, str(ROOT / 'touch-platform'))
    from verify_wdk import LLVM
    env = dict(os.environ, LD_LIBRARY_PATH=os.pathsep.join(str(LLVM / p) for p in ('lib/x86_64-linux-gnu', 'lib/llvm-18/lib')))
    go = lambda *a: subprocess.run([str(x) for x in a], env=env, cwd=work, check=True)
    names = re.search(r'\bIN .*\n\nenum', source.read_text(), re.S)[0]
    (work / 'kernel32.def').write_text('LIBRARY kernel32.dll\nEXPORTS\n' + ''.join(f' {n}\n' for n in re.findall(r'(\w+)\([^()]*\);', names)))
    go(LLVM / 'bin/lld-link-18', '/lib', '/machine:arm', '/def:kernel32.def', '/out:kernel32.lib')
    go(LLVM / 'bin/clang-18', '--target=thumbv7-pc-windows-msvc', '-Os', '-ffreestanding', '-fno-stack-protector', '-c', source, '-o', 'program.obj')
    exe = work / (source.stem + '.exe')
    go(LLVM / 'bin/lld-link-18', '/machine:arm', '/subsystem:console,10.00', '/entry:start', '/nodefaultlib', '/dynamicbase', '/nxcompat', f'/out:{exe.name}', 'program.obj', 'kernel32.lib')
    return exe


def graft(old, a, new, b):
    values = [dict(key=old.value_key(v), t=old.value_value(v)[0], value=old.value_value(v)[1]) for v in old.node_values(a)]
    if values:
        new.node_set_values(b, values)
    for child in old.node_children(a):
        graft(old, child, new, new.node_add_child(b, old.node_name(child)))


def register(system):
    """The card's own entries for its package 0.2.1.0, and nothing else, in the PE: Windows then configures the host by itself."""
    hivex, node, db = lab.hivex_module(), lab.hive_node, 'DriverDatabase\\'
    card, pe = hivex.Hivex(str(CARD_SYSTEM)), hivex.Hivex(str(system), write=True)
    now = [pe.value_value(v)[1] for v in pe.node_values(node(pe, 'Select')) if pe.value_key(v) == 'Current'][0]
    for parent, name, source in ((db + 'DriverPackages', STORE, db + 'DriverPackages\\' + STORE), (db + 'DriverInfFiles', 'oem2.inf', db + 'DriverInfFiles\\oem2.inf'),
                                 ('ControlSet%03d\\Services' % int.from_bytes(now[:4], 'little'), 'mochasd3', 'ControlSet001\\Services\\mochasd3')):
        top, found = node(pe, parent), node(card, source)
        need(top and found and pe.node_get_child(top, name) is None, f'{parent}\\{name}')
        graft(card, found, pe, pe.node_add_child(top, name))
        if name == 'mochasd3':                                   # the card also has two older packages
            pe.node_set_value(pe.node_get_child(top, name), dict(key='Owners', t=7, value='oem2.inf\0\0'.encode('utf-16le')))
    ids = pe.node_get_child(node(pe, db + 'DeviceIds'), 'ACPI') or pe.node_add_child(node(pe, db + 'DeviceIds'), 'ACPI')
    need(pe.node_get_child(ids, 'MOCH0003') is None, 'the device ID exists in the PE')
    pe.node_set_value(pe.node_add_child(ids, 'MOCH0003'), dict(key='oem2.inf', t=3, value=bytes.fromhex('01ff0000')))
    pe.commit(str(system))


def test_signing(folder, volume):
    """Test signing on, as the Windows on the card has it."""
    bcd = folder / 'bcd'
    bcd.write_bytes((lab.MEDIA / 'efi/microsoft/boot/bcd').read_bytes())
    hive = lab.hivex_module().Hivex(str(bcd), write=True)
    manager = lab.hive_node(hive, 'Objects\\{9dea862c-5cdd-4e70-acc1-f32b344d4795}\\Elements\\23000003')
    loader = hive.value_value(hive.node_values(manager)[0])[1].decode('utf-16le').strip('\0')
    elements = lab.hive_node(hive, f'Objects\\{loader}\\Elements')
    entry = hive.node_get_child(elements, '16000049') or hive.node_add_child(elements, '16000049')
    hive.node_set_value(entry, dict(key='Element', t=3, value=b'\1'))
    hive.commit(str(bcd))
    run('mcopy', '-o', '-i', volume, bcd, '::/efi/microsoft/boot/bcd')


def prepare(folder, driver, inf, cat, programs, script):
    """The USB disk of one guest: the original PE with this driver in the place where the card has it."""
    folder.mkdir()
    lab.GUEST, done = script, []

    def also(prog, *a, **k):
        r = run(prog, *a, **k)
        if prog == 'wimlib-imagex' and a[0] == 'update' and not done:
            done.append(1)
            hive, store = folder / 'SYSTEM', f'System32/DriverStore/FileRepository/{STORE}/'
            hive.write_bytes(run('wimlib-imagex', 'extract', a[1], '1', '/Windows/System32/config/SYSTEM', '--to-stdout').stdout)
            register(hive)
            files = {store + 'MOCHASD3.INF': inf, 'INF/oem2.inf': inf, store + 'mochasd3.cat': cat,
                     'System32/CatRoot/{F750E6C3-38EE-11D1-85E5-00C04FC295EE}/oem2.cat': cat, store + 'mochasd3.sys': driver, 'System32/drivers/mochasd3.sys': driver}
            add = [(hive, 'System32/config/SYSTEM')] + [(exe, 'System32/' + exe.name) for exe in programs]
            for i, (target, data) in enumerate(files.items()):
                (folder / f'file{i}').write_bytes(data)
                add.append((folder / f'file{i}', target))
            run('wimlib-imagex', 'update', a[1], '1', input=''.join(f'add "{p}" "/Windows/{t}"\n' for p, t in add).encode())
        if prog == 'mcopy' and str(a[-1]).endswith('efi/microsoft/boot/bcd'):
            test_signing(folder, a[1])
        return r
    lab.run = also
    try:
        return lab.prepare(folder, False)[0]
    finally:
        lab.run = run


def my_turn():
    """Wait until fewer than three guests run on this computer, those of other work included, and there is room for one more:
    it takes up to 2.4 GB. The lock is that of ../wifi-start-fix/chain_test.py. One asks at a time and has ten seconds to start its own."""
    lock = open('/var/tmp/mocha-guests.lock', 'w')
    fcntl.flock(lock, fcntl.LOCK_EX)
    while True:
        running = 0
        for name in Path('/proc').glob('[0-9]*/comm'):
            try:
                running += name.read_text().startswith('qemu-system-arm')
            except OSError:                                      # it has just ended
                pass
        if running < 3 and int(re.search(r'MemAvailable:\s+(\d+)', Path('/proc/meminfo').read_text())[1]) >> 10 > 3500:
            break
        time.sleep(2)
    threading.Timer(10, lock.close).start()


class Debugger:
    """The gdb port of a guest. Connecting stops the machine, and it stays so when the connection ends. Never touch the
    interrupt controller through it: this QEMU then dies, because no processor is asking."""

    def __init__(self, folder):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(30)
        self.sock.connect(str(folder / 'gdb'))
        self.stream = self.sock.makefile('rb')

    def close(self):
        self.stream.close()
        self.sock.close()

    def send(self, text):
        self.sock.sendall(b'$%s#%02x' % (text.encode(), sum(text.encode()) % 256))

    def told(self):
        text = b''
        while (c := self.stream.read(1)) != b'#':
            need(c, 'the gdb port was closed')
            text = b'' if c == b'$' else text + c
        self.stream.read(2)
        self.sock.sendall(b'+')
        return text.decode()

    def ask(self, text):
        self.send(text)
        return self.told()

    def do(self, *texts):
        for text in texts:
            need(self.ask(text) == 'OK', 'the gdb port refused ' + text)

    def write(self, at, data):
        """Physical memory, the SD host's registers included."""
        self.do('Qqemu.PhyMemMode:1', f'M{at:x},{len(data):x}:{data.hex()}', 'Qqemu.PhyMemMode:0')

    def run_to(self, at):
        """Let all processors run until one reaches this kernel address. Its number, and its registers r0 to r15."""
        self.do(f'Z0,{at:x},2')
        stop = self.ask('vCont;c')
        self.do(f'z0,{at:x},2')
        raw = bytes.fromhex(self.ask('g')[:128])
        regs = [int.from_bytes(raw[i:i + 4], 'little') for i in range(0, 64, 4)]
        need(stop.startswith('T05thread:') and regs[15] == at, f'stopped elsewhere: {stop} {regs[15]:#x}')
        return int(stop[10:].split(';')[0], 16), regs

    def run_others(self, held, seconds):
        """Every processor but this one goes on for a while."""
        self.send('vCont' + ''.join(f';c:{n:x}' for n in range(1, 5) if n != held))
        time.sleep(seconds)
        self.sock.sendall(b'\3')
        need(self.told().startswith('T02'), 'the guest did not stop')


class Machine:
    """One running guest. The QEMU monitor looks and stops, the gdb port writes to registers."""

    def __init__(self, folder, image, fw, cards):
        """cards: {node name: raw file}; the first one is in the slot."""
        my_turn()
        self.folder, self.image, self.kernel, self.began = folder, image, None, time.monotonic()
        lib = ROOT / '.deps/qemu/sysroot/usr'
        args = [QEMU, '-L', lib / 'share/qemu', '-name', 'Mocha SD reset test', '-msg', 'timestamp=on', '-machine',
                'virt,gic-version=2,highmem=off,secure=on,lab-sdhci=on,lab-sdhci-split-ram=on', '-cpu', 'cortex-a15', '-accel', 'tcg', '-m', '2048', '-smp', '4',
                *(x for p in ('sd-spec-version=3', 'capareg=0x376cd080', 'x-lab-tegra124-compat=on', 'x-wp-pin-low=on') for x in ('-global', 'generic-sdhci.' + p)),
                '-nodefaults', '-nic', 'none', '-monitor', 'none', '-display', 'none', '-action', 'reboot=shutdown,shutdown=pause', '-rtc', f'base={CLOCK},clock=vm', '-S',
                '-qmp', 'unix:ctl,server=on,wait=off', '-gdb', 'unix:gdb,server=on,wait=off', '-serial', 'file:serial.log', '-trace', 'file=trace.log',
                '-device', 'bochs-display,romfile=,addr=1', '-device', 'usb-ehci,id=ehci,addr=2', '-device', 'usb-kbd,id=keyboard,bus=ehci.0,port=1,usb_version=2',
                '-drive', f'file={image},format=raw,id=ntpe,if=none,cache=writethrough', '-device', 'usb-storage,bus=ehci.0,port=3,id=ntpeusb,drive=ntpe,serial=NTPELOG,removable=off',
                *(x for node, file in cards.items() for x in ('-blockdev', f'driver=raw,node-name={node},file.driver=file,file.filename={file}')),
                '-device', f'sd-card,id=slot,bus=sd-bus,drive={next(iter(cards))},x-exact-csd-v2-size=on', '-device', f'loader,file={fw},addr=0x40200000,cpu-num=0,force-raw=on',
                '-device', f"loader,file={LAB / 'park-boot.bin'},addr=0xbff00000,cpu-num=1,force-raw=on", *(x for n in (2, 3) for x in ('-device', f'loader,addr=0xbff00000,cpu-num={n}'))]
        self.log = (folder / 'qemu.log').open('wb')
        self.vm = subprocess.Popen(list(map(str, args)), cwd=folder, stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log,
                                   env=dict(os.environ, LD_LIBRARY_PATH=f'{lib}/lib/x86_64-linux-gnu:{lib}/lib', TMPDIR=str(folder)))
        self.sock = socket.socket(socket.AF_UNIX)
        until = time.monotonic() + 20
        while True:
            try:
                self.sock.connect(str(folder / 'ctl'))
                break
            except (FileNotFoundError, ConnectionRefusedError):
                need(self.vm.poll() is None and time.monotonic() < until, 'QEMU did not start: ' + (folder / 'qemu.log').read_text()[-1500:])
                time.sleep(.1)
        self.sock.settimeout(30)
        self.call = lab.Monitor(self.sock).call
        for event in ('sdhci_send_command', 'sdhci_set_inserted', 'sdhci_response4', 'sdhci_response16'):
            self.call('trace-event-set-state', name=event, enable=True, **{'ignore-unavailable': True})
        self.call('cont')

    def close(self):
        try:
            if self.vm.poll() is None:
                self.call('quit')
                self.vm.wait(timeout=15)
        except (EOFError, OSError, RuntimeError, subprocess.TimeoutExpired):
            pass
        finally:
            lab.stop(self.vm)
            self.sock.close()
            self.log.close()

    def seconds(self):
        return round(time.monotonic() - self.began, 1)

    def line(self, text, processor=0):
        return str(self.call('human-monitor-command', **{'command-line': text, 'cpu-index': processor})).strip()

    def words(self, at, count=1, size='w', command='x'):
        """Kernel memory, or physical memory with xp; None for each word that is not there. About once in 250 times a processor cannot
        see the kernel just then, so the next one is asked."""
        for processor in range(4):
            rows = self.line(f'{command} /{count}{size}x {at:#x}', processor).splitlines()
            told = [int(x, 16) for row in rows for x in re.findall(r' (0x[0-9a-f]+)', row.partition(':')[2])]
            if len(told) == count:
                return told
        return [None] * count

    def word(self, at, size='w'):
        return self.words(at, 1, size)[0]

    def register(self, offset, size='w'):
        return self.words(SDHC + offset, 1, size, 'xp')[0]

    @contextlib.contextmanager
    def still(self):
        """The machine stands still inside the block."""
        self.call('stop')
        debugger = Debugger(self.folder)
        try:
            yield debugger
        finally:
            debugger.close()
            self.call('cont')

    def pull(self, debugger):
        """The card leaves the slot. The machine must stand still."""
        debugger.write(PIN, bytes(4))
        self.call('blockdev-remove-medium', id='slot')

    def insert(self, node):
        with self.still() as debugger:
            debugger.write(PIN, b'\4\0\0\0')
        self.call('blockdev-insert-medium', id='slot', **{'node-name': node})

    def file(self, name):
        r = run('mcopy', '-i', str(self.image) + '@@1048576', '::/' + name, '-', check=False)
        return r.stdout if r.returncode == 0 else b''

    def picture(self, path):
        from PIL import Image
        self.call('screendump', filename=str(self.folder / 'screen.ppm'))
        with Image.open(self.folder / 'screen.ppm') as f:
            f.save(path)

    def crashed(self):
        """[code, four words] once Windows has left them in KiBugCheckData; the machine itself would only stand still. An address in ntoskrnl reads nt+offset."""
        if not self.kernel:                                      # it lies somewhere else in every start; look below every processor that is in its code
            for place in (int(x, 16) for x in re.findall(r'R15=([0-9a-f]{8})', self.line('info registers -a'))):
                for base in range(place & ~0xfff, max(place - NT_BYTES, 0x80000000), -4096):
                    head = self.word(base, 'h')
                    if head == 0x5a4d and (pe := self.word(base + 60)) is not None and self.word(base + pe + 80) == NT_BYTES:
                        self.kernel = base
                    if head in (0x5a4d, None):
                        break
        if self.kernel and self.word(self.kernel + BUGCHECK_DATA):
            words = [w or 0 for w in self.words(self.kernel + BUGCHECK_DATA, 5)]
            return [f'nt+{w - self.kernel:#x}' if 0 <= w - self.kernel < NT_BYTES else f'{w:#x}' for w in words]

    def modules(self):
        """[(name, base, size)] of everything Windows has loaded into the kernel."""
        found, head = [], self.kernel + MODULES
        at = head
        while (at := self.word(at)) not in (head, None, 0):
            base, _, size, _, _, length, text = self.words(at + 0x18, 7)       # DllBase, EntryPoint, SizeOfImage, FullDllName, BaseDllName
            if length:
                found.append((bytes(self.words(text, length & 0xffff, 'b')).decode('utf-16le').lower(), base, size))
        return found

    def module(self, name):
        """Where Windows has loaded this kernel module."""
        for found, base, _ in self.modules():
            if found == name:
                return base
        raise RuntimeError(name + ' is not loaded')

    def calls(self):
        """The calls that had not returned yet on the processor that crashed, the innermost first: the return addresses on its stack."""
        modules = self.modules()
        for sp in re.findall(r'R13=([0-9a-f]{8})', self.line('info registers -a')):
            found, stack = [], []
            for at in range(int(sp, 16), int(sp, 16) + 0x3000, 128):           # up to its end; the page after it is not there
                stack += (part := self.words(at, 32))
                if None in part:
                    break
            for word in stack:
                for name, base, size in modules:
                    if word and word & 1 and base < word < base + size:
                        a, b = self.words(word - 5, 2, 'h')
                        if None not in (a, b) and (a & 0xf800 == 0xf000 and b & 0xd000 == 0xd000 or b & 0xff87 == 0x4780):      # BL, or BLX register
                            found.append(f'{name.removesuffix(".sys").removesuffix(".exe")}+{word - 1 - base:#x}')
            if any(x.startswith('ntoskrnl+') and 0 < int(x[9:], 16) - BUGCHECK < 64 for x in found):
                return found
        return []

    def port(self):
        """Where sdport.sys keeps all that it knows about the slot."""
        return self.word(self.word(self.module('sdport.sys') + 0xd2a0) - 8)

    def on_both_lists(self):
        """Is a request on the list of active requests, while its own link says that it is on that of the free ones?"""
        slot = self.port()
        first = self.word(slot + 0xb60)
        return first != slot + 0xb60 and self.word(first) == slot + 0xb58

    def port_log(self, many=60):
        """What sdport.sys has noted about its own work, the newest last: a tag and three words each. It keeps the last 256."""
        slot = self.port()
        index, mask, at = self.words(slot + 0xcf8, 3)
        rows = [self.words(at + (index + k & mask) * 16, 4) for k in reversed(range(many))]
        return [' '.join([(row[0] or 0).to_bytes(4, 'little').decode('ascii', 'replace')] + [f'{w or 0:08x}' for w in row[1:]]) for row in rows]
