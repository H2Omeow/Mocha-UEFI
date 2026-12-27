#!/usr/bin/env python3
"""Compare pinned Switch sources with stock ARMNT 15035; never load a driver."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy

import capstone
from capstone.arm import ARM_REG_IP, ARM_REG_PC
import pefile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REV = 'f5327b6fd6222b4ef9ddec3d9e4d5621a2185047'
WIN = 'src/nouveau/vulkan/nvkmd/windows/'
PINS = {
    WIN+'kmt.c': '0d153f9b811e0ba54efef9ee2c24a8a2a6931eef',
    WIN+'kmt_native.c': '4e81fde6a4d71b8ad6c916c3d7687e15e647c294',
    WIN+'nvkmd_windows.c': '8c1f6e4cd883d0d1ae0920804831de92237c51b9',
    WIN+'adapter_abi.h': '55efc05823f30d71de8604b8f65f6975d9924b03',
    'tegra-x1-wddm/core/identity.h': 'cb1eafcf3e76430234ee32b843ef8e2c3c449b8d',
    'tegra-x1-wddm/windows/query.c': '8c4f6810819ccbcc13b824743024bfd689b30854',
    'src/gallium/drivers/nouveau/nvc0/nvc0_screen.c': 'f27b83465af040d398eed6e058c1774434a1e165',
    'src/nouveau/vulkan/nvk_physical_device.c': 'b8dc469a4de03e75f393ed61fd64b7088ac8aaa9',
}
WIM_SHA = '527e6fa915058247ff3e3bf886dc74fff1132044e574a92fcf5b7463fca5b178'
MODULES = {'gdi32.dll': 'f19d43ce0b0fa5001dbf9147f180274ff23c1f390b86a987ebb4c9556a81dd37',
           'win32u.dll': 'ecd297d0ead97251e2bc3956924763aeb3fe005e1eadd9eaa2e735a936c82651'}
API = 'api-ms-win-gdi-internal-uap-l1-1-0.dll'


def need(cond, message):
    if not cond:
        raise ValueError(message)


def donor(source):
    files = {}
    for path, oid in PINS.items():
        data = (source/path).read_bytes()
        need(hashlib.sha1(b'blob '+str(len(data)).encode()+bytes(1)+data).hexdigest() == oid, path)
        files[path] = data.decode()
    loader = files[WIN+'kmt.c']
    loads = sorted(set(re.findall(r'GetProcAddress\(gdi, "(D3DKMT\w+)"\)', loader)))
    need(loads == ['D3DKMTCloseAdapter','D3DKMTEnumAdapters3','D3DKMTQueryAdapterInfo'], 'GDI loader names')
    native = re.sub(r'/\*.*?\*/|//[^\n]*', '', files[WIN+'kmt_native.c'], flags=re.S)
    calls = sorted(set(re.findall(r'\b(D3DKMT\w+)\s*\(', native)))
    need(len(calls) == 31 and 'D3DKMTSubmitCommand' in calls, 'native KMT source calls')
    return loads, calls


def exports(pe):
    return {s.name.decode(): s for s in pe.DIRECTORY_ENTRY_EXPORT.symbols if s.name}


def check_thunk(pe, symbol, imports):
    need(not symbol.forwarder and symbol.address & 1, 'not a Thumb export')
    ip = symbol.address & ~1
    need(pe.get_section_by_rva(ip).Characteristics & 0x20000000, 'non-executable RVA')
    cs = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
    cs.detail = True
    ins = list(cs.disasm(pe.get_data(ip, 12), ip))
    need([i.mnemonic for i in ins] == ['movw','movt','ldr.w'], 'GDI thunk form')
    a, b, c = [i.operands for i in ins]
    need(a[0].reg == b[0].reg == c[1].mem.base == ARM_REG_IP and c[0].reg == ARM_REG_PC
         and c[1].mem.disp == 0, 'GDI thunk registers')
    address = (b[1].imm << 16) | a[1].imm
    dll, name = imports[address]
    need(dll == API and name == symbol.name.decode().replace('D3DKMT','NtGdiDdDDI',1), 'wrong IAT target')
    return {'export_rva': hex(symbol.address), 'iat_rva': hex(address-pe.OPTIONAL_HEADER.ImageBase),
            'api_set': dll, 'import': name}


def measure(source):
    loads, calls = donor(source)
    media = runpy.run_path(str(ROOT/'gpu-r6/board/audit_media.py'))
    wim = media['MEDIA']['enterprise']
    need(media['sha'](wim) == WIM_SHA, 'desktop WIM identity')
    modules = {}
    for name, pin in MODULES.items():
        buf = media['wim']('extract', wim, '1', '/Windows/System32/'+name, '--to-stdout')
        digest = hashlib.sha256(buf).hexdigest()
        need(digest == pin, name+' identity')
        with pefile.PE(data=buf) as pe:
            need(pe.FILE_HEADER.Machine == 0x1c4 and pe.OPTIONAL_HEADER.Magic == 0x10b, name+' ARMNT PE32')
            symbols = exports(pe)
            record = {'sha256': digest, 'bytes': len(buf), 'machine': 'ARMNT'}
            if name == 'gdi32.dll':
                imports = {i.address:(d.dll.decode().lower(),i.name.decode()) for d in pe.DIRECTORY_ENTRY_IMPORT
                           for i in d.imports if i.name}
                missing = [n for n in loads if n not in symbols]
                need(missing == ['D3DKMTEnumAdapters3'], 'unexpected adapter scan APIs')
                need(all(n in symbols for n in calls), 'native call missing')
                record.update(source_native_call_exports={n:hex(symbols[n].address) for n in calls},
                              missing_scan_exports=missing,
                              thunks={n:check_thunk(pe,symbols[n],imports) for n in ('D3DKMTEnumAdapters',
                                      'D3DKMTEnumAdapters2','D3DKMTQueryAdapterInfo','D3DKMTCloseAdapter')})
            else:
                names = sorted(n for n in symbols if n.startswith('NtGdiDdDDIEnumAdapters'))
                need(names == ['NtGdiDdDDIEnumAdapters','NtGdiDdDDIEnumAdapters2'], 'unexpected win32u enumeration')
                record.update(enumeration_exports={n:hex(symbols[n].address) for n in names})
            modules[name] = record
    return {'commit': REV, 'source_git_blobs': PINS, 'scan_import_names': loads, 'desktop_index': 1,
            'desktop_wim_sha256': WIM_SHA, 'modules': modules, 'native_call_name_count': len(calls),
            'scope': 'Offline source and export comparison only; no loader, kernel call, PnP, GPU or render executed.'}


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--source', type=Path, default=ROOT/'.deps'/('mesa-switch-woa-'+REV[:8]))
    mode = args.add_mutually_exclusive_group()
    mode.add_argument('--record', action='store_true')
    mode.add_argument('--verify', action='store_true', help='compare with the saved receipt (default)')
    opts = args.parse_args()
    output = json.dumps(measure(opts.source), indent=2, sort_keys=True)+'\n'
    receipt = HERE/'comparison.json'
    if opts.record:
        receipt.write_text(output)
    else:
        need(receipt.read_text() == output, 'receipt differs')
    print('PASS: stock ARMNT GDI has EnumAdapters2, not EnumAdapters3; 31/31 native names present; no GPU executed.')


if __name__ == '__main__':
    main()
