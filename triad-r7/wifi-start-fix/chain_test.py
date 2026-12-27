#!/usr/bin/python3 -B
"""Do the host driver, function 2 and function 1 start together under Windows 15035? Asked in QEMU, host only.

Private copies of the original 15035 ARM32 PE boot side by side, with four processors. The registers of the host driver
lead to a made-up controller and chip (chip_model.c); everything else is real: Windows, its sdport.sys and sdbus.sys,
and our drivers. Windows configures all three itself from the card's own database entries, as on the board.
  A  old host, old function 2        as on the board: function 2 must fail with 0xC00000BB
  B  new host, old function 2        only the clock is repaired: function 2 must fail by itself
  C  new host, new F2, new F1        all must start; again after Windows' own WLAN filter (nwifi) has been put on
                                     function 1, and again after function 1 has been switched off and on
  D  as C, but the chip never moves a data block and nobody says so: Windows must stay usable and function 1 must say why
  F  as C, then Windows' own WLAN service searches for networks: it must find the two that the chip makes up; again after
     function 1 has been switched off and on under the running service, and after the radio was off and on in Windows
  G  as F, but function 1 reports its radio as switched off until the chip runs, as it did before: after function 1 was off
     and on the service must refuse to search
  E  as D, but the host driver finishes a request that sdport has given up, as it did before: Windows must crash
Every guest but E has to shut down in the normal way. No more than three guests run on this computer at once, those of
others included. --write creates chain-test.json once; --verify runs again and
compares. --try A C runs some and prints everything.
"""
import argparse
import concurrent.futures
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
sys.path.insert(0, str(HERE))
import chip                                                     # noqa: E402
start_fix = chip.load('mocha_start_fix_build', HERE / 'build.py')
store = chip.load('mocha_wifi_store_test', TRIAD / 'wifi-card-1/store_test.py')
sys.path.insert(0, str(ROOT / 'touch/package'))
from package import signer                                      # noqa: E402
lab, need, sha, HOST, F2 = store.lab, store.need, store.sha, store.HOST, store.F2
RUN = lab.run                                                   # prepare() puts a wrapper in its place, once for every case
RESULT = HERE / 'chain-test.json'
F1 = dict(store='mochawlan.inf_arm_39855a0198d4d649', oem='oem7', sys='MochaWlan.sys', service='MochaWlan', payload='05',
          files={'MochaWlan.inf': 'e07be9811bba0977b1f69783f65b8d7ea276ce8138c61879719adacd1d1fac63',
                 'MochaWlan.cat': 'bb2fa3a6bbb0dc59ee4fdd2a4fa8b131a8d1f9dfad19c0ca6e7628b6bfd6421b'})
CARD_DRIVERS = store.CARD_SYSTEM.with_name('DRIVERS')
CARD_DRIVERS_SHA = '38917423d08db6082659c8ba7ed3675d43c257bf31f000eb4feb4c025ca9be4b'
CASES = {'F': ('new', 'new', 'new'), 'G': ('new', 'new', 'before'), 'C': ('new', 'new', 'new'), 'D': ('stuck', 'new', 'new'), 'A': ('old', 'old', None), 'B': ('new', 'old', None),
         'E': ('stuck-before', 'new', 'new')}                   # host, function 2, function 1; the longest first
AT_ONCE = 3                                                     # one guest takes up to 2.4 GB
REFUSED = '0x80342002'                                          # ERROR_NDIS_DOT11_POWER_STATE_INVALID
RADIO = {'wifi-ndis/attrs.c': ('phys[i].bHardwarePhyState=TRUE;', 'phys[i].bHardwarePhyState=s->radioPresent;'),           # G: now, and before
         'wifi-ndis/oids.c': ('case OID_DOT11_HARDWARE_PHY_STATE:return boolean(io,TRUE);', 'case OID_DOT11_HARDWARE_PHY_STATE:return boolean(io,s->radioPresent&&!s->removed);'),
         'wifi-ndis/station.c': ('state.bHardwarePhyState=TRUE;', 'state.bHardwarePhyState=s->radioPresent&&!s->removed;')}
RADIO_BEFORE = 'bea3cc6b608052f439a703829dadd29a3a1b96ab96444109e57d4b56f24f9347'       # that file, as it was built before this repair
GIVEN_UP = '    if (type != SdResetTypeAll) {', '    if (active) MochaCompleteLocked(s, active, interrupted, oldIrql);'       # E does without what lies between
NT_BYTES, BUGCHECK_DATA = 0x5bb000, 0x20e2a0                    # ntoskrnl 15035: size, and the exported KiBugCheckData
FILTER = '{E475CF9A-60CD-4439-A75F-0079CE0E18A1}'               # nwifi, as netnwifi.inf calls it
NWIFI = {'System32/drivers/nwifi.sys': '68b1af9ed80f158cf8cece2adf76a65ed181f605683673b6cc46a443648653ee',      # the full system's WLAN filter, which the PE lacks
         'INF/netnwifi.inf': '3f4e6f9676fe67cdfba562875785156fc757434cd78d7cc6dded558c5867f755'}
