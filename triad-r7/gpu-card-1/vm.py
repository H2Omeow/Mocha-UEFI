#!/usr/bin/python3 -B
"""What card.py is going to do, tried in Windows 15035 in a virtual machine first. Host only; the card is not needed.

  vm.py switch HIVE BUILD FIRMWARE OUT    the device as the card's Windows has it (copied out of HIVE, but for its addresses),
                                          entered by card.py's own register(), switched off; then GPU-TEST.cmd as on the
                                          tablet: it switches the device on and tests it twice. The driver is the build whose
                                          GPU is the model, because there is no GK20A in this machine
  vm.py signed HIVE BUILD FIRMWARE OUT    the signed file itself, the device stays off: Windows checks the signature, loads the
                                          file and runs its entry, and nothing touches hardware. Then Windows loads the changed
                                          registry of the card (as a file, next to its own) and checks it in doing so

HIVE: a private copy of the card's SYSTEM; BUILD, FIRMWARE: folders filled by ../gpu-windows-driver's build.py --out and
test/firmware.py. The machine is that of ../gpu-windows-driver/test/pe.py: test signing on, no certificate in any store, as on
the card. Three to six minutes.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


card = load('mocha_gpu_card_1', HERE / 'card.py')
pe = load('mocha_gpu_pe', card.DRIVER / 'test/pe.py')
CARD, KEY = r'HKLM\CARD', r'ControlSet001'
SWITCH = [r'echo.|X:\MochaGpu\GPU-TEST.cmd', r'type X:\MochaGpu\result.txt', f'reg query {pe.NODE} /s', f'reg query {pe.SERVICE} /s']
SIGNED = [r'X:\MochaGpu\gputest.exe', 'net start mochagpu', 'sc query mochagpu', f'reg query {pe.SERVICE} /s',
          rf'reg load {CARD} X:\Windows\mocha\CARD', rf'reg query {CARD}\{KEY}\Services\mochagpu /s',
          rf'reg query {CARD}\{KEY}\Enum\ACPI\MOCH0016\0', rf'reg query "{CARD}\{KEY}\Control\Class\{card.CLASS}\0000" /s',
          rf'reg query {CARD}\{KEY}\Control\GraphicsDrivers', rf'reg unload {CARD}']


def copy_key(source, a, target, b):
    """Everything but the addresses, which are the tablet's."""
    target.node_set_values(b, [dict(key=n, t=t, value=v) for n, (t, v) in card.values_of(source, a).items()])
    for c in source.node_children(a):
        name = source.node_name(c)
        if name != 'LogConf':
            copy_key(source, c, target, target.node_get_child(b, name) or target.node_add_child(b, name))


def enter(hive_file):
    def run(hive):
        """In place of pe.add_device()."""
        source = card.open_hive(hive_file)
        _, (theirs,) = card.desk.control_sets(source)
        _, (mine,) = card.desk.control_sets(hive)
        device = card.walk(source, theirs, 'Enum', 'ACPI', 'MOCH0016', '0')
        copy_key(source, device, hive, pe.path(hive, hive.root(), mine, 'Enum', 'ACPI', 'MOCH0016', '0'))
        card.register(hive, mine)
    return run


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('what', choices=('switch', 'signed'))
    for name in ('hive', 'build', 'firmware', 'out'):
        ap.add_argument(name, type=Path)
    ap.add_argument('--smp', type=int, choices=(1, 4), default=4)
    ap.add_argument('--timeout', type=int, default=900)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    content = card.files()
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-gpu-pe-') as tmp:
        os.chmod(tmp, 0o700)
        put = Path(tmp) / 'put'
        put.mkdir()
        files = []
        for (folder, name), data in content.items():
            if name != card.SYS:                                        # pe.py puts it there
                (put / name).write_bytes(data)
                files.append((put / name, '/' + '/'.join((*folder, name))))
        engine = 'model'
        if a.what == 'signed':
            engine = put / card.SYS
            engine.write_bytes(content[(card.DRIVERS, card.SYS)])
            (put / 'CARD').write_bytes(card.edit(a.hive.read_bytes())[0])
            files.append((put / 'CARD', 'mocha/CARD'))
        seen = pe.test(Path(tmp), a.out.resolve(), a.build.resolve(), a.firmware.resolve(), a.smp, a.timeout,
                       SWITCH if a.what == 'switch' else SIGNED, files=files, engine=engine, device=enter(a.hive))
    print(seen['end'], seen['seconds'], seen['done'])
    print('\n'.join(seen['info']))


if __name__ == '__main__':
    main()
