#!/usr/bin/python3
"""Offline only: hash inputs, inspect actual user-mode exports, build/replay in temp, remove all outputs."""
import json
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import pefile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = ROOT / 'cpu-gpu-check'
sys.path.insert(0, str(BASE))
import build as b
from test_arm import Binary
from fixtures import released_counterexample, run_cases

PE = ROOT / 'build/windows-triad-r7/media/pe1/boot.wim'
PE_SHA = '51d4b423ac29b2a128248dee001813e587df6607d237d3339d335934d679e561'
DISPLAY_SHA = 'ef1464d34c1d3148925e3f913285358d9717f96f91b0f99efa001c4519775b82'
GATE = {'cfgmgr32.dll': ['CM_Get_Device_ID_List_SizeW', 'CM_Get_Device_ID_ListW',
                         'CM_Locate_DevNodeW', 'CM_Get_Device_IDW', 'CM_Get_DevNode_PropertyW',
                         'CM_Get_DevNode_Status'],
        'setupapi.dll': ['SetupDiCreateDeviceInfoList','SetupDiOpenDeviceInterfaceW',
                         'SetupDiGetDeviceInterfaceDetailW','SetupDiDestroyDeviceInfoList'],
        'user32.dll': ['DisplayConfigGetDeviceInfo']}


class Providers(b.Providers):
    """Reuse the release's ARM Thumb/forwarder checks, with a separately pinned WIM per OS."""
    def __init__(self, tmp, wim):
        self.tmp, self.image = tmp, wim
        self.tables, self.files = {}, {}
        tmp.mkdir()
        self.extract(['apisetschema.dll'])
        with pefile.PE(str(self.files['apisetschema.dll']), fast_load=True) as pe:
            self.apisets = b.schema_v6(pe)

    def extract(self, names):
        b.wim('extract', self.image, '1', *('/Windows/System32/'+n for n in names),
              '--dest-dir='+str(self.tmp), '--no-acls', stdout=subprocess.DEVNULL)
        paths = {p.name.lower():p for p in self.tmp.iterdir() if p.is_file()}
        self.files.update({n:paths[n] for n in names})


def capabilities(tmp, wim, expected_sha, edition):
    b.need(b.sha(wim)==expected_sha, 'unexpected WIM: '+str(wim))
    xml = ET.fromstring(b.wim('info', wim, '--xml', stdout=subprocess.PIPE).stdout)
    image = xml.find("./IMAGE[@INDEX='1']")
    info = tuple(image.findtext('WINDOWS/'+k) for k in ('ARCH', 'EDITIONID', 'VERSION/BUILD'))
    b.need(info==('5', edition, '15035'), f'wrong WIM index 1: {info}')
    raw = b.wim('dir',wim,'1','--path=/Windows/System32',capture_output=True,text=True).stdout
    files = {s.strip().lower() for s in raw.splitlines()}
    draw_present = {dll for dll in b.DYNAMIC if '/windows/system32/'+dll in files}
    expected_draw = set(b.DYNAMIC) if edition == 'Enterprise' else set()
    b.need(draw_present == expected_draw, f'unexpected draw libraries in {wim}: {sorted(draw_present)}')
    providers = Providers(tmp, wim)
    for dll, names in {**GATE, **b.DYNAMIC}.items():
        if '/windows/system32/'+dll not in files:
            b.need(edition=='WindowsPE' and dll in b.DYNAMIC, 'missing required DLL '+dll)
            print(edition, dll, 'absent from System32')
            continue
        rows = [n+'@'+providers.resolve(dll,n)['thumb_export_rva'] for n in names]
        print(edition, dll, b.sha(providers.files[dll]), ', '.join(rows))
    return providers


def main():
    b.need(b.sha(b.SDK)==b.SDK_SHA and b.sha(BASE/'display.c')==DISPLAY_SHA, 'wrong SDK archive/display.c')
    baseline = b.OUT/b.EXE
    b.need(b.sha(baseline)=='ac779bf1893ae88cd05f648a7386c276ce006e12220e94fb38a4c89e33f46687', 'wrong baseline EXE')
    released_counterexample(Binary(baseline.read_bytes(),json.loads((b.OUT/'build.json').read_text())))
    include = b.verified_sdk(b.SDK)
    for header in ('wingdi.h','winuser.h','cfgmgr32.h','setupapi.h','devpkey.h','dxgi.h'):
        print('header',header,b.sha(include/header))
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-identity-') as work:
        temp = Path(work).resolve()
        win = capabilities(temp/'desktop',b.WIM,b.WIM_SHA,'Enterprise')
        passive = capabilities(temp/'passive',PE,PE_SHA,'WindowsPE')
        sys.path.append(str(ROOT / 'windows-desktop/touch-pe'))
        from media import copy_wim, fat_volume

        menu_image = ROOT / ('build/windows-triad-r7/ram-passive-audio-host-path-1/'
                             'mocha-triad-passive-audio-host-path-1.img')
        b.need(b.sha(menu_image) == 'b2718f1448a46bf01949e75b8da5839b7f30e4e216a8eee24540e89e1fb86931',
               'wrong menu 9 RAM image')
        menu_wim = temp / 'menu9.wim'
        copy_wim(fat_volume(menu_image, 968704), menu_wim)
        print('Menu 9 candidate:')
        menu = capabilities(temp/'menu9', menu_wim,
                            'd3ca4c7af415573f369c5ce79a41445f9c27bae18b488e8f6df982f0321ffaa3', 'WindowsPE')
        for dll in GATE:
            b.need(b.sha(menu.files[dll]) == b.sha(passive.files[dll]),
                   f'menu 9 and passive WinPE differ in {dll}')
        src = temp/'private-src'; src.mkdir()
        for filename in (*b.SOURCES,'inspect.h','probe.h'):
            shutil.copyfile(BASE/filename,src/filename)
        for filename in ('binding.c','binding.h'):
            shutil.copyfile(HERE/filename,src/filename)
        b.run(['patch','--batch','--forward','--fuzz=0','-p0','-i',HERE/'display.patch'],cwd=src)
        # Only this disposable process and temporary source tree see the overlay.
        b.HERE = src
        b.STATIC = (*b.STATIC, *GATE)
        b.SOURCES = (*b.SOURCES,'binding.c')
        b.SYMBOLS = {**b.SYMBOLS,'board_bound':'binding.c'}
        builds = []
        for subdir in ('first','second'):
            dst=temp/subdir; dst.mkdir(); builds.append(b.compile_once(dst,include,win))
        hashes=[b.sha(x) for x in builds]; b.need(hashes[0]==hashes[1], 'non-reproducible private test code')
        meta=b.audit(builds[-1],win)
        for dll, names in GATE.items():
            b.need(meta['imports'][dll]==sorted(names), 'unexpected identity imports for '+dll)
        print('private synthetic test PE:',meta['bytes'],'bytes',hashes[0])
        meta['reproducible_build_sha256']=hashes
        run_cases(Binary(builds[-1].read_bytes(),meta))
    b.need(not temp.exists(), 'temporary outputs were not cleaned')
    print('Removed temporary providers, patched copy, objects, import libraries and test PEs.')


if __name__=='__main__':
    main()