SERVICE = {'System32/' + name: want for name, want in {         # Windows' WLAN service and what it needs, likewise
    'wlansvc.dll': '441b8923be9d44fdc0dd8136356a2580bcf93d462319e424dae58410f2dba91c', 'wcmsvc.dll': '62e6730d940061001e25d2cb438ebd144cbe3ff7a25650b4f5192b4e034a954c',
    'wcmcsp.dll': 'fe797c6000f1918399330167f6f4740f0968d48c72cdf621e22562a75ac36497', 'wlanapi.dll': '4bb4eff35c531222601864c38e1065ba27aaa5f8a0427ea06195806a919c7555',
    'wlanmsm.dll': 'c031320c57e9ef84f3a9e5434cdf38e75880a2d867aabf4714a3cd10b42078a4', 'wlansec.dll': '9fcf87f076678c3b876f466a792f33dac219068b8956b3ee139cc62b11b0bee0',
    'onex.dll': '0021c4faa985fb4633c1e1ee46bc31a394f6b99e0b616d07711a607e2cddcc6e', 'dmcmnutils.dll': 'e6999861564fede850becf5172ccbd43117882075386393606fc3b9a1e1b7244',
    'mdmregistration.dll': '1db3f68d7f7956624cbaf9ec41b8e2db680e5c417fc849d203b437d5f9b58a95', 'WiFiDisplay.dll': '0054b2cd6608394730e37943fe0dfab68c8067fd7f8309819eb6ddfaed01368d'}.items()}
SERVICE.update({f'L2Schemas/{name}.xsd': want for name, want in {                 # without them the service ends with error 6 (0x800C0006)
    'WLAN_profile_v1': '7ccdfc7472d975d1c7fa5dc0602f358a13eb482e777a6709ef862802b72f5789', 'WLAN_profile_v2': '435376424a688c476c123ffb3411404848fc382d9539c13b2737872969cbebec',
    'WLAN_profile_v3': '43285b3f7a6d3dc6b68625fbeb3706bfb71a4ef138e6c247e89b8add63582b16', 'WLAN_policy_v1': 'c2bee943bda1e4e8597110ed125864579b1d540524ce73d1ccdb693539f5cf86',
    'WLANAP_profile_v1': '71778cdd0b4a86441235e3f76212293059a48ad7ee080590a082f99cdccead73', 'OneX_v1': 'aaad31c5a36c00040705a332473ae665c0fd3912d56a47ef25faffaa92515eee',
    'WFD_profile_v1': '14f9994006a0a13997cead69199c64ff02e0713639943ab3f5980aae5304ba67', 'WFD_LEGACY_profile_v1': '7311785fbb23e7062922b07504d8aea284f3b441bbd7cc7b57704a9dd42b163d'}.items()})
F2_ID = 'SD\\VID_02D0&PID_4354&FN_2'
GUEST = r'''@echo off
wpeinit
set "D="
for %%d in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do if exist %%d:\MOCHACI.TAG set "D=%%d:"
if not defined D goto :off
cd /d "%D%\"
set "K=HKLM\SYSTEM\CurrentControlSet"
reg query %K%\Control /v SystemStartOptions > INFO.TXT
if @CASE@==D call :filter
if @CASE@==E call :filter
if @CASE@==F call :search
if @CASE@==G call :search
call :look
if @CASE@==F goto :radio
if @CASE@==G goto :radio
if not @CASE@==C goto :down
echo AGAIN with=nwifi >> INFO.TXT
call :filter
call :look
sdstat again >> INFO.TXT
call :look
goto :down
:radio
sdstat again >> INFO.TXT
call :look
wlanlook >> INFO.TXT 2>&1
if @CASE@==G goto :down
wlanlook off >> INFO.TXT 2>&1
wlanlook >> INFO.TXT 2>&1
wlanlook on >> INFO.TXT 2>&1
wlanlook >> INFO.TXT 2>&1
call :look
:down
copy /y X:\Windows\INF\setupapi.dev.log SETUP.LOG >nul 2>&1
echo DOWN>DONE.TXT
:off
wpeutil shutdown
ping -n 1000 127.0.0.1 >nul 2>&1
exit

:look
for /l %%i in (1,1,@ROUNDS@) do (
  reg query %K%\Enum\SD /s /v @WANT@ >nul && goto :seen
  ping -n 3 127.0.0.1 >nul 2>&1
)
:seen
ping -n 3 127.0.0.1 >nul 2>&1
sdstat >> INFO.TXT
reg query %K%\Enum\SD /s >> INFO.TXT 2>&1
reg query HKLM\SYSTEM\MochaChipModel >> INFO.TXT 2>&1
goto :eof
:search
for /l %%i in (1,1,@ROUNDS@) do (
  reg query %K%\Enum\SD /s /v @WANT@ >nul && goto :up
  ping -n 3 127.0.0.1 >nul 2>&1
)
:up
call :filter
net start wlansvc >> INFO.TXT 2>&1
wlanlook >> INFO.TXT 2>&1
goto :eof
:filter
netcfg -v -l X:\Windows\INF\netnwifi.inf -c s -i ms_nativewifip >> INFO.TXT 2>&1
reg query "%K%\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}" /s /v FilterList >> INFO.TXT 2>&1
goto :eof
'''
STARTED = 'MochaStartStep 2>nul | find "0x10"'
FAILED = 'MochaStartResult 2>nul | find "REG_DWORD" | find /v "0x0"'


