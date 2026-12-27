#!/usr/bin/python3 -B
"""Compare two private ARMNT board-draw diagnostics. No device or Windows guest."""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile

import pefile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
OLD = HERE.parent / 'gpu-render-interface'
FIELD = HERE.parent / 'gpu-inbox-scope' / 'field_compare.json'
SH = HERE / 'bytecode'
OUT = HERE / 'pair.json'
FROZEN = '7448b225170e4092ff52acfa890be54d01f2febe6d40d1d4068e86eab1667a3f'
FIELD_PIN = '5cfc840f293f93b7dfff5c673e6a8623040723a34137dd99ef3b46ab5de1f0ea'
PATCH = 'c5aab29913108bc034860b006ef5a8f534944db10e2ae1b6888b2424f3324c7e'
STAGED = '57bf539af821cf2c8907922b8a4b72614ac981d097aec84e42426a032a3cb540'
COMP = 'd3dcompiler_47.dll'

def need(ok, message):
    if not ok:
        raise ValueError(message)

def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def bound(path, expected):
    need(sha(path) == expected, 'Unexpected input: ' + str(path))

bound(OLD / 'verification.json', FROZEN)
prior = json.loads((OLD / 'verification.json').read_bytes())
for name, digest in prior['sources'].items():
    bound(OLD / name, digest)
sys.path.insert(0, str(OLD))
import verify as baseline
from test_arm import Binary
b = baseline.b


def stage(work):
    bound(HERE / 'fixed.patch', PATCH)
    dynamic, fixed = work / 'dynamic-src', work / 'fixed-src'
    baseline.prepare(dynamic)
    for name in ('binding', 'display'):
        bound(dynamic / (name + '.c'), prior['linked']['staged_' + name + '_sha256'])
    shutil.copytree(dynamic, fixed)
    (fixed / 'bytecode').mkdir()
    shutil.copyfile(SH / 'shaders.h', fixed / 'bytecode' / 'shaders.h')
    args = ['git', 'apply', '-p0', '--whitespace=error']
    for flags in (['--check'], []):
        b.run([*args, *flags, HERE / 'fixed.patch'], cwd=fixed)
    bound(fixed / 'display.c', STAGED)
    return dynamic, fixed


@contextmanager
def settings():
    keys = ('HERE', 'STATIC', 'SOURCES', 'SYMBOLS', 'LINKFLAGS', 'DYNAMIC')
    old = {k: getattr(b, k) for k in keys}
    try:
        b.STATIC = (*old['STATIC'], 'cfgmgr32.dll', 'setupapi.dll', 'gdi32.dll')
        b.SOURCES = (*old['SOURCES'], 'binding.c')
        b.SYMBOLS = {**old['SYMBOLS'], 'board_bound': 'binding.c', 'MochaCheckRenderPath': 'kmt_win.c',
                     'MochaQueryInterfaceRender': 'capability.c'}
        b.LINKFLAGS = [*old['LINKFLAGS'], 'kmt_win.c.obj', 'capability.c.obj']
        yield old['DYNAMIC']
    finally:
        for k, value in old.items():
            setattr(b, k, value)


def link_twice(work, inc, win, label):
    hashes = []
    for i in (1, 2):
        out = work / (label + str(i))
        out.mkdir()
        bound(baseline.kit_objects(out), prior['linked']['capability_sha256'])
        exe = b.compile_once(out, inc, win)
        hashes.append(sha(exe))
    need(hashes[0] == hashes[1], label + ': nonreproducible executable')
    meta = b.audit(exe, win)
    for provider, exports in prior['linked']['static_board_imports'].items():
        need(meta['imports'][provider] == exports, label + ': board imports changed')
    meta['reproducible_build_sha256'] = hashes
    return exe.read_bytes(), meta


def shader_locations(raw, shaders):
    found = {}
    with pefile.PE(data=raw, fast_load=True) as pe:
        for stage_name, data in shaders.items():
            need(len(data) >= 36 and data[:4] == b'DXBC' and struct.unpack_from('<I',data,24)[0] == len(data),
                 stage_name + ': invalid shader container length')
            need(raw.count(data) == 1, stage_name + ': shader not unique in executable')
            offset = raw.index(data)
            section, = [s for s in pe.sections if s.PointerToRawData <= offset and
                        offset + len(data) <= s.PointerToRawData + min(s.SizeOfRawData, s.Misc_VirtualSize)]
            rva = section.VirtualAddress + offset - section.PointerToRawData
            need(rva % 4 == 0 and section.Characteristics & 0xe0000000 == 0x40000000 and
                 pe.get_data(rva, len(data)) == data, stage_name + ': shader not aligned read-only data')
            found[stage_name] = dict(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data), rva=hex(rva),
                                     section=section.Name.rstrip(b'\0').decode('ascii'),
                                     section_flags=hex(section.Characteristics))
    return found


