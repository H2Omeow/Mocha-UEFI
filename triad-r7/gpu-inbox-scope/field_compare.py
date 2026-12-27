#!/usr/bin/env python3
"""Compare graphics in the boot-receipted Mocha RAM image and the stock desktop WIM; no device I/O."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import sys
import tempfile

sys.dont_write_bytecode = True
import pefile
import check as desktop

HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
media = runpy.run_path(str(ROOT / 'windows-desktop/touch-pe/media.py'))
need = desktop.need
BOOT = '2026-12-05-passive-state-origin-boot.json'
GPU = '2026-12-05-passive-state-origin-gpu.json'
BOOT_SHA = '2920d42bb5d8b92117b1951ccabe291db13417eab22d6cf3746431a31a7fb266'
GPU_SHA = '7b2ccdd3a7f376e6350a16ce506480fb221e33fc6d3f2d213c2ba8446a915724'
IMAGE_SHA = '3eefe8e6a428d170bb2ad2c4df307fd993be7b22662f1fd1c31b03f42930970b'
WIM_SHA = 'c2e1b28d067d9f5e04259a5951035bbaeed9c6c21790d06a4a5c9769ec4aa07e'
MEDIA_SHA = '8b16167849843a9bebe10ad3b4e2d5e4d0bf17b8713361dfb0a7e594b0e1f00f'
RECEIPT = HERE / 'field_compare.json'
DLLS = {'dxgi.dll': ('CreateDXGIFactory1', '69d2a303c6554d5395f631b1faae36b570dc76f8b07b4731f61a4498c63271b7'),
        'd3d11.dll': ('D3D11CreateDevice', 'ad2bcdf3a4db870fae79e2a7d892f9b54c6715786a92d6bba8c112e84b2ef16f'),
        'd3dcompiler_47.dll': ('D3DCompile', 'f8508145cf6637675f2b9d001264f41bf8819bfb257ba65a1b60bfd1031c677f')}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def pinned_json(path, expected):
    raw = path.read_bytes()
    need(sha(raw) == expected, 'receipt pin: '+path.name)
    return json.loads(raw)


def paths(wim):
    names = [s for s in media['run']('wimlib-imagex', 'dir', wim, 1).stdout.decode().splitlines() if s.startswith('/')]
    result = {s.casefold(): s for s in names}
    need(len(result) == len(names) and '/windows/system32' in result, 'missing/ambiguous image namespace')
    return result


def named(index, name):
    return sorted(p for k, p in index.items() if k.rsplit('/', 1)[-1] == name.casefold())


def runtime(wim, index, field):
    result = {}
    for name, (export, pin) in DLLS.items():
        copies = named(index, name)
        row = {'named_paths': copies, 'required_export': export, 'system32_provider': None}
        if field:
            need(not copies, 'unexpected staged render provider in field image: '+name)
        else:
            path = index['/windows/system32/'+name]
            data = media['wim_file'](wim, path)
            need(sha(data) == pin, 'desktop draw provider pin: '+name)
            with pefile.PE(data=data) as pe:
                need((pe.FILE_HEADER.Machine, pe.OPTIONAL_HEADER.Magic) == (0x1c4, 0x10b), 'not ARMNT PE32')
                sym, = (s for s in pe.DIRECTORY_ENTRY_EXPORT.symbols if s.name == export.encode())
                sec = pe.get_section_by_rva(sym.address & ~1)
                need(not sym.forwarder and sym.address & 1 and sec and sec.Characteristics & 0x20000000, 'not local Thumb code')
                row['system32_provider'] = dict(path=path, bytes=len(data), sha256=pin, export_rva=hex(sym.address))
        result[name] = row
    return result


def shared(field, index):
    rows = {}
    for name in ('basicdisplay.inf', 'basicrender.inf', 'BasicDisplay.sys', 'BasicRender.sys', 'dxgkrnl.sys'):
        stem, ext = name.lower().split('.')
        primary = ('/Windows/INF/' if ext == 'inf' else '/Windows/System32/drivers/') + name
        raw, _ = desktop.extract(primary)
        field_paths = [primary]
        if stem in desktop.PKGS:
            field_paths.append(desktop.REPO+desktop.PKGS[stem]+'/'+name)
        actual = [index[p.casefold()] for p in field_paths]
        for p in actual:
            need(media['wim_file'](field, p) == raw, 'desktop/field byte difference: '+p)
        row = {'bytes': len(raw), 'sha256': sha(raw), 'field_paths_compared': actual}
        if ext == 'inf':
            inf = desktop.inf(stem)
            need(inf['setup_class'].casefold() == 'system' and [s.casefold() for s in inf['models']] == ['root'+chr(92)+stem], 'expected root fallback')
            row['models'] = inf['models']
        elif stem != 'dxgkrnl':
            with pefile.PE(data=raw) as pe:
                row['static_entry_table'] = desktop.entry_table(pe, stem == 'basicdisplay')
        rows[name] = row
    return rows


def measure():
    boot = pinned_json(TRIAD/BOOT, BOOT_SHA)
    gpu = pinned_json(TRIAD/GPU, GPU_SHA)
    host = boot['host_image']
    need(gpu['same_session']['boot_receipt_sha256'] == BOOT_SHA and
         gpu['same_session']['host_image_sha256'] == host['sha256'] == IMAGE_SHA, 'photo to boot linkage')
    image = (TRIAD / host['path']).resolve(strict=True)
    proof = pinned_json((TRIAD / host['media_audit']).resolve(strict=True), MEDIA_SHA)
    need(host['media_audit_sha256'] == MEDIA_SHA and image.stat().st_size == host['bytes'] == 269516800 and
         media['sha'](image) == proof['sha256'] == IMAGE_SHA and proof['wim_sha256'] == WIM_SHA, 'wrong field media')
    need(media['sha'](desktop.WIM) == desktop.WIM_SHA, 'wrong desktop control')
    desktop.public_layout()
    with tempfile.TemporaryDirectory(prefix='mocha-inbox-gpu-') as tmp:
        w = Path(tmp)/'readback.wim'
        media['copy_wim'](media['fat_volume'](image, proof['layout']['disk_offset']), w)
        need(media['sha'](w) == WIM_SHA, 'wrong WIM in image')
        info = media['wim_index'](w)
        need((info['index'],info['architecture'],info['build']) == (1,'ARM','15035'), 'not the ARM 15035 boot index')
        field, desk = paths(w), paths(desktop.WIM)
        common = shared(w, field)
        separate = desktop.inf('display')
        need(not named(field,'display.inf') and len(named(desk,'display.inf')) > 0, 'separate desktop display INF')
        return {'schema': 'mocha-15035-field-graphics-comparison-v1', 'boot_receipt_sha256': BOOT_SHA,
                'photo_receipt_sha256': GPU_SHA, 'field_img_sha256': IMAGE_SHA, 'field_wim_sha256': WIM_SHA,
                'field_index': info, 'desktop_wim_sha256': desktop.WIM_SHA, 'desktop_index': 1,
                'paths_examined': {'field':len(field), 'desktop':len(desk)}, 'shared_files':common,
                'separate_display_inf':{'desktop_sha256': separate['sha256'], 'field_named_paths': []},
                'draw_runtime': {'field':runtime(w,field,True), 'desktop':runtime(desktop.WIM,desk,False)},
                'observed_pnp':{k:gpu['observed'][k] for k in ('target','present_exact_nodes','started','driver_loaded_flag','problem_code','inf','allocated')},
                'limits':'Preboot file identity, public entry tables and desktop exports only. No dynamic loader or GPU callback ran. Missing drawing libraries are separate from the observed board Code 28; fallback files and a readable display do not identify the rendering adapter.'}


def main():
    opts = argparse.ArgumentParser(description=__doc__)
    mode = opts.add_mutually_exclusive_group()
    mode.add_argument('--record-new', action='store_true', help='write a new receipt, never replace one')
    mode.add_argument('--verify', action='store_true', help='recompute and compare the existing receipt (default)')
    args = opts.parse_args()
    raw = (json.dumps(measure(), indent=2, sort_keys=True)+'\n').encode()
    if args.record_new:
        with RECEIPT.open('xb') as f:
            f.write(raw)
    else:
        need(raw == RECEIPT.read_bytes(), 'comparison differs from recorded result')
    print('Verified desktop and field graphics: 5 shared files, 3 desktop draw providers, 0 in field. Receipt:', sha(raw))


if __name__ == '__main__':
    main()
