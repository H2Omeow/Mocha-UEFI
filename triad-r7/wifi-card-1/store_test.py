#!/usr/bin/python3 -B
"""Does Windows 15035 configure and start the swapped drivers by itself, although the catalogs that stay on the card
no longer match them? Asked in QEMU, host only.

The first time the chip appears, the kernel has to configure function 2 from the driver database in SYSTEM. Three
private copies of the original 15035 ARM32 PE boot side by side with ../wifi-desk4's table (one device,
ACPI\\MOCH0001\\1, whose registers are an empty reserved page). Each gets one package exactly as the card has it:
its database entries and service key (from the copy of the card's SYSTEM), its INF and CAT, its driver:
  host-now   the signed host driver that is on the card now
  f2-now     the signed function 2 driver that is on the card now, listed for the same ACPI device
  host-then  the host driver that was on the card before: the control, must fail as the card's log says it did
There is no SD host and no chip: "started and gave up with its own error" is the best possible answer.
--write creates store-test.json once; --verify runs again and compares. About three minutes.
"""
import argparse
import concurrent.futures
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
for folder in ('windows-desktop/sdmmc3-driver', 'windows-desktop', 'touch-platform', 'windows-desktop/avwifi-package'):
    sys.path.insert(0, str(ROOT / folder))
_spec = importlib.util.spec_from_file_location('mocha_wifi_desk4_tables', TRIAD / 'wifi-desk4/tables_test.py')
tables = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tables)
from verify_wdk import LLVM                                     # noqa: E402
lab, need = tables.lab, tables.need

RESULT = HERE / 'store-test.json'
SIGNED = json.loads((HERE / 'sign-receipt.json').read_text())
CARD_SYSTEM = ROOT / 'build/windows-triad-r7/card-wifi-1/read1/SYSTEM'
CARD_SYSTEM_SHA = '0b98a17aba3da70fd57acfcd977b2f91498035db57756f0881cfa309c18d3598'
PAYLOAD = ROOT / 'build/desktop-peripherals-0yNhIyG7/PAYLOAD'
CLOCK = '2026-11-29T12:00:00'
DEVICE = 'ACPI\\MOCH0001\\1'
HOST = dict(store='mochawifi.inf_arm_4932a8966e818836', oem='oem4', sys='mochawifi.sys', service='mochawifi', payload='02',
            files={'mochawifi.inf': '8cfb1cc9e718c0437adea93ce14218be690ff032d3ad63069b99639160f83c7f',
                   'mochawifi.cat': '377b58a5d446f25da3ce31f5dbe7b7ac6a827686e074cbfd829f29e89e5c5745'})
F2 = dict(store='mochasdio.inf_arm_71559dc6e870fe48', oem='oem6', sys='MochaSdio.sys', service='MochaSdio', payload='04',
          files={'MochaSdio.inf': 'af77fbc8a71be49e9a2418b7db9939875c059e9d6b92f937c630268c5b91898d',
                 'MochaSdio.cat': '3fba257f3a392022c04b37872a6fba7a24059dc692a8a3081f09a0cf09e039e9'})
CASES = {'host-now': (HOST, SIGNED['drivers']['mochawifi.sys']['sha256']),
         'f2-now': (F2, SIGNED['drivers']['MochaSdio.sys']['sha256']),
         'host-then': (HOST, '6dd3d3092444a617fd2a2a7e33ca961cf032c2af26e272557b22eb352871c1b0')}
GUEST = r'''@echo off
wpeinit
set "D="
for %%d in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do if exist %%d:\MOCHACI.TAG set "D=%%d:"
if not defined D goto :off
cd /d "%D%\"
reg query HKLM\SYSTEM\CurrentControlSet\Control /v SystemStartOptions > INFO.TXT
ping -n 6 127.0.0.1 > nul 2>&1
X:\Windows\System32\devstat.exe @DEVICE@ >> INFO.TXT
echo FINISHED>DONE.TXT
:off
wpeutil shutdown
'''.replace('@DEVICE@', DEVICE)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def tool(work):
    env = dict(os.environ, LD_LIBRARY_PATH=os.pathsep.join(str(LLVM / p) for p in ('lib/x86_64-linux-gnu', 'lib/llvm-18/lib')))
    go = lambda *a: subprocess.run([str(x) for x in a], env=env, cwd=work, check=True)
    go(LLVM / 'bin/clang-18', '--target=thumbv7-pc-windows-msvc', '-Os', '-ffreestanding', '-fno-stack-protector', '-c',
       HERE / 'devstat.c', '-o', 'devstat.obj')
    for dll, names in (('cfgmgr32', ('CM_Locate_DevNodeW', 'CM_Get_DevNode_Status', 'CM_Get_DevNode_PropertyW')),
                       ('kernel32', ('GetCommandLineW', 'GetStdHandle', 'WriteFile', 'ExitProcess'))):
        (work / f'{dll}.def').write_text(f'LIBRARY {dll}.dll\nEXPORTS\n' + ''.join(f' {n}\n' for n in names))
        go(LLVM / 'bin/lld-link-18', '/lib', '/machine:arm', f'/def:{dll}.def', f'/out:{dll}.lib')
    go(LLVM / 'bin/lld-link-18', '/machine:arm', '/subsystem:console,10.00', '/entry:start', '/nodefaultlib',
       '/dynamicbase', '/nxcompat', '/out:devstat.exe', 'devstat.obj', 'cfgmgr32.lib', 'kernel32.lib')
    return work / 'devstat.exe'


