#!/usr/bin/env python3
"""Read the two original system DLLs straight from the 15035 Enterprise WIM (no mount)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

import pefile

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
REQUIRED = {'kernel32.dll': ('ExitProcess', 'GetStdHandle', 'WriteFile'),
            'user32.dll': ('GetDisplayConfigBufferSizes', 'QueryDisplayConfig')}


def evidence(wim, imagex, env):
    def run(*args):
        return subprocess.run([imagex, *args], env=env, cwd=HERE, capture_output=True, check=True).stdout

    tree = ET.fromstring(run('info', wim, '--xml'))
    image = tree.find("IMAGE[@INDEX='1']")
    if image is None or image.findtext('WINDOWS/ARCH') != '5' or image.findtext('WINDOWS/VERSION/BUILD') != '15035' or image.findtext('WINDOWS/EDITIONID') != 'Enterprise':
        raise ValueError('expected 15035 ARM32 Enterprise original install.wim index 1')
    with wim.open('rb') as f:
        digest = hashlib.file_digest(f, 'sha256').hexdigest()
    result = {'media': wim.name, 'index': 1, 'edition': 'Enterprise', 'wim_arch': 5, 'build': 15035,
              'wim_sha256': digest, 'dlls': {}}
    for dll, names in REQUIRED.items():
        raw = run('extract', wim, '1', f'/Windows/System32/{dll}', '--to-stdout')
        pe = pefile.PE(data=raw, fast_load=False)
        vi = pe.VS_FIXEDFILEINFO[0]
        version = [vi.FileVersionMS >> 16, vi.FileVersionMS & 65535, vi.FileVersionLS >> 16, vi.FileVersionLS & 65535]
        if pe.FILE_HEADER.Machine != 0x1c4 or pe.OPTIONAL_HEADER.Magic != 0x10b or version[:3] != [10, 0, 15035]:
            raise ValueError(f'{dll}: machine or version mismatch')
        symbols = {s.name.decode('ascii'): s for s in pe.DIRECTORY_ENTRY_EXPORT.symbols if s.name}
        exports = {}
        for n in names:
            s = symbols[n]
            if not s.address:
                raise ValueError(f'missing export: {n}')
            exports[n] = {'ordinal': s.ordinal, 'rva': hex(s.address),
                          'forwarder': s.forwarder.decode('ascii') if s.forwarder else None}
        result['dlls'][dll] = {'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw),
                               'machine': 'ARMNT/PE32', 'version': '.'.join(map(str, version)), 'exports': exports}
    return result


def main():
    root = PROJECT/'.deps/windows-tools'
    tools = root/'wimlib-noble-1.14.4/sysroot/usr'
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wim', type=Path, default=PROJECT/'.deps/windows-media/15035-arm32/sources/install.wim')
    parser.add_argument('--wimlib', type=Path, default=tools/'bin/wimlib-imagex')
    args = parser.parse_args()
    env = os.environ.copy()
    if args.wimlib == tools/'bin/wimlib-imagex':
        env['LD_LIBRARY_PATH'] = os.pathsep.join(str(v/'lib/x86_64-linux-gnu') for v in [tools, root/'sysroot/usr'])
    print(json.dumps(evidence(args.wim.resolve(), args.wimlib.resolve(), env), indent=2))


if __name__ == '__main__':
    main()
