#!/usr/bin/env python3
"""Stage only the ARM KMDF 1.21 client inputs from the project's Microsoft EWDK."""
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parents[1] / 'touch-platform'))
import stage_wdk_rs5 as ewdk

CACHE = HERE / '.build' / 'kmdf-1.21'
HEADERS = 'Include/wdf/kmdf/1.21'
LIBRARIES = 'Lib/wdf/kmdf/arm/1.21'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--direct', action='store_true', help='connect directly to Microsoft')
    args = parser.parse_args()
    volume = ewdk.Volume(args.direct)
    files = []
    for directory in (HEADERS, LIBRARIES):
        origin = f'{ewdk.KIT}/{directory}'
        for name, entry in volume.directory(volume.locate(origin)).items():
            if not (name.lower().endswith('.h') or name.lower() in ('wdfldr.lib', 'wdfdriverentry.lib')):
                continue
            kind, size, extents = volume.entry(entry)
            if kind != 5 or len(extents) != 1:
                raise ValueError(f'Unexpected EWDK file allocation for {name}')
            files.append((extents[0][0], size, f'{directory}/{name}', f'{origin}/{name}'))
    manifest = ewdk.stage(volume, files, CACHE)
    if not {f'{HEADERS}/wdf.h', f'{LIBRARIES}/wdfdriverentry.lib', f'{LIBRARIES}/wdfldr.lib'} <= manifest.keys():
        raise ValueError('Incomplete KMDF 1.21 client kit')
    (CACHE / 'manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + chr(10))
    print(f'{len(manifest)} client files, {sum(item["bytes"] for item in manifest.values()):,} bytes in {CACHE}')


if __name__ == '__main__':
    main()
