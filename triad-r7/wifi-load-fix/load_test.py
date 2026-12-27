#!/usr/bin/python3 -B
"""Ask Windows 15035 itself, in QEMU, whether it loads the WLAN drivers. Host only.

A private copy of the original 15035 ARM32 PE boots with ../qemu-halext-timer/run.py's machine. loadsys.c calls
NtLoadDriver for each service and prints the raw status. The relinked drivers and their predecessors are signed with
one throwaway key that never leaves memory; the signed files exist only in the private guest and are removed with it.
Test signing is switched on in that guest only, as the installed Windows on the card already has it.

There is no WLAN hardware in this machine: 0xC000025E (no such device) after DriverEntry succeeded is the best
possible answer, the same as for the speaker driver that works on the board. About three minutes.
--write creates load-test.json once; --verify runs again and compares the answers.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
for folder in ('windows-desktop/avwifi-package', 'touch/package', 'windows-desktop/sdmmc3-driver', 'windows-desktop',
               'touch-platform', 'triad-r7/qemu-halext-timer'):
    sys.path.insert(0, str(ROOT / folder))
import run as lab                                              # noqa: E402
from package import signer                                      # noqa: E402
from verify_wdk import LLVM                                     # noqa: E402

FIXED = ROOT / 'build/windows-triad-r7/wifi-load-fix-1'
RESULT = HERE / 'load-test.json'
CLOCK = '2026-11-29T12:00:00'
SPEAKER = ROOT / 'build/desktop-peripherals-0yNhIyG7/PAYLOAD/03/MochaAud.sys'
SPEAKER_SHA = 'ee77bd57662ee98d7cff8963d10a7818b8e4f2931573858c56684812a20eacda'
EXPECT = {'mochawifi': '0xc000025e', 'MochaSdio': '0xc000025e', 'MochaWlan': '0xc000025e',
          'oldhost': '0xc0000018', 'oldf2': '0xc0000018', 'oldf1': '0xc0000018',
          'MochaAud': '0xc000025e', 'unsigned': '0xc0000428', 'nofile': '0xc0000034'}
need = lab.need


def sha(data):
    return hashlib.sha256(data).hexdigest()


def with_bit(raw):
    """The predecessor's flags on the same image: the only difference between the two groups is this bit."""
    raw = bytearray(raw)
    o = struct.unpack_from('<I', raw, 0x3c)[0] + 24
    raw[o + 71] |= 0x80
    raw[o + 64:o + 68] = bytes(4)
    total = 0
    for (word,) in struct.iter_unpack('<H', bytes(raw) + bytes(len(raw) % 2)):
        total += word
        total = (total & 0xffff) + (total >> 16)
    struct.pack_into('<I', raw, o + 64, total + len(raw))
    return bytes(raw)


def tool(work):
    env = dict(os.environ, LD_LIBRARY_PATH=os.pathsep.join(
        str(LLVM / p) for p in ('lib/x86_64-linux-gnu', 'lib/llvm-18/lib')))
    go = lambda *a: subprocess.run([str(x) for x in a], env=env, cwd=work, check=True)
    go(LLVM / 'bin/clang-18', '--target=thumbv7-pc-windows-msvc', '-Os', '-ffreestanding', '-fno-stack-protector', '-c',
       HERE / 'loadsys.c', '-o', 'loadsys.obj')
    for dll, names in (('ntdll', ('NtLoadDriver', 'RtlAdjustPrivilege')),
                       ('kernel32', ('GetCommandLineW', 'GetStdHandle', 'WriteFile', 'ExitProcess'))):
        (work / f'{dll}.def').write_text(f'LIBRARY {dll}.dll\nEXPORTS\n' + ''.join(f' {n}\n' for n in names))
        go(LLVM / 'bin/lld-link-18', '/lib', '/machine:arm', f'/def:{dll}.def', f'/out:{dll}.lib')
    go(LLVM / 'bin/lld-link-18', '/machine:arm', '/subsystem:console,10.00', '/entry:start', '/nodefaultlib',
       '/dynamicbase', '/nxcompat', '/out:loadsys.exe', 'loadsys.obj', 'ntdll.lib', 'kernel32.lib')
    return work / 'loadsys.exe'


def drivers(work):
    names = {'mochawifi': 'oldhost', 'MochaSdio': 'oldf2', 'MochaWlan': 'oldf1'}
    receipt = json.loads((HERE / 'receipt.json').read_text())['files']
    out, inputs = {}, {}
    with signer('QEMU-LOAD-TEST-ONLY', work) as (_, sign):
        for name, old in names.items():
            raw = (FIXED / f'{name}.sys').read_bytes()
            need(sha(raw) == receipt[f'{name}.sys']['sha256'], name + ' is not the recorded link')
            out[name], out[old] = sign(name + '.sys', raw), sign(old + '.sys', with_bit(raw))
            inputs[name] = sha(raw)
            if name == 'mochawifi':
                out['unsigned'] = raw
    speaker = SPEAKER.read_bytes()
    need(sha(speaker) == SPEAKER_SHA, 'not the speaker driver')
    out['MochaAud'], inputs['MochaAud'] = speaker, SPEAKER_SHA
    folder = work / 'drivers'
    folder.mkdir()
    for name, raw in out.items():
        (folder / f'{name}.sys').write_bytes(raw)
    return folder, inputs