def driver_file(case):
    package, want = CASES[case]
    if case == 'host-then':
        data = (PAYLOAD / package['payload'] / package['sys']).read_bytes()
    else:
        with ZipFile(ROOT / SIGNED['directory'] / SIGNED['archive']) as z:
            data = z.read(SIGNED['drivers'][package['sys']]['member'])
    need(sha(data) == want, case + ': driver file')
    return data


def package_files(case):
    """{path in the PE: bytes}, as the files lie on the card."""
    package, _ = CASES[case]
    driver, out = driver_file(case), {}
    store = f"System32/DriverStore/FileRepository/{package['store']}/"
    for name, want in package['files'].items():
        data = (PAYLOAD / package['payload'] / name).read_bytes()
        need(sha(data) == want, 'not the file on the card: ' + name)
        out[store + name] = data
        out['INF/' + package['oem'] + '.inf' if name.endswith('.inf') else
            'System32/CatRoot/{F750E6C3-38EE-11D1-85E5-00C04FC295EE}/' + package['oem'] + '.cat'] = data
    out[store + package['sys']] = out['System32/drivers/' + package['sys']] = driver
    return out


def graft(old, a, new, b):
    values = [dict(key=old.value_key(v), t=old.value_value(v)[0], value=old.value_value(v)[1]) for v in old.node_values(a)]
    if values:
        new.node_set_values(b, values)
    for child in old.node_children(a):
        name = old.node_name(child)
        graft(old, child, new, new.node_get_child(b, name) or new.node_add_child(b, name))


def register(hive_path, case):
    """The card's own entries for this package, and nothing else, in the PE's SYSTEM."""
    package, _ = CASES[case]
    hivex, node = lab.hivex_module(), lab.hive_node
    card, pe = hivex.Hivex(str(CARD_SYSTEM)), hivex.Hivex(str(hive_path), write=True)
    now = [pe.value_value(v)[1] for v in pe.node_values(node(pe, 'Select')) if pe.value_key(v) == 'Current'][0]
    services = 'ControlSet%03d\\Services' % int.from_bytes(now[:4], 'little')

    def place(parent, name):
        top = node(pe, parent)
        need(top and pe.node_get_child(top, name) is None, f'{parent}\\{name} in the PE')
        return pe.node_add_child(top, name)
    db = 'DriverDatabase\\'
    for parent, name, source in ((db + 'DriverPackages', package['store'], db + 'DriverPackages\\' + package['store']),
                                 (db + 'DriverInfFiles', package['oem'] + '.inf', f"{db}DriverInfFiles\\{package['oem']}.inf"),
                                 (services, package['service'], 'ControlSet001\\Services\\' + package['service'])):
        found = node(card, source)
        need(found, source + ' on the card')
        graft(card, found, pe, place(parent, name))
    ids = pe.node_get_child(node(pe, db + 'DeviceIds'), 'ACPI') or pe.node_add_child(node(pe, db + 'DeviceIds'), 'ACPI')
    need(pe.node_get_child(ids, 'MOCH0001') is None, 'the device ID exists in the PE')
    pe.node_set_value(pe.node_add_child(ids, 'MOCH0001'), dict(key=package['oem'] + '.inf', t=3, value=bytes.fromhex('01ff0000')))
    if package is F2:                                           # the same description, under the ACPI name
        top = node(pe, f"{db}DriverPackages\\{package['store']}\\Descriptors")
        source = node(card, f"{db}DriverPackages\\{package['store']}\\Descriptors\\SD\\VID_02D0&PID_4354&FN_2")
        graft(card, source, pe, pe.node_add_child(pe.node_add_child(top, 'ACPI'), 'MOCH0001'))
        pe.node_delete_child(pe.node_get_child(top, 'SD'))
    pe.commit(str(hive_path))