def tool(work):
    """sdstat.exe and wlanlook.exe, built like devstat.exe."""
    plain = subprocess.run
    env = dict(os.environ, LD_LIBRARY_PATH=os.pathsep.join(str(store.LLVM / p) for p in ('lib/x86_64-linux-gnu', 'lib/llvm-18/lib')))
    go = lambda *a: plain([str(x) for x in a], env=env, cwd=work, check=True)
    for name in ('sdstat', 'wlanlook'):
        go(store.LLVM / 'bin/clang-18', '--target=thumbv7-pc-windows-msvc', '-Os', '-ffreestanding', '-fno-stack-protector', '-Wno-inconsistent-dllimport',
           '-c', HERE / f'{name}.c', '-o', f'{name}.obj')
    for dll, names in (('cfgmgr32', ('CM_Locate_DevNodeW', 'CM_Get_DevNode_Status', 'CM_Get_DevNode_PropertyW', 'CM_Get_Device_ID_ListW', 'CM_Disable_DevNode',
                                     'CM_Enable_DevNode', 'CM_Open_DevNode_Key')),
                       ('advapi32', ('RegDeleteValueW',)), ('kernel32', ('GetStdHandle', 'GetCommandLineW', 'WriteFile', 'ExitProcess', 'Sleep')),
                       ('wlanapi', ('WlanOpenHandle', 'WlanEnumInterfaces', 'WlanScan', 'WlanGetAvailableNetworkList', 'WlanGetNetworkBssList',
                                   'WlanQueryInterface', 'WlanSetInterface'))):
        (work / f'{dll}.def').write_text(f'LIBRARY {dll}.dll\nEXPORTS\n' + ''.join(f' {n}\n' for n in names))
        go(store.LLVM / 'bin/lld-link-18', '/lib', '/machine:arm', f'/def:{dll}.def', f'/out:{dll}.lib')
    for name, libs in (('sdstat', ('cfgmgr32.lib', 'advapi32.lib')), ('wlanlook', ('wlanapi.lib',))):
        go(store.LLVM / 'bin/lld-link-18', '/machine:arm', '/subsystem:console,10.00', '/entry:start', '/nodefaultlib', '/dynamicbase', '/nxcompat',
           '/ignore:4217', f'/out:{name}.exe', f'{name}.obj', *libs, 'kernel32.lib')


def register(system, drivers, packages):
    """The card's own entries for these packages, and nothing else, in the PE. Windows keeps those of function 1, which
    is not needed to start the system, in DRIVERS; its service comes with the installation."""
    hivex, node, db = lab.hivex_module(), lab.hive_node, 'DriverDatabase\\'
    cards = {True: hivex.Hivex(str(store.CARD_SYSTEM)), False: hivex.Hivex(str(CARD_DRIVERS))}
    pes = {True: hivex.Hivex(str(system), write=True), False: hivex.Hivex(str(drivers), write=True)}
    now = [pes[True].value_value(v)[1] for v in pes[True].node_values(node(pes[True], 'Select')) if pes[True].value_key(v) == 'Current'][0]
    services = 'ControlSet%03d\\Services' % int.from_bytes(now[:4], 'little')

    def copy(critical, parent, name, source):
        card, pe = cards[critical], pes[critical]
        above, _, last = parent.rpartition('\\')
        top = node(pe, parent) or (node(pe, above) and pe.node_add_child(node(pe, above), last))
        found = node(card, source)
        need(top and found and pe.node_get_child(top, name) is None, f'{parent}\\{name}')
        store.graft(card, found, pe, pe.node_add_child(top, name))
    for package in packages:
        critical = package is not F1
        bus, name = {'oem4': 'ACPI\\MOCH0001', 'oem6': F2_ID, 'oem7': F2_ID[:-1] + '1'}[package['oem']].split('\\')
        for parent, key in ((db + 'DriverPackages', package['store']), (db + 'DriverInfFiles', package['oem'] + '.inf'), (f'{db}DeviceIds\\{bus}', name)):
            copy(critical, parent, key, f'{parent}\\{key}')
        if critical:
            copy(critical, services, package['service'], 'ControlSet001\\Services\\' + package['service'])
    if F1 in packages:
        text = lambda key, t, value: dict(key=key, t=t, value=(value + '\0').encode('utf-16le'))
        pes[True].node_set_values(pes[True].node_add_child(node(pes[True], services), 'NativeWifiP'), [
            text('ImagePath', 2, 'system32\\DRIVERS\\nwifi.sys'), text('Group', 1, 'NDIS'),
            *(dict(key=k, t=4, value=bytes([v, 0, 0, 0])) for k, v in (('ErrorControl', 1), ('Start', 3), ('Type', 1)))])
    for hive, path in ((pes[True], system), (pes[False], drivers)):
        hive.commit(str(path))


def wlan_service(system, software, full):
    """The WLAN service and its connection manager as the full system registers them; both wait until somebody starts them."""
    hivex, node = lab.hivex_module(), lab.hive_node
    theirs, pe, soft = hivex.Hivex(str(full)), hivex.Hivex(str(system), write=True), hivex.Hivex(str(software), write=True)
    now = [pe.value_value(v)[1] for v in pe.node_values(node(pe, 'Select')) if pe.value_key(v) == 'Current'][0]
    services, groups = node(pe, 'ControlSet%03d\\Services' % int.from_bytes(now[:4], 'little')), node(soft, 'Microsoft\\Windows NT\\CurrentVersion\\Svchost')
    for name, group in (('wlansvc', 'LocalSystemNetworkRestricted'), ('Wcmsvc', 'LocalServiceNetworkRestricted')):
        need(pe.node_get_child(services, name) is None, name + ' is in the PE already')
        new = pe.node_add_child(services, name)
        store.graft(theirs, node(theirs, 'ControlSet001\\Services\\' + name), pe, new)
        pe.node_set_value(new, dict(key='Start', t=4, value=bytes([3, 0, 0, 0])))
        members = [soft.value_value(v)[1].decode('utf-16le').rstrip('\0') for v in soft.node_values(groups) if soft.value_key(v) == group][0]
        soft.node_set_value(groups, dict(key=group, t=7, value=f'{members}\0{name}\0\0'.encode('utf-16le')))
    pe.commit(str(system)), soft.commit(str(software))