def media_scope(exports):
    bound(FIELD, FIELD_PIN)
    f = json.loads(FIELD.read_bytes())
    rt = f['draw_runtime']
    need(set(exports) == {'d3d11.dll','dxgi.dll'} and all(
         not rt['field'][k]['named_paths'] and rt['field'][k]['system32_provider'] is None and
         rt['desktop'][k]['system32_provider'] and [rt['desktop'][k]['required_export']] == exports[k]
         for k in exports), 'Unexpected field/desktop runtime evidence')
    return dict(field_comparison_sha256=FIELD_PIN, field_image_sha256=f['field_img_sha256'],
                field_wim_sha256=f['field_wim_sha256'], field_index=f['field_index'],
                field_missing_explicit_draw_libraries=sorted(exports), recorded_pnp=f['observed_pnp'])


def measure(build_only=False):
    media = b.identity()
    need(media == prior['media'], 'Unexpected target image')
    bound(b.SDK, b.SDK_SHA)
    include = b.verified_sdk(b.SDK)
    shaders = {k:(SH / ('Mocha' + k + '.cso')).read_bytes() for k in ('VS','PS')}
    with tempfile.TemporaryDirectory(prefix='mocha-fixed-shaders-') as tmp:
        work = Path(tmp)
        dynamic, fixed = stage(work)
        providers = work / 'providers'
        providers.mkdir()
        with settings() as original_dynamic:
            win = b.Providers(providers)
            b.HERE = dynamic
            dr, dm = link_twice(work, include, win, 'original')
            need(dm['sha256'] == prior['linked']['exe_sha256'] and dm['symbols_rva'] == prior['linked']['symbols_rva'],
                 'Original link does not reproduce the frozen board probe')
            b.HERE = fixed
            b.DYNAMIC = {k:v for k,v in original_dynamic.items() if k != COMP}
            fr, fm = link_twice(work, include, win, 'fixed')
    need(fm['imports'] == dm['imports'], 'Static imports changed')
    need(fm['resolutions'] == {k:v for k,v in dm['resolutions'].items() if k != COMP},
         'Expected only the explicit shader-compiler lookup to disappear')
    for token in ((COMP+'\0').encode('utf-16-le'), b'D3DCompile\0'):
        need(token.lower() in dr.lower() and token.lower() not in fr.lower(), 'Unexpected compiler literal')
    need(all(data not in dr for data in shaders.values()), 'Dynamic control contains a fixed shader')
    links = {k:{n:m[n] for n in ('bytes','sha256','dynamic_exports','reproducible_build_sha256')}
             for k,m in [('dynamic',dm),('fixed',fm)]}
    info = dict(schema='mocha-arm32-fixed-shader-pair-v1', frozen_receipt_sha256=FROZEN, media=media,
                links=links, field=media_scope(fm['dynamic_exports']),
                linked_shaders=shader_locations(fr,shaders), static_imports=fm['imports'],
                hardware_or_windows_run=False, field_image_or_policy_changed=False)
    if not build_only:
        from draw_checks import run
        info['draw'] = run(Binary(dr, dm), Binary(fr, fm), shaders['VS'], shaders['PS'])
        inputs = [HERE/'verify_pair.py', HERE/'draw_checks.py', HERE/'fixed.patch', SH/'shaders.h',
                  SH/'MochaVS.cso', SH/'MochaPS.cso']
        info['candidate_inputs'] = {str(x.relative_to(HERE)):sha(x) for x in inputs}
    return info


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    for switch in ('--build-only','--record','--verify'):
        mode.add_argument(switch, action='store_true')
    args = p.parse_args()
    result = measure(args.build_only)
    fresh = (json.dumps(result, indent=2, sort_keys=True) + '\n').encode('ascii')
    if args.record:
        with OUT.open('xb') as stream:
            stream.write(fresh)
    elif args.verify:
        need(OUT.read_bytes() == fresh, 'Fresh pair differs from recorded pair')
    print(json.dumps({k:result[k] for k in ('links','linked_shaders','field')}, indent=2, sort_keys=True))

if __name__ == '__main__':
    main()