def test(work, out):
    exe, (folder, inputs) = tool(work), drivers(work)
    lab.CLOCK = CLOCK
    lab.GUEST = r'''@echo off
wpeinit
set "D="
for %%d in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do if exist %%d:\MOCHACI.TAG set "D=%%d:"
if not defined D goto :off
cd /d "%D%\"
reg query HKLM\SYSTEM\CurrentControlSet\Control /v SystemStartOptions > INFO.TXT
''' + ''.join(f'X:\\Windows\\System32\\loadsys.exe {name} >> INFO.TXT\n' for name in EXPECT) + r'''echo FINISHED>DONE.TXT
:off
wpeutil shutdown
'''
    plain, done = lab.run, []

    def run(prog, *a, **k):
        r = plain(prog, *a, **k)
        if prog == 'wimlib-imagex' and a[0] == 'update' and not done:
            done.append(1)
            boot, hive_path = a[1], work / 'SYSTEM'
            hive_path.write_bytes(plain('wimlib-imagex', 'extract', boot, '1', '/Windows/System32/config/SYSTEM',
                                        '--to-stdout').stdout)
            hive = lab.hivex_module().Hivex(str(hive_path), write=True)
            select = lab.hive_node(hive, 'Select')
            now = [hive.value_value(v)[1] for v in hive.node_values(select) if hive.value_key(v) == 'Current'][0]
            services = lab.hive_node(hive, 'ControlSet%03d\\Services' % int.from_bytes(now[:4], 'little'))
            for name in EXPECT:
                need(hive.node_get_child(services, name) is None, name + ' exists in the PE')
                node = hive.node_add_child(services, name)
                hive.node_set_values(node, [dict(key=k2, t=4, value=v.to_bytes(4, 'little'))
                                            for k2, v in (('Type', 1), ('Start', 3), ('ErrorControl', 1))] + [
                    dict(key='ImagePath', t=2, value=f'\\SystemRoot\\System32\\drivers\\{name}.sys\0'.encode('utf-16le'))])
            hive.commit(str(hive_path))
            add = [(exe, 'System32/loadsys.exe'), (hive_path, 'System32/config/SYSTEM')]
            add += [(p, f'System32/drivers/{p.name}') for p in sorted(folder.iterdir())]
            plain('wimlib-imagex', 'update', boot, '1',
                  input=''.join(f'add "{p}" "/Windows/{t}"\n' for p, t in add).encode())
        if prog == 'mcopy' and str(a[-1]).endswith('efi/microsoft/boot/bcd'):
            bcd = work / 'bcd'
            bcd.write_bytes((lab.MEDIA / 'efi/microsoft/boot/bcd').read_bytes())
            hive = lab.hivex_module().Hivex(str(bcd), write=True)
            manager = lab.hive_node(hive, 'Objects\\{9dea862c-5cdd-4e70-acc1-f32b344d4795}\\Elements\\23000003')
            loader = hive.value_value(hive.node_values(manager)[0])[1].decode('utf-16le').strip('\0')
            elements = lab.hive_node(hive, f'Objects\\{loader}\\Elements')
            node = hive.node_get_child(elements, '16000049') or hive.node_add_child(elements, '16000049')
            hive.node_set_value(node, dict(key='Element', t=3, value=b'\1'))
            hive.commit(str(bcd))
            plain('mcopy', '-o', '-i', a[1], bcd, '::/efi/microsoft/boot/bcd')
        return r
    lab.run = run
    guest_dir = work / 'guest'
    guest_dir.mkdir()
    image, _ = lab.prepare(guest_dir, False)
    seen = lab.guest(guest_dir, image, lab.HERE / 'fw-ctl/u-boot.bin', 1, False, 420, out)
    answers = {}
    for line in seen['info']:
        part = line.split()
        if len(part) == 3 and part[1].startswith('0x') and part[0] in EXPECT:
            need(part[2] == 'p', 'the tool could not enable its privilege')
            answers[part[0]] = part[1]
    need(seen['done'] == 'FINISHED', f"guest did not finish: {seen['end']}")
    need(any('TESTSIGNING' in line for line in seen['info']), 'test signing not on in the guest')
    return dict(label='离线 / QEMU', guest='Microsoft 15035 ARM32 PE, boot.wim index 2', pe_sha256=lab.PE_SHA, clock=CLOCK,
                unsigned_inputs_sha256=inputs, answers=answers, as_expected=answers == EXPECT,
                meaning={'0xc000025e': 'loaded, DriverEntry succeeded, no device in this machine',
                         '0xc0000018': 'refused: treated as a session driver', '0xc0000428': 'refused: not signed',
                         '0xc0000034': 'no such file'},
                load_test_py_sha256=sha(Path(__file__).read_bytes()), loadsys_c_sha256=sha((HERE / 'loadsys.c').read_bytes()))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    if args.write:
        need(not RESULT.exists(), 'load-test.json exists already')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-load-test-') as tmp:
        work = Path(tmp)
        (work / 'out').mkdir()
        result = test(work, work / 'out')
    print(json.dumps(result['answers'], indent=1))
    need(result['as_expected'], 'answers are not the expected ones')
    if args.write:
        RESULT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    else:
        need(json.loads(RESULT.read_text()) == result, 'load-test.json differs from this run')
    print('OK')


if __name__ == '__main__':
    main()