def package_files(package, driver):
    """{path in the PE: bytes}: INF and CAT as they lie on the card, with this driver file. Windows copies the driver of
    function 1 into place when it installs it."""
    out, folder = {}, f"System32/DriverStore/FileRepository/{package['store']}/"
    for name, want in package['files'].items():
        data = (store.PAYLOAD / package['payload'] / name).read_bytes()
        need(sha(data) == want, 'not the file on the card: ' + name)
        out[folder + name] = data
        out['INF/' + package['oem'] + '.inf' if name.endswith('.inf') else
            'System32/CatRoot/{F750E6C3-38EE-11D1-85E5-00C04FC295EE}/' + package['oem'] + '.cat'] = data
    out[folder + package['sys']] = driver
    if package is not F1:
        out['System32/drivers/' + package['sys']] = driver
    return out


def prepare(args):
    case, work, files, rounds = args
    folder = work / case
    folder.mkdir()
    host, f2, f1 = CASES[case]
    text = GUEST.replace('@ROUNDS@', str(rounds if f1 else 3)).replace('@WANT@', FAILED if host.startswith('stuck') else STARTED)
    lab.GUEST, plain, done = text.replace('@CASE@', case), RUN, []

    def run(prog, *a, **k):
        r = plain(prog, *a, **k)
        if prog == 'wimlib-imagex' and a[0] == 'update' and not done:
            done.append(1)
            hives = [folder / 'SYSTEM', folder / 'DRIVERS'] + [folder / 'SOFTWARE'] * (case in 'FG')
            for hive in hives:
                hive.write_bytes(plain('wimlib-imagex', 'extract', a[1], '1', '/Windows/System32/config/' + hive.name, '--to-stdout').stdout)
            packages = [(HOST, files['host-' + host]), (F2, files['f2-' + f2])] + ([(F1, files['f1-' + f1])] if f1 else [])
            register(*hives[:2], [p for p, _ in packages])
            if case in 'FG':
                wlan_service(hives[0], hives[2], work / 'FULL-SYSTEM')
            add = [(work / f'{t}.exe', f'System32/{t}.exe') for t in ('sdstat', 'wlanlook')] + [(hive, 'System32/config/' + hive.name) for hive in hives]
            wanted = {target: data for p, driver in packages for target, data in package_files(p, driver).items()}
            wanted.update({target: files[target] for target in (*(NWIFI if f1 else ()), *(SERVICE if case in 'FG' else ()))})
            for i, (target, data) in enumerate(wanted.items()):
                (folder / f'file{i}').write_bytes(data)
                add.append((folder / f'file{i}', target))
            plain('wimlib-imagex', 'update', a[1], '1', input=''.join(f'add "{p}" "/Windows/{t}"\n' for p, t in add).encode())
        if prog == 'mcopy' and str(a[-1]).endswith('efi/microsoft/boot/bcd'):
            test_signing(folder, plain, a[1])
        return r
    lab.run = run
    return case, lab.prepare(folder, False)[0]


def test_signing(folder, plain, volume):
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
    plain('mcopy', '-o', '-i', volume, bcd, '::/efi/microsoft/boot/bcd')


class Watch(lab.Monitor):
    """Sees a crash by the code that Windows leaves in KiBugCheckData; the machine itself would only stand still."""
    kernel = stop_code = stop_words = None

    def line(self, text):
        return str(super().call('human-monitor-command', **{'command-line': text})).strip()

    def word(self, at, size='w'):
        told = self.line(f'x /1{size}x {at:#x}').split()[-1]
        return int(told, 16) if told.startswith('0x') else None

    def find_kernel(self):
        """ntoskrnl lies somewhere else in every start; look below every processor that is in its code."""
        for place in (int(x, 16) for x in re.findall(r'R15=([0-9a-f]{8})', self.line('info registers -a'))):
            for base in range(place & ~0xfff, max(place - NT_BYTES, 0x80000000), -4096):
                head = self.word(base, 'h')
                if head == 0x5a4d and (pe := self.word(base + 60)) is not None and self.word(base + pe + 80) == NT_BYTES:
                    return base
                if head in (0x5a4d, None):
                    break

    def call(self, name, **args):
        state = super().call(name, **args)
        if name == 'query-status' and state.get('running'):
            Watch.kernel = Watch.kernel or self.find_kernel()
            if Watch.kernel and (code := self.word(Watch.kernel + BUGCHECK_DATA)):
                super().call('stop')
                Watch.stop_code = f'{code:#x}'
                where = [self.word(Watch.kernel + BUGCHECK_DATA + 4 * i) or 0 for i in range(1, 5)]        # an address in ntoskrnl as nt+offset
                Watch.stop_words = [f'nt+{w - Watch.kernel:#x}' if 0 <= w - Watch.kernel < NT_BYTES else f'{w:#x}' for w in where]
                return dict(state, running=False, status='crashed')
        return state


