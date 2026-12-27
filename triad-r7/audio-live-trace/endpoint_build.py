#!/usr/bin/python3 -B
"""Prepare and audit two independent ARMNT builds of the R7 audio endpoint launcher."""
import argparse
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

sys.dont_write_bytecode = True
from endpoint_media import HERE, LAUNCHER, LIVE_LAUNCHER, SCHEMA, archived_media

RECORDER_DEFINE = 'MOCHA_ENDPOINT_JOIN'
OLD_COFF = '2a4dc90a385e6675523ad38ea2d2f5d9ad5aafff725e997354a44ffb635afbdc'
HELPERS = {
    'monitor_build.py': '814fd76301a633a5f45fae1a0dc5814560cd9b21a3f5ec1f31d74b0ede590331',
    'launcher.py': '5f9ab6a0d159ae2e6548c3dc5cc038f7f3ac2f3bbb75b9d5a48099b18d621c26',
    'call_sites.py': 'c38dee4f5f7b5f39c43e58792c65c3b6629ed10b43ef35e50fcdfe700dd86cea',
}
SOURCES = (*HELPERS, 'monitor.c', 'endpoint_report.h', 'endpoint_bridge.h', 'endpoint_build.py',
           'endpoint_media.py', 'media.py', 'media_guard.py')


def audit_coff(data, monitor, require):
    """Check the endpoint object's whole external ABI and locate its sole bridge call."""
    machine, sections, stamp, table, count, optional, _ = struct.unpack_from('<HHIIIHH', data)
    require((machine, stamp, optional) == (0x1c4, 0, 0) and sections and count,
            'Expected a deterministic ARMNT COFF object')
    strings = table + 18 * count
    length, = struct.unpack_from('<I', data, strings)
    require(4 <= length <= len(data) - strings and 20 + 40 * sections <= table, 'Invalid COFF tables')
    defined, undefined = {}, {}
    index = 0
    while index < count:
        name, value, section, _, storage, aux = struct.unpack_from('<8sIhHBB', data, table + 18 * index)
        if storage == 2:
            if name[:4] == bytes(4):
                offset, = struct.unpack_from('<I', name, 4)
                require(4 <= offset < length, 'Invalid external symbol name')
                start = strings + offset
                name = data[start:data.index(b'\0', start, strings + length)]
            symbol = name.rstrip(b'\0').decode('ascii')
            require(0 <= section <= sections and symbol not in defined and symbol not in undefined,
                    'Unexpected or repeated external symbol: ' + symbol)
            if section:
                defined[symbol] = (section, value)
            else:
                require(value == 0, 'Unexpected COFF common symbol: ' + symbol)
                undefined[symbol] = index
        index += 1 + aux
    win32 = {'__imp_' + name for name in monitor.ETW + monitor.KERNEL}
    local = {'ml_line', 'ml_board_report'}
    require(index == count and defined.keys() == {'ml_begin', 'ml_finish'} and undefined.keys() == win32 | local,
            f'Unexpected endpoint COFF ABI: {sorted(defined)} / {sorted(undefined)}')
    finish_section, finish_offset = defined['ml_finish']
    calls = []
    for section in range(1, sections + 1):
        header = 20 + 40 * (section - 1)
        name, _, _, size, _, relocations, _, nrel, _, flags = struct.unpack_from('<8sIIIIIIHHI', data, header)
        require(name != b'.drectve' and nrel != 65535 and relocations + 10 * nrel <= len(data),
                'Unexpected COFF section directives or relocations')
        for offset, target, kind in struct.iter_unpack('<IIH', data[relocations:relocations + 10 * nrel]):
            if target == undefined['ml_board_report']:
                require(kind == 0x14 and section == finish_section and flags & 0x20000000 and
                        offset % 2 == 0 and offset + 4 <= size, 'Invalid Thumb bridge call relocation')
                calls.append(offset - finish_offset)
    require(len(calls) == 1, 'Expected one bridge call in the recorder object')
    return dict(definitions=sorted(defined), launcher_functions=sorted(local), win32=sorted(win32)), calls[0]


