#!/usr/bin/python3 -B
"""Build and execute the private ARM32 render-interface test without Windows or hardware."""
import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

import pefile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = ROOT / 'cpu-gpu-check'
OLD = HERE.parent / 'gpu-identity'
KIT = ROOT / '.deps/wdk-rs5'
INC = KIT / 'Include/10.0.17763.0'
RECEIPT = HERE / 'verification.json'
sys.path.extend([str(BASE), str(OLD)])
import build as b
from test_arm import Binary

GDI = ['D3DKMTOpenAdapterFromDeviceName', 'D3DKMTQueryAdapterInfo', 'D3DKMTCloseAdapter']
NEW_IMPORTS = {
    'gdi32.dll': GDI,
    'setupapi.dll': ['SetupDiCreateDeviceInfoList', 'SetupDiOpenDeviceInterfaceW',
                     'SetupDiGetDeviceInterfaceDetailW', 'SetupDiDestroyDeviceInfoList'],
    'cfgmgr32.dll': ['CM_Get_Device_ID_List_SizeW', 'CM_Get_Device_ID_ListW', 'CM_Locate_DevNodeW',
                     'CM_Get_DevNode_PropertyW', 'CM_Get_Device_IDW', 'CM_Get_DevNode_Status',
                     'CM_Get_Device_Interface_List_SizeW', 'CM_Get_Device_Interface_ListW'],
}
PINS = {
    BASE / 'display.c': 'ef1464d34c1d3148925e3f913285358d9717f96f91b0f99efa001c4519775b82',
    OLD / 'display.patch': '455091b5e34071eaa01b9ad7910bec440ca4c64c03e05cb3abbbfed986313e7c',
    OLD / 'binding.c': '96e84c3365a895e77f7ab171b994a1a6c99be4e98cad53d980b5d03588064359',
    OLD / 'binding.h': '81bf399a8020b2e152d4afa3f590cd2f7c4a14b170fc795ebeb94764a66349d4',
    INC / 'km/d3dkmthk.h': 'e90209318412eaec3fa54f1fece41076e73e45370b1cf41fb8c28f2785f88cf5',
    INC / 'shared/ntddvdeo.h': '2a83329cc6f87abe14707b1d16ff6a224823151a310ea901af3ed149b23e5b87',
}


def prepare(tree):
    for path, sha in PINS.items():
        b.need(b.sha(path) == sha, 'Unexpected baseline: ' + str(path))
    tree.mkdir()
    for name in (*b.SOURCES, 'probe.h', 'inspect.h'):
        shutil.copyfile(BASE / name, tree / name)
    shutil.copyfile(OLD / 'binding.h', tree / 'binding.h')
    source = (OLD / 'binding.c').read_text()
    prefix, marker, rest = source.partition('\nint board_bound(')
    b.need(marker and 'owner_of(' in prefix and 'DisplayConfigGetDeviceInfo(' in rest, 'Unexpected witness source')
    (tree / 'binding.c').write_text(prefix + '\n' + (HERE / 'witness.c').read_text())
    b.run(['patch', '--batch', '--forward', '--fuzz=0', '-p0', '-i', OLD / 'display.patch'], cwd=tree,
          stdout=sys.stderr)


def kit_objects(directory):
    paths = [INC / 'km', INC / 'shared', INC / 'km/crt', KIT / 'VC/14.15.26726/include']
    roots = [{'type': 'directory', 'name': str(path), 'contents': [
        {'type': 'file', 'name': f.name, 'external-contents': str(f)}
        for f in sorted(path.iterdir()) if f.is_file()]} for path in paths]
    (directory / 'vfs.json').write_text(json.dumps({'version': 0, 'case-sensitive': False, 'roots': roots}))
    flags = ['--target=thumbv7-pc-windows-msvc', '-mcpu=cortex-a15', '-mfpu=none', '-mno-unaligned-access',
             '-ffreestanding', '-fno-vectorize', '-fno-slp-vectorize', '-mno-incremental-linker-compatible',
             '-fms-extensions', '-fms-compatibility-version=19.15', '-std=c11', '-O2', '-Wall', '-Wextra',
             '-Werror', '-D_ARM_=1', '-D_KERNEL_MODE=1', '-D_WIN32_WINNT=0x0A00', '-DNTDDI_VERSION=0x0A000003',
             '-DDXGKDDI_INTERFACE_VERSION=0x300e', '-ivfsoverlay', 'vfs.json']
    for path in paths:
        flags += ['-isystem', str(path)]
    for name in ('capability.c', 'kmt_win.c'):
        b.run([b.CLANG, *flags, '-c', HERE / name, '-o', name + '.obj'], cwd=directory)
    dll = directory / 'capability.dll'
    b.run([b.LINK, '/dll', '/noentry', '/nodefaultlib', '/machine:arm', '/subsystem:console,10.00',
           '/timestamp:0', '/export:MochaQueryInterfaceRender', '/out:' + dll.name, 'capability.c.obj'], cwd=directory)
    with pefile.PE(str(dll)) as pe:
        h = pe.OPTIONAL_HEADER
        b.need((pe.FILE_HEADER.Machine, h.Magic, h.AddressOfEntryPoint) == (0x1c4, 0x10b, 0) and
               not any(h.DATA_DIRECTORY[i].Size for i in (1, 4, 9, 13)) and
               [e.name for e in pe.DIRECTORY_ENTRY_EXPORT.symbols] == [b'MochaQueryInterfaceRender'],
               'Unexpected isolated capability container')
    return dll