def guests():
    names = []
    for p in Path('/proc').glob('[0-9]*/comm'):
        try:
            names.append(p.read_text())
        except OSError:                                         # it has just ended
            pass
    return sum(name.startswith('qemu-system-arm') for name in names)


def slot():
    """Wait until fewer than AT_ONCE guests run on this computer. One asks at a time and has ten seconds to start its own."""
    lock = open('/var/tmp/mocha-guests.lock', 'w')
    fcntl.flock(lock, fcntl.LOCK_EX)
    while guests() >= AT_ONCE:
        time.sleep(2)
    threading.Timer(10, lock.close).start()


def ask(args):
    case, work, image, fw, limit = args
    folder, out = work / case, work / case / 'out'
    out.mkdir()
    lab.CLOCK, lab.Monitor, Watch.kernel, Watch.stop_code, Watch.stop_words = store.CLOCK, Watch, None, None, None
    slot()
    began = time.time()
    seen = lab.guest(folder, image, fw, 4, False, limit, out)
    for name in ('SETUP.LOG', 'INFO.TXT'):
        (out / name).write_bytes(RUN('mcopy', '-i', str(image) + '@@1048576', '::/' + name, '-', check=False).stdout)
    image.unlink()
    return case, dict(done=seen['done'], end=seen['end'], stop_code=Watch.stop_code, stop_words=Watch.stop_words, seconds=round(time.time() - began), info=[x.rstrip() for x in seen['info']])


def firmware(work):
    """../wifi-desk4's test firmware, for four processors. Its clock register also gives the 48 MHz the host driver insists
    on. A shutdown really stops this machine; a restart, as after a crash, does not, so the two cannot be mixed up."""
    tables, build, folder = store.tables, store.tables.build_fw, lab.HERE
    source, reset = tables.firmware_source((tables.desk.WIFI_OUT / 'SDC1.aml').read_bytes()), chip.load('shutdown_repro', folder / 'shutdown_repro.py').RESET_C
    line, choice = '*(vu_long *)0x6000d52c = 0x80;', '\tu8 line = reset_type == EFI_RESET_SHUTDOWN ? 1 : 2;\n'
    need(source.count(line) == reset.count(choice) == 1, 'test firmware source')
    source = source.replace(line, line + '\n\t*(vu_long *)0x60006150 = 15;	/* 816 MHz / (15 + 2) */')
    reset = reset.replace(choice, '\tu8 line = 1;\n\n\tif (reset_type != EFI_RESET_SHUTDOWN)\n\t\tfor (;;)\n\t\t\t;\n')
    build.HERE = work
    (work / 'park.S').write_bytes((folder / 'park.S').read_bytes())
    built = build.build(work, 'wifi', build.smp4_source(source, work) + reset)
    need((work / 'park-boot.bin').read_bytes() == (folder / 'park-boot.bin').read_bytes(), 'park-boot.bin')
    usr = build.PROJECT / '.deps/sysroot/usr'
    names = subprocess.run([usr / 'bin/arm-linux-gnueabihf-nm', work / 'obj-wifi/u-boot'], env=dict(os.environ, LD_LIBRARY_PATH=str(usr / 'lib/x86_64-linux-gnu')),
                           capture_output=True, text=True, check=True).stdout
    need(' T efi_reset_system\n' in names, 'the shutdown code is not linked')
    return work / 'fw-wifi/u-boot.bin', built['acpi_source_sha256']


def signed_files(work, trees):
    """Drivers of both source trees, test hosts linked with the chip, all signed with a throwaway key."""
    code, _ = chip.firmware(trees['new'][1]['MochaWlan.sys'], trees['new'][1]['MochaWlan.map'])
    before = start_fix.tree(work / 'before', True)
    source = (before / 'wifi-board/mochawifi.c').read_text()
    a, b = map(source.index, GIVEN_UP)
    (before / 'wifi-board/mochawifi.c').write_text(source[:a] + source[b:])
    roots = {'old': trees['old'][0], 'new': trees['new'][0], 'stuck': trees['new'][0], 'stuck-before': before}
    with concurrent.futures.ProcessPoolExecutor(4) as pool:
        jobs = {h: pool.submit(link_host, tree, code, work / ('host-' + h), h.startswith('stuck')) for h, tree in roots.items()}
        raw = {'host-' + h: job.result() for h, job in jobs.items()}
    for which in trees:
        raw['f2-' + which] = trees[which][1]['MochaSdio.sys'].read_bytes()
    raw['f1-new'] = trees['new'][1]['MochaWlan.sys'].read_bytes()
    raw['f1-before'] = start_fix.link(work / 'before-radio', True, before_radio)[1]['MochaWlan.sys'].read_bytes()
    need(sha(raw['f1-before']) == RADIO_BEFORE, 'function 1 without the repair of the radio state is not the earlier file')
    get = lambda target: lab.run('wimlib-imagex', 'extract', lab.MEDIA / 'sources/install.wim', '1', '/Windows/' + target, '--to-stdout').stdout
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        hive, full = pool.submit(get, 'System32/config/SYSTEM'), dict(zip((*NWIFI, *SERVICE), pool.map(get, (*NWIFI, *SERVICE))))
    need({k: sha(v) for k, v in full.items()} == {**NWIFI, **SERVICE}, 'not the files of 15035')
    (work / 'FULL-SYSTEM').write_bytes(hive.result())
    with signer('QEMU-CHAIN-TEST-ONLY', work) as (_, sign):         # Windows' own files are signed in catalogs the PE does not have
        out = {name: sign('driver.sys', data) if name in raw or name.endswith('.sys') else data for name, data in {**raw, **full}.items()}
    return out, {name: sha(data) for name, data in raw.items()}