def prepare(args):
    case, work, exe = args
    folder = work / case
    folder.mkdir()
    lab.GUEST, plain, done = GUEST, lab.run, []

    def run(prog, *a, **k):
        r = plain(prog, *a, **k)
        if prog == 'wimlib-imagex' and a[0] == 'update' and not done:
            done.append(1)
            boot, hive = a[1], folder / 'SYSTEM'
            hive.write_bytes(plain('wimlib-imagex', 'extract', boot, '1', '/Windows/System32/config/SYSTEM', '--to-stdout').stdout)
            register(hive, case)
            add = [(exe, 'System32/devstat.exe'), (hive, 'System32/config/SYSTEM')]
            for i, (target, data) in enumerate(package_files(case).items()):
                (folder / f'file{i}').write_bytes(data)
                add.append((folder / f'file{i}', target))
            plain('wimlib-imagex', 'update', boot, '1', input=''.join(f'add "{p}" "/Windows/{t}"\n' for p, t in add).encode())
        if prog == 'mcopy' and str(a[-1]).endswith('efi/microsoft/boot/bcd'):
            bcd = folder / 'bcd'                                # test signing, as the Windows on the card has it
            bcd.write_bytes((lab.MEDIA / 'efi/microsoft/boot/bcd').read_bytes())
            hive = lab.hivex_module().Hivex(str(bcd), write=True)
            manager = lab.hive_node(hive, 'Objects\\{9dea862c-5cdd-4e70-acc1-f32b344d4795}\\Elements\\23000003')
            loader = hive.value_value(hive.node_values(manager)[0])[1].decode('utf-16le').strip('\0')
            elements = lab.hive_node(hive, f'Objects\\{loader}\\Elements')
            entry = hive.node_get_child(elements, '16000049') or hive.node_add_child(elements, '16000049')
            hive.node_set_value(entry, dict(key='Element', t=3, value=b'\1'))
            hive.commit(str(bcd))
            plain('mcopy', '-o', '-i', a[1], bcd, '::/efi/microsoft/boot/bcd')
        return r
    lab.run = run
    return case, lab.prepare(folder, False)[0]


def ask(args):
    case, work, image, fw = args
    folder, out = work / case, work / case / 'out'
    out.mkdir()
    lab.CLOCK = CLOCK
    seen = lab.guest(folder, image, fw, 1, False, 420, out)
    need(seen['done'] == 'FINISHED', f"{case}: guest did not finish: {seen['end']}")
    need(any('TESTSIGNING' in x for x in seen['info']), case + ': test signing not on in the guest')
    line, = [x.strip() for x in seen['info'] if x.startswith('DEV ')]
    return case, dict(x.split('=', 1) for x in line.split()[2:])


def test(work):
    need(sha(CARD_SYSTEM.read_bytes()) == CARD_SYSTEM_SHA, 'not the copy of the card\'s SYSTEM')
    need(sha((ROOT / SIGNED['directory'] / SIGNED['archive']).read_bytes()) == SIGNED['archive_sha256'], 'signed archive')
    exe = tool(work)
    tables.build_fw.HERE = work
    source = tables.firmware_source((tables.desk.WIFI_OUT / 'SDC1.aml').read_bytes())
    with concurrent.futures.ProcessPoolExecutor(3) as pool:
        with concurrent.futures.ThreadPoolExecutor(1) as side:
            firmware = side.submit(tables.build_fw.build, work, 'wifi', source)
            images = dict(pool.map(prepare, [(c, work, exe) for c in CASES]))
            built = firmware.result()
        fw = work / 'fw-wifi/u-boot.bin'
        seen = dict(pool.map(ask, [(c, work, images[c], fw) for c in CASES]))
    now, f2, then = (seen[c] for c in CASES)
    checks = {
        'Windows gives the device to the signed host driver without being asked': now['found'] == 'yes' and
            now['service'].lower() == 'mochawifi' and now['inf'] == 'oem4.inf',
        'and to the signed function 2 driver': f2['found'] == 'yes' and f2['service'].lower() == 'mochasdio' and f2['inf'] == 'oem6.inf',
        'neither is refused for its signature or its file header': all(
            x['problem'] not in ('0x00000027', '0x00000034', '0x00000030', '0x0000001f', '0x0000001c') and
            x['code'] not in ('0xc0000018', '0xc0000428', '0xc000026c') for x in (now, f2)),
        'the old host driver fails as on the board (problem 0x27, 0xC0000018)':
            then['service'].lower() == 'mochawifi' and then['problem'] == '0x00000027' and then['code'] == '0xc0000018'}
    return dict(label='离线 / QEMU', guest='Microsoft 15035 ARM32 PE, boot.wim index 2', pe_sha256=lab.PE_SHA, clock=CLOCK,
                device=DEVICE, drivers={c: CASES[c][1] for c in CASES}, card_system_sha256=CARD_SYSTEM_SHA,
                firmware_source_sha256=built['acpi_source_sha256'], answers=seen, checks=checks,
                sources={p.relative_to(ROOT).as_posix(): sha(p.read_bytes()) for p in (
                    Path(__file__).resolve(), HERE / 'devstat.c', TRIAD / 'wifi-desk4/tables_test.py', TRIAD / 'wifi-desk4/wifi.c')})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    mode.add_argument('--try', dest='trial', action='store_true', help='run and print only')
    args = ap.parse_args()
    need(not (args.write and RESULT.exists()), 'store-test.json exists already')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-store-') as tmp:
        result = test(Path(tmp))
    print(json.dumps(dict(answers=result['answers'], checks=result['checks']), indent=1))
    if args.trial:
        return
    need(all(result['checks'].values()), 'not as expected')
    if args.write:
        RESULT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    else:
        need(json.loads(RESULT.read_text()) == result, 'store-test.json differs from this run')
    print('OK')


if __name__ == '__main__':
    main()
