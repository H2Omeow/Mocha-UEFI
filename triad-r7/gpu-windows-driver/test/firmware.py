#!/usr/bin/python3 -B
"""Firmware for the virtual machine with the tablet's GPU device in its ACPI tables (host only; no device).

Windows 15035 takes a display adapter only from the PCI or the ACPI bus (dxgkrnl's AddDevice refuses every other one
with C00000BB), so the test driver needs an ACPI device. The node is the tablet's own \\_SB.G20A: same hardware id, same
two interrupt lines, two register blocks of the same size. Only their addresses differ, because the tablet's lie in this
machine's RAM; at the addresses used here the machine has nothing.

Everything else is the firmware of ../../qemu-halext-timer (ctl, ctl4), built by that folder's own code from the same
pinned sources; nothing is written there.

  firmware.py OUT        makes OUT/fw-gpu/u-boot.bin (1 CPU) and OUT/fw-gpu4/u-boot.bin (4 CPUs)
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1] / 'qemu-halext-timer'
NODE = '''DefinitionBlock ("", "SSDT", 2, "MOCHA ", "GPUTEST ", 1)
{
    Scope (\\_SB)
    {
        Device (G20A)
        {
            Name (_HID, "MOCH0016")
            Name (_UID, Zero)
            Name (_STA, 0x0F)
            Name (_CRS, ResourceTemplate ()
            {
                Memory32Fixed (ReadWrite, 0x30000000, 0x01000000)
                Memory32Fixed (ReadWrite, 0x31000000, 0x01000000)
                Interrupt (ResourceConsumer, Level, ActiveHigh, Exclusive) { 0xBD }
                Interrupt (ResourceConsumer, Level, ActiveHigh, Exclusive) { 0xBE }
            })
        }
    }
}
'''


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    sys.modules[name] = module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def with_node(fw, text, work):
    """The USB controller's table gets the node's terms behind its own; its length and checksum follow."""
    (work / 'node.asl').write_text(NODE)
    subprocess.run([fw.IASL, '-p', work / 'node', work / 'node.asl'], check=True, stdout=subprocess.DEVNULL)
    terms = (work / 'node.aml').read_bytes()[36:]
    found = re.findall(r'static const u8 ehci_aml\[\] = \{([^}]*)\};', text)
    if len(found) != 1:
        raise SystemExit('FAIL: the USB controller table is not where it was')
    table = bytearray(int(w, 0) for w in found[0].split(',') if w.strip())
    if table[:4] != b'SSDT' or int.from_bytes(table[4:8], 'little') != len(table) or sum(table) & 255:
        raise SystemExit('FAIL: the USB controller table is not a table')
    table += terms
    table[4:8] = len(table).to_bytes(4, 'little')
    table[9] = 0
    table[9] = -sum(table) & 255
    return text.replace(found[0], ' ' + ', '.join(f'0x{b:02x}' for b in table) + ' ')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('out', type=Path)
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    fw = load('halext_build_fw', LAB / 'build_fw.py')
    shutil.copyfile(LAB / 'park.S', out / 'park.S')
    fw.HERE = out                               # where its build() writes
    snapshot = (fw.OLD / 'firmware-src/cmd/mocha_winacpi.c').read_text()
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-fw-', dir='/var/tmp') as tmp:
        work = Path(tmp)
        one = with_node(fw, snapshot, work)
        four = with_node(fw, fw.smp4_source(snapshot, work), work)
        result = {name: fw.build(work, name, source) for name, source in (('gpu', one), ('gpu4', four))}
    if (out / 'park-boot.bin').read_bytes() != (LAB / 'park-boot.bin').read_bytes():
        raise SystemExit('FAIL: the parking code differs from the lab\'s')
    (out / 'firmware.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({k: v['sha256'] for k, v in result.items()}))


if __name__ == '__main__':
    os.nice(5)
    main()