def before_radio(tree):
    for name, (now, before) in RADIO.items():
        source = (tree / name).read_text()
        need(source.count(now) == 1, name)
        (tree / name).write_text(source.replace(now, before))


def link_host(tree, code, out, stuck):
    return chip.test_host(tree, code, out, stuck)[0]


def read(info):
    """What the guest wrote, one dict for each time it looked."""
    looks = [[]]
    for line in info:
        if line.startswith('AGAIN '):
            looks.append([])
        looks[-1].append(line)
    return [look(lines) for lines in looks]


def look(info):
    """Devices, registry notes, the chip's counters and log, and the filters on function 1."""
    devices, notes, model, key, again, filters, service = {}, {}, {}, '', None, set(), []
    for line in info:
        if line.startswith('DEV '):
            name, rest = line[4:].split(' found=', 1)
            devices[re.sub(r'\\[^\\]*$', '', name).upper()] = dict(x.split('=', 1) for x in ('found=' + rest).split(' ') if '=' in x)
        elif re.match(r'(WLAN|RADIO|SEARCH|NETWORKS|NET|POINTS|POINT) \S+=', line):
            service.append(line)
        elif line.startswith('AGAIN '):
            again = dict(x.split('=', 1) for x in line.split()[1:])
        elif line.startswith('HKEY_'):
            key = line.strip()
        else:
            m = re.match(r'\s{4}(\S+)\s{4}(REG_\w+)\s{4}(.*)$', line)
            if m and key.endswith('MochaChipModel'):
                model[m[1]] = bytes.fromhex(m[3].strip()[:len(m[3].strip()) & ~1])         # a crash can cut the last line short
            elif m and m[1] == 'FilterList':
                filters.update(re.findall(r'-(\{[0-9A-F-]{36}\})-', m[3].upper()))
            elif m and (m[1].startswith('Mocha') or key.endswith('\\WDF\\Restart') and m[1] == 'Count'):
                fn = re.search(r'FN_(\d)', key)
                notes.setdefault('F' + fn[1] if fn else key, {})['WDF restarts' if m[1] == 'Count' else m[1]] = m[3].strip()
    count, log = chip.decode(model['Count'], model['Log']) if 'Count' in model and 'Log' in model else ({}, [])
    return dict(devices=devices, notes=notes, count=count, log=log, again=again, filters=sorted(filters), service=service)