def measure(build_only=False):
    media = b.identity()
    b.need(b.sha(b.SDK) == b.SDK_SHA, 'Unexpected host SDK headers')
    include = b.verified_sdk(b.SDK)
    old = b.HERE, b.STATIC, b.SOURCES, b.SYMBOLS, b.LINKFLAGS
    with tempfile.TemporaryDirectory(prefix='mocha-render-interface-') as tmp:
        work = Path(tmp)
        tree = work / 'src'
        prepare(tree)
        build_rows = []
        try:
            b.HERE = tree
            # SetupAPI also exports CM names on 15035. Prefer their declared provider.
            b.STATIC = (*b.STATIC, 'cfgmgr32.dll', 'setupapi.dll', 'gdi32.dll')
            b.SOURCES = (*b.SOURCES, 'binding.c')
            b.SYMBOLS = {**b.SYMBOLS, 'board_bound': 'binding.c', 'MochaCheckRenderPath': 'kmt_win.c',
                         'MochaQueryInterfaceRender': 'capability.c'}
            b.LINKFLAGS = [*b.LINKFLAGS, 'kmt_win.c.obj', 'capability.c.obj']
            providers = work / 'providers'
            providers.mkdir()
            win = b.Providers(providers)
            for label in ('first', 'second'):
                dst = work / label
                dst.mkdir()
                dll = kit_objects(dst)
                exe = b.compile_once(dst, include, win)
                build_rows.append((b.sha(exe), b.sha(dll)))
            b.need(build_rows[0] == build_rows[1], 'Non-reproducible render test')
            meta = b.audit(exe, win)
            cm_setup_aliases = sorted(set(NEW_IMPORTS['cfgmgr32.dll']) & set(win.exports('setupapi.dll')))
            b.need(cm_setup_aliases, 'Expected overlapping CM exports in the target SetupAPI')
            for dllname, entries in NEW_IMPORTS.items():
                actual = meta['imports'][dllname]
                b.need(actual == sorted(entries), f'Unexpected imports for {dllname}: {actual!r}')
            b.need('user32.dll' not in meta['imports'], 'New route must not depend on CCD')
        finally:
            b.HERE, b.STATIC, b.SOURCES, b.SYMBOLS, b.LINKFLAGS = old
        meta['reproducible_build_sha256'] = [row[0] for row in build_rows]
        linked = dict(exe_bytes=meta['bytes'], exe_sha256=meta['sha256'], capability_sha256=build_rows[0][1],
                      cfgmgr_names_also_exported_by_setupapi=cm_setup_aliases,
                      reproducible_builds=len(build_rows), symbols_rva=meta['symbols_rva'],
                      static_board_imports={key: meta['imports'][key] for key in NEW_IMPORTS},
                      staged_binding_sha256=b.sha(tree / 'binding.c'), staged_display_sha256=b.sha(tree / 'display.c'))
        if build_only:
            return linked
        import replay
        import draw_replay
        import target
        return dict(target=target.run(), media=media, linked=linked, capability=replay.run(dll),
                    board_draw=draw_replay.run(Binary(exe.read_bytes(), meta)),
                    sources={n: b.sha(HERE / n) for n in ('capability.c', 'capability.h', 'kmt_win.c', 'witness.c',
                             'replay.py', 'draw_replay.py', 'target.py', 'verify.py')},
                    hardware_or_windows_run=False, policy_or_image_changed=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    for mode in ('--build-only', '--record', '--verify'):
        group.add_argument(mode, action='store_true')
    opt = parser.parse_args()
    result = measure(opt.build_only)
    if opt.build_only:
        print(json.dumps(result, indent=2, sort_keys=True)); return
    data = (json.dumps(result, indent=2, sort_keys=True, ensure_ascii=True) + '\n').encode('ascii')
    if opt.record:
        with RECEIPT.open('xb') as f:
            f.write(data)
    else:
        b.need(data == RECEIPT.read_bytes(), 'Fresh measurements differ from verification.json')
    print('Verified:', result['linked']['exe_sha256'], '; capability:', result['capability'],
          '; integrated:', result['board_draw'].get('counts', 'see receipt'))


if __name__ == '__main__':
    main()