def build_one(work, live, monitor, launcher):
    work.mkdir()
    control = work / 'control.obj'
    compile_monitor = [monitor.CC, *monitor.FLAGS, '-c', HERE / 'monitor.c']
    subprocess.run([*compile_monitor, '-o', control], check=True)
    monitor.audit(control.read_bytes())
    live.require(live.sha(control) == OLD_COFF, 'Default monitor no longer reproduces the live-1 COFF')
    obj = work / 'endpoint.obj'
    subprocess.run([*compile_monitor, '-D' + RECORDER_DEFINE, '-o', obj], check=True)
    recorder = obj.read_bytes()
    coff, bridge_delta = audit_coff(recorder, monitor, live.require)
    raw, receipt = launcher.build(work, obj, live.digest(recorder))

    app = work / live.media.NAME
    wim = work / 'field.wim'
    proof = live.r.pinned_json(launcher.AUDIT, live.FIELD_PROOF)
    resources = proof['runtime_pins']
    src = SimpleNamespace(menu=(app / 'TRIAD.EXE').read_bytes(), proof=proof,
                          pins={n: row['sha256'] for n, row in resources.items()},
                          groups={n: row['group'] for n, row in resources.items()})
    native = live.launcher_checks(raw, src, wim, live.media.ref.names(wim), work / 'native-audit')
    signed = live.media.verify_packages(work, app)
    live.require(signed == proof['signed_packages'] and len(resources) == receipt['original_pin_count'] == 19 and
                 native['pe']['sha256'] == receipt['new_sha256'] != LIVE_LAUNCHER, 'Unexpected PE or original resources')
    receipt.update(bytes=len(raw), imports=native['pe']['imports'], guarded_entry=native['guarded_entry'],
                   runtime_pins=native['runtime_pins'], provider_sha256=native['provider_sha256'],
                   signed_packages=signed, source_image_sha256=live.SOURCE_SHA, field_receipt_sha256=live.FIELD_PROOF)
    with live.media.pefile.PE(data=raw) as pe:
        code = live.guard.Code(pe)
        match = re.findall(r'^\s*[0-9a-fA-F]{4}:[0-9a-fA-F]{8}\s+ml_board_report\s+([0-9a-fA-F]{8,16})\s',
                           (work / 'live.map').read_text(), re.M)
        live.require(len(match) == 1, 'Expected one linked ml_board_report')
        bridge = (int(match[0], 16) - code.base) & ~1
        site = int(receipt['symbols']['ml_finish'], 16) + bridge_delta
        ins = code.code(site, 4)
        live.require(len(ins) == 1 and ins[0].mnemonic == 'bl' and ins[0].size == 4 and
                     live.guard.imm(ins[0]) == bridge, 'Recorder bridge call did not resolve to the staged launcher')
        receipt['symbols']['ml_board_report'] = hex(bridge)
        receipt['board_report_call_rva'] = hex(site)
    receipt['schema'] = SCHEMA
    receipt['coff'] = dict(coff, defines=[RECORDER_DEFINE])
    receipt['live_1_coff_sha256'] = OLD_COFF
    receipt['launcher_helper_sha256'] = receipt.pop('source_sha256')
    return raw, recorder, receipt


def save(live, files):
    live.require(LAUNCHER.parent.resolve(strict=True) == LAUNCHER.parent, 'Redirected launcher output parent')
    with TemporaryDirectory(prefix='.audio-endpoint-', dir=LAUNCHER.parent) as tmp:
        stage = Path(tmp) / 'release'
        stage.mkdir()
        for name, data in files.items():
            (stage / name).write_bytes(data)
        try:
            live.r.publish_new(stage, LAUNCHER)
        except FileExistsError:
            live.require(LAUNCHER.resolve(strict=True) == LAUNCHER and LAUNCHER.is_dir() and
                         {p.name for p in LAUNCHER.iterdir()} == files.keys() and
                         all(live.unaliased(LAUNCHER / n).read_bytes() == b for n, b in files.items()),
                         'Existing endpoint launcher release differs; refusing replacement')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare', action='store_true', required=True, help='build twice and retain TRIAD.EXE and build.json')
    parser.parse_args()
    live = archived_media()
    def source_hashes():
        return {n: live.sha(live.unaliased(HERE / n)) for n in SOURCES}
    sources = source_hashes()
    live.require(all(sources[n] == pin for n, pin in HELPERS.items()), 'Changed live-1 build helper')
    monitor = live.load('endpoint_monitor_build', HERE / 'monitor_build.py', HELPERS['monitor_build.py'])
    launcher = live.load('endpoint_launcher', HERE / 'launcher.py', HELPERS['launcher.py'])
    original_hook = launcher.hook
    bridge = (HERE / 'endpoint_bridge.h').read_text(encoding='ascii')
    def endpoint_hook(text):
        anchor = '#include "../audio-state-field/menu.h"'
        return launcher.once(original_hook(text), anchor, anchor + '\n' + bridge)
    launcher.hook = endpoint_hook
    with TemporaryDirectory(prefix='mocha-r7-endpoint-', dir=live.SCRATCH) as tmp:
        one = build_one(Path(tmp) / 'one', live, monitor, launcher)
        two = build_one(Path(tmp) / 'two', live, monitor, launcher)
    live.require(one == two and sources == source_hashes(), 'Endpoint launcher, COFF, audits or source bytes differ across builds')
    raw, _, manifest = one
    manifest['sources_sha256'] = sources
    manifest['reproducible_build_sha256'] = [live.digest(run[0]) for run in (one, two)]
    manifest['reproducible_coff_sha256'] = [live.digest(run[1]) for run in (one, two)]
    files = {'TRIAD.EXE': raw, 'build.json': (json.dumps(manifest, sort_keys=True, indent=2) + '\n').encode('utf-8')}
    save(live, files)
    print(f'PASS {LAUNCHER / "TRIAD.EXE"} {len(raw)} bytes SHA256 {manifest["new_sha256"]}')
    print('PASS two identical launcher and recorder builds, entry guard, linked bridge, WIM imports and 19 resource pins')


if __name__ == '__main__':
    main()