def judge(seen):
    """The questions this test was made for."""
    host, f2, f1 = 'ACPI\\MOCH0001', F2_ID, F2_ID[:-1] + '1'
    out = {}

    def runs(look, *devices):
        found = [look['devices'].get(d, {}) for d in devices]
        return all(d.get('problem') == '0x00000000' and int(d.get('status', '0'), 16) & 8 == 8 for d in found)     # DN_STARTED

    def noted(look, fn, **want):
        return all(look['notes'].get(fn, {}).get(k) == v for k, v in want.items())
    def told(look, kind, *keys):
        """The lines of wlanlook of this kind, reduced to these fields, in a fixed order."""
        lines = [dict(x.split('=', 1) for x in line.split()[1:]) for line in look['service'] if line.split()[0] == kind]
        return sorted([x.get(k) for k in keys] for x in lines)

    def finds_both(look):
        return (told(look, 'WLAN', 'open', 'list', 'interfaces') == [['0x00000000', '0x00000000', '1']] and told(look, 'SEARCH', 'asked') == [['0x00000000']]
                and told(look, 'NET', 'name', 'secure', 'auth', 'cipher', 'connectable') == [['Mocha_test_2.4', '1', '7', '4', '1'], ['Mocha_test_5', '0', '1', '0', '1']])

    def radio(look, state, asked):
        """What the service knows of both radios, software/hardware, 1 on, 2 off; and what it says to a search."""
        return told(look, 'RADIO', 'result', 'phy0', 'phy1') == [['0x00000000', state, state]] and told(look, 'SEARCH', 'asked') == [[asked]]
    f2_well = dict(MochaOpenStep='0x5', MochaOpenStatus='0x0', MochaCardStatus='0x0')
    for case, s in sorted(seen.items()):
        looks, first = s['looks'], s['looks'][0]
        say = lambda text, ok: out.__setitem__(f'{case}: {text}', bool(ok))
        if case != 'E':
            say('Windows went through all steps and shut down in the normal way', s['done'] == 'DOWN' and s['end'].endswith('(shutdown)'))
        if case == 'A':
            d = first['devices'].get(f2, {})
            say('the old files fail as on the board: code 10, 0xC00000BB', runs(first, host) and (d.get('problem'), d.get('code')) == ('0x0000000a', '0xc00000bb'))
        if case == 'B':
            say('with only the clock repaired the bus runs at 24 MHz, but function 2 fails by itself and Windows drops the whole chip',
                runs(first, host) and first['count'].get('khz') == 24000 and noted(first, 'F2', **{'WDF restarts': '0x1'})
                and all(first['devices'].get(d, {}).get('found') == 'no' for d in (f2, f1)))
        if case == 'C':
            say('three looks: at first, with nwifi on function 1, and after function 1 was off and on',
                len(looks) == 3 and FILTER not in first['filters'] and FILTER in looks[1]['filters'] and looks[2]['again'] == dict.fromkeys(('found', 'off', 'note', 'on'), '0x00000000'))
            say('host, function 2 and function 1 are started each time', all(runs(x, host, f2, f1) for x in looks))
            say('function 2 noted all five steps and a readable chip each time', all(noted(x, 'F2', **f2_well) for x in looks))
            say('function 1 noted step 16, result 0 each time: the chip runs the uploaded firmware and answers', all(noted(x, 'F1', MochaStartStep='0x10', MochaStartResult='0x0') for x in looks))
            say('the bus ran with 4 bits at 24 MHz, no rule of the chip was broken and Windows gave up no request',
                all((x['count'].get('four_bit'), x['count'].get('khz'), x['count'].get('broken'), x['count'].get('recoveries')) == (1, 24000, 0, 0) for x in looks))
            say('firmware and settings arrived whole at every start of the chip', all(x['count'].get('boots', 0) == x['count'].get('f2_ready', -1) >= i + 1 for i, x in enumerate(looks)))
        off_and_on = dict.fromkeys(('found', 'off', 'note', 'on'), '0x00000000')
        if case in 'FG':
            say('host, function 2 and function 1 are started, and nwifi is on function 1', runs(first, host, f2, f1) and FILTER in first['filters'])
            say('function 1 was switched off and on under the running WLAN service, and started again',
                len(looks) == (4 if case == 'F' else 2) and looks[1]['again'] == off_and_on and runs(looks[1], host, f2, f1) and noted(looks[1], 'F1', MochaStartStep='0x10', MochaStartResult='0x0'))
        if case == 'G':
            say('without the repair of the radio state the service finds the networks once', radio(first, '1/1', '0x00000000') and finds_both(first))
            say('but after function 1 was off and on it takes the radio for switched off on the computer and refuses to search',
                radio(looks[1], '1/2', REFUSED) and told(looks[1], 'NET', 'name') == [])
        if case == 'F':
            say("Windows' WLAN service found function 1 and took the request to search", told(first, 'WLAN', 'open', 'list', 'interfaces') == [['0x00000000', '0x00000000', '1']]
                and told(first, 'SEARCH', 'asked') == [['0x00000000']] and first['count'].get('searches', 0) > 0)
            say('it lists both made-up networks with the right security, WPA2-PSK with CCMP and open',
                told(first, 'NET', 'name', 'secure', 'auth', 'cipher', 'connectable') == [['Mocha_test_2.4', '1', '7', '4', '1'], ['Mocha_test_5', '0', '1', '0', '1']])
            say('and both access points with the right channel and signal', told(first, 'POINT', 'name', 'khz', 'dbm') == [['Mocha_test_2.4', '2437000', '-47'], ['Mocha_test_5', '5180000', '-61']])
            say('the radio is on, by software and by the switch that this tablet does not have, at first and after function 1 was off and on', all(radio(x, '1/1', '0x00000000') for x in looks[:2]))
            say('after that it finds both networks again', finds_both(looks[1]))
            say('switched off in Windows: off by software only, and the service refuses to search',
                looks[2]['again'] == {'radio': 'off', 'known': '0x00000000', 'set': '0x00000000'} and radio(looks[2], '2/1', REFUSED) and told(looks[2], 'NET', 'name') == [])
            say('switched on again: it finds both networks', looks[3]['again'] == {'radio': 'on', 'known': '0x00000000', 'set': '0x00000000'}
                and radio(looks[3], '1/1', '0x00000000') and finds_both(looks[3]) and runs(looks[3], host, f2, f1))
            say('no rule of the chip was broken and Windows gave up no request', all((x['count'].get('broken'), x['count'].get('recoveries')) == (0, 0) for x in (first, looks[1], looks[3])))
        if case == 'D':
            say('host, function 2 and function 1 are started, and nwifi could be put on function 1', runs(first, host, f2, f1) and FILTER in first['filters'])
            say('function 1 names the place: step 5, a CMD53 that sdport gave up with 0xC00000B5',
                noted(first, 'F1', MochaStartStep='0x5', MochaStartResult='0xffffffff', MochaBusStatus='0xc00000b5', MochaBusCommand='0x15000004'))
            say('sdport did give up requests', first['count'].get('recoveries', 0) > 0)
        if case == 'E':
            # 0x44 MULTIPLE_IRP_COMPLETE_REQUESTS. Or, when the request is already freed: sdport's recovery (sub_9e10, sub_2dac) finishes it
            # again and KeInsertQueueApc reads the lock of its thread, which is gone: 0xa at nt+0x56784, address 0x2c.
            say('without the repair of the reset Windows crashes, because sdport finishes a request that is finished already', s['end'].endswith('(crashed)')
                and (s['stop_code'] == '0x44' or (s['stop_code'], s['stop_words'][0], s['stop_words'][3]) == ('0xa', '0x2c', 'nt+0x56785')))
    return out


def told_line(line):
    """Without the words that depend on time."""
    return ' '.join(x for x in line.split() if not x.startswith(('quality=', 'state=')))


def stable(seen):
    """What must be the same in every run: no names, no counters that depend on time."""
    keep, out = ('khz', 'four_bit', 'firmware_hash', 'nvram_bytes', 'broken', 'longest'), {}
    for case, s in sorted(seen.items()):
        if case == 'E':
            out[case] = 'crash'
            continue
        out[case] = [dict(devices={d: {k: v for k, v in x.items() if k != 'status'} for d, x in look['devices'].items()}, notes=look['notes'],
                          filters=look['filters'], networks=sorted(told_line(x) for x in look['service']), chip={k: look['count'][k] for k in keep if k in look['count']}) for look in s['looks']]
    return out


def test(work, cases, rounds=40, limit=800):         # seconds; the longest case takes 340 alone and 500 on a busy computer
    need((sha(store.CARD_SYSTEM.read_bytes()), sha(CARD_DRIVERS.read_bytes())) == (store.CARD_SYSTEM_SHA, CARD_DRIVERS_SHA), 'not the copies of the card\'s registry')
    began, say = time.time(), lambda *a: print(f'[{time.time() - began:4.0f} s]', *a, flush=True)
    with concurrent.futures.ThreadPoolExecutor(4) as side:
        fw = side.submit(firmware, work)
        trees = {w: side.submit(start_fix.link, work / w, w == 'new') for w in ('old', 'new')}
        side.submit(tool, work).result()
        trees = {w: job.result() for w, job in trees.items()}
        for name in ('mochawifi.sys', 'MochaSdio.sys', 'MochaWlan.sys'):
            for which, folder in (('old', start_fix.load_fix.OUT), ('new', start_fix.OUT)):
                if folder.exists():
                    need(trees[which][1][name].read_bytes() == (folder / name).read_bytes(), f'{name} differs from {folder.name}')
        own = side.submit(chip.self_test, trees['new'][0], trees['new'][1]['MochaWlan.sys'], trees['new'][1]['MochaWlan.map'], work)
        files, raw = signed_files(work, trees)
        chip_test = own.result()
        say('drivers built; the chip passed its own test')
        seen = {}
        with concurrent.futures.ProcessPoolExecutor(AT_ONCE) as pool:
            images = dict(pool.map(prepare, [(c, work, files, rounds) for c in CASES if c in cases]))
            image, source_sha = fw.result()
            say('guests start')
            jobs = [pool.submit(ask, (c, work, images[c], image, limit)) for c in images]
            for job in concurrent.futures.as_completed(jobs):
                case, s = job.result()
                seen[case] = dict(s, looks=read(s['info']))
                say(case, 'ended after', s['seconds'], 's:', s['end'], s['stop_code'] or '', s['stop_words'] or '')
    for case, s in seen.items():
        need(any('TESTSIGNING' in x for x in s['info']), case + ': test signing not on in the guest')
    return seen, chip_test, dict(drivers_sha256={k: v for k, v in raw.items() if not k.startswith('host-')},
                                 host_driver_sha256={w: sha(trees[w][1]['mochawifi.sys'].read_bytes()) for w in trees}, test_hosts_sha256={k: v for k, v in raw.items() if k.startswith('host-')},
                                 firmware_source_sha256=source_sha)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    mode.add_argument('--try', dest='trial', nargs='+', choices=CASES, metavar='CASE')
    args = ap.parse_args()
    need(not (args.write and RESULT.exists()), 'chain-test.json exists already')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-chain-') as tmp:
        seen, chip_test, files = test(Path(tmp), args.trial or list(CASES))
    checks = judge(seen)
    if args.trial:
        for case, s in seen.items():
            print(f'== {case}', *s['info'], sep='\n')
            for look in s['looks']:
                print('--', look['again'], *(f'{ms:8} {text}' for ms, text in look['log']), json.dumps(look['count']), sep='\n')
    result = dict(label='离线 / QEMU', guest='Microsoft 15035 ARM32 PE, boot.wim index 2', pe_sha256=lab.PE_SHA, clock=store.CLOCK, chip='made up: chip_model.c',
                  processors=4, cases={c: dict(zip(('host', 'function_2', 'function_1'), v)) for c, v in sorted(CASES.items())}, **files,
                  chip_self_test=chip_test, answers=stable(seen), checks=checks,
                  sources={p.relative_to(ROOT).as_posix(): sha(p.read_bytes()) for p in (
                      Path(__file__).resolve(), HERE / 'chip.py', HERE / 'chip_model.c', HERE / 'sdstat.c', HERE / 'wlanlook.c', HERE / 'build.py', HERE / 'start-fix.patch', TRIAD / 'wifi-card-1/store_test.py',
                      TRIAD / 'wifi-card-1/devstat.c', TRIAD / 'wifi-desk4/tables_test.py', TRIAD / 'wifi-desk4/wifi.c',
                      *(lab.HERE / n for n in ('run.py', 'build_fw.py', 'shutdown_repro.py', 'park.S')))})
    for name, ok in checks.items():
        print('ok  ' if ok else 'NOT ', name)
    if args.trial:
        return
    need(all(checks.values()), 'not as expected')
    if args.write:
        RESULT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    else:
        need(json.loads(RESULT.read_text()) == result, 'chain-test.json differs from this run')
    print('OK')


if __name__ == '__main__':
    main()
