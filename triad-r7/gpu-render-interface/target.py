#!/usr/bin/python3 -B
"""Read the Enterprise ARM32 15035 WIM and print static GPU interface evidence."""
import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess
from uuid import UUID
from xml.etree import ElementTree

import capstone
from capstone.arm import ARM_OP_IMM, ARM_OP_MEM, ARM_OP_REG, ARM_REG_IP, ARM_REG_PC
import pefile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REF = runpy.run_path(str(HERE.parent / 'gpu-switch-reference/check.py'))
BASE = runpy.run_path(str(ROOT / 'cpu-gpu-check/build.py'))
need = REF['need']
EXPORTS = ('D3DKMTOpenAdapterFromDeviceName', 'D3DKMTQueryAdapterInfo', 'D3DKMTCloseAdapter')
ARRIVAL = UUID('1ca05180-a699-450a-9a0c-de4fbe3ddd89')
PINS = {
    **REF['MODULES'],
    'apisetschema.dll': 'dba90812ba9ab95b8f3f5dcf051f61626d95a786bf99e1b56b8f1487df840f01',
    'gdi32full.dll': '6f480040bfddc77e17f09b0575eabfe16adc54967fc6a325fc6d2166897b3202',
    'dxdiagn.dll': '124e2a8c11fbf3b8451a9f8d198168c498a10a68d05c862cb1020c263ccfc84d',
}


class ThumbImage:
    def __init__(self, pe):
        self.pe = pe
        self.base = pe.OPTIONAL_HEADER.ImageBase
        self.cs = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
        self.cs.detail = True
        self.imports = {i.address: (d.dll.decode().lower(), i.name.decode())
                        for d in getattr(pe, 'DIRECTORY_ENTRY_IMPORT', ()) for i in d.imports if i.name}

    def decode(self, rva, count):
        sec = self.pe.get_section_by_rva(rva)
        need(rva % 2 == 0 and sec and sec.Characteristics & 0x20000000, f'code RVA {rva:#x}')
        ins = list(self.cs.disasm(self.pe.get_data(rva, 4 * count), rva, count=count))
        need(len(ins) == count and ins[-1].address + ins[-1].size <= sec.VirtualAddress + sec.Misc_VirtualSize,
             f'incomplete Thumb code at {rva:#x}')
        return ins

    def expect(self, rva, *ops):
        actual = tuple(i.mnemonic.removesuffix('.w') + ' ' + i.op_str for i in self.decode(rva, len(ops)))
        need(actual == ops, f'{rva:#x}: expected {ops!r}, found {actual!r}')

    def literal_va(self, rva, reg):
        ins, = self.decode(rva, 1)
        dst, src = ins.operands
        need(ins.mnemonic.removesuffix('.w') == 'ldr' and dst.type == ARM_OP_REG and ins.reg_name(dst.reg) == reg
             and src.type == ARM_OP_MEM and src.mem.base == ARM_REG_PC and not src.mem.index,
             f'expected PC-relative {reg} load at {rva:#x}')
        return self.pe.get_dword_at_rva(((rva + 4) & ~3) + src.mem.disp)

    def import_at(self, site, reg, dll, name):
        need(self.imports.get(self.literal_va(site, reg)) == (dll, name), f'{site:#x}: expected {dll}!{name}')

    def entry(self, name):
        symbol = REF['exports'](self.pe).get(name)
        need(symbol and not symbol.forwarder and symbol.address & 1, f'missing local Thumb export {name}')
        return symbol.address

    def thunk(self, name, dll, imported):
        entry = self.entry(name)
        low, high, jump = self.decode(entry & ~1, 3)
        need((low.mnemonic, high.mnemonic, jump.mnemonic) == ('movw', 'movt', 'ldr.w'), f'{name} thunk form')
        for mov in (low, high):
            dst, imm = mov.operands
            need(dst.type == ARM_OP_REG and dst.reg == ARM_REG_IP and imm.type == ARM_OP_IMM, f'{name} IAT address')
        pc, ptr = jump.operands
        need(pc.type == ARM_OP_REG and pc.reg == ARM_REG_PC and ptr.type == ARM_OP_MEM and
             ptr.mem.base == ARM_REG_IP and not ptr.mem.index and ptr.mem.disp == 0, f'{name} IAT jump')
        va = (high.operands[1].imm << 16) | low.operands[1].imm
        need(self.imports.get(va) == (dll, imported), f'{name} expected IAT target {dll}!{imported}')
        return {'export_rva': hex(entry), 'iat_rva': hex(va - self.base), 'import_dll': dll, 'import': imported,
                'thumb_instructions': [i.mnemonic + ' ' + i.op_str for i in (low, high, jump)]}


def windows_usage(dx):
    """Trace the SetupAPI success branch into dxdiagn's device-name open."""
    for site, name in ((0x16b72, 'SetupDiGetClassDevsW'), (0x16be6, 'SetupDiEnumDeviceInterfaces'),
                       (0x16c00, 'SetupDiGetDeviceInterfaceDetailW'), (0x16c38, 'SetupDiGetDeviceInterfaceDetailW')):
        dx.import_at(site, 'r4', 'setupapi.dll', name)
    for site, reg in ((0x16b74, 'r0'), (0x16bea, 'r2')):
        rva = dx.literal_va(site, reg) - dx.base
        need(UUID(bytes_le=dx.pe.get_data(rva, 16)) == ARRIVAL, f'display arrival class at {site:#x}')
    dx.expect(0x16b76, 'movs r3, #0x12', 'ldr r4, [r4]', 'movs r2, #0', 'movs r1, #0', 'blx r4')
    dx.expect(0x16bfa, 'blx r4')
    dx.expect(0x16c18, 'blx r4')
    dx.expect(0x16c36, 'movs r3, #6')
    dx.expect(0x16c3a, 'str r3, [r6]')
    dx.expect(0x16c46, 'ldr r4, [r4]', 'mov r2, r6', 'adds r1, r7, #0x10', 'blx r4',
              'cmp r0, #1', 'bne #0x16c5e', 'adds r1, r6, #4', 'adds r0, r7, #0x50', 'bl #0x1482c')
    # The local string stores its UTF-16 buffer at +0xc. Copy from DevicePath and append the terminator.
    dx.import_at(0x14846, 'r3', 'kernel32.dll', 'lstrlenW')
    dx.expect(0x1484c, 'blx r3', 'mov r2, r0', 'mov r0, r4', 'mov r1, r5', 'bl #0x14a8c')
    dx.expect(0x14aaa, 'ldr r0, [r5, #0xc]', 'lsls r2, r4, #1', 'mov r1, r6', 'bl #0x333ac',
              'ldr r3, [r5, #0xc]', 'movs r2, #0', 'str r4, [r5, #0x10]', 'strh r2, [r3, r4, lsl #1]')
    dx.expect(0x16c66, 'adds r3, r7, #0x50', 'adds r2, r7, #0x30', 'mov r1, r4', 'str sb, [sp]', 'bl #0x16740')
    dx.expect(0x16752, 'str r3, [r7, #0x18]')

    # The function obtains its three pointers by name from the GDI library handle.
    suffix = (r'\gdi32.dll' + chr(0)).encode('utf-16-le')
    need(dx.pe.get_data(dx.literal_va(0x1679c, 'r1') - dx.base, len(suffix)) == suffix, 'GDI library name')
    dx.import_at(0x167a6, 'r3', 'kernel32.dll', 'LoadLibraryW')
    dx.expect(0x167ae, 'blx r3', 'mov r6, r0')
    open_name, query_name, close_name = EXPORTS
    for name, iat, string in ((open_name, 0x167ba, 0x167bc), (close_name, 0x167c2, 0x167c4),
                              (query_name, 0x167ce, 0x167d0)):
        dx.import_at(iat, 'r3', 'kernel32.dll', 'GetProcAddress')
        need(dx.pe.get_string_at_rva(dx.literal_va(string, 'r1') - dx.base) == name.encode(), name + ' lookup')
    dx.expect(0x167be, 'ldr r3, [r3]', 'blx r3')
    dx.expect(0x167c6, 'mov r4, r0', 'ldr r3, [r3]', 'mov r0, r6', 'blx r3')
    dx.expect(0x167d2, 'mov sb, r0', 'ldr r3, [r3]', 'str r0, [r7, #0x34]', 'mov r0, r6', 'blx r3')
    dx.expect(0x167e0, 'str r0, [r7, #0x2c]')

    # ARM32 open request at frame+8: path, handle, then the two LUID words.
    dx.expect(0x16802, 'ldr r3, [r7, #0x18]')
    dx.expect(0x1680a, 'ldr r3, [r3, #0xc]', 'str r3, [r7, #8]')
    dx.expect(0x16814, 'adds r0, r7, #8', 'blx r4', 'cmp r0, #0', 'bne #0x16adc')
    dx.expect(0x168aa, 'ldrd r1, r2, [r7, #0x10]')
    dx.expect(0x168ee, 'ldr r3, [r7, #0xc]', 'str r8, [r7, #0x48]', 'ldr r8, [r7, #0x2c]',
              'str r3, [r7, #0x40]', 'movs r3, #0xf', 'str r3, [r7, #0x44]', 'movs r3, #4', 'str r3, [r7, #0x4c]')
    dx.expect(0x1690a, 'adds r0, r7, #0x40', 'blx r8')
    dx.expect(0x16a7c, 'ldr r3, [r7, #0xc]', 'mov r0, sb', 'str r3, [r7, #0x38]')
    dx.expect(0x16a88, 'adds r0, r7, #0x38', 'blx sb')
    return {
        'module': 'dxdiagn.dll', 'interface_class': 'GUID_DISPLAY_DEVICE_ARRIVAL', 'guid': str(ARRIVAL),
        'setupapi_call_rvas': {'SetupDiGetClassDevsW': '0x16b7e', 'SetupDiEnumDeviceInterfaces': '0x16bfa',
                               'SetupDiGetDeviceInterfaceDetailW': ['0x16c18', '0x16c4e']},
        'class_devs_flags': 'DIGCF_PRESENT | DIGCF_DEVICEINTERFACE (0x12)',
        'device_path': {'detail_cbSize': 6, 'path_offset': 4, 'path_copy_call_rva': '0x16c5a',
                        'open_request_path_store_rva': '0x1680c'},
        'get_proc_address_call_rvas': {open_name: '0x167c0', query_name: '0x167da', close_name: '0x167cc'},
        'kmt_call_rvas': {open_name: '0x16818', query_name: '0x1690e', close_name: '0x16a8c'},
        'observed_open_offsets': {'pDeviceName': 0, 'hAdapter': 4, 'AdapterLuid': 8},
        'observed_query': {'type': 15, 'name': 'KMTQAITYPE_ADAPTERTYPE', 'private_data_bytes': 4},
    }


def read_wim(*args):
    """Use a host wimlib-imagex when available, or the repository's retained copy."""
    tool = shutil.which('wimlib-imagex')
    if tool:
        return subprocess.run([tool, *args], check=True, capture_output=True).stdout
    return BASE['wim'](*args, capture_output=True).stdout


def run(wim=None):
    """Return evidence from a pinned WIM, streaming each index-1 member into memory."""
    image = BASE['WIM'] if wim is None else Path(wim)
    digest = BASE['sha'](image)
    need(digest == REF['WIM_SHA'], 'unexpected Enterprise WIM SHA-256')
    index = ElementTree.fromstring(read_wim('info', image, '--xml')).find("IMAGE[@INDEX='1']")
    need(index is not None, 'missing WIM index 1')
    edition, arch, build = (index.findtext('WINDOWS/' + field) for field in ('EDITIONID', 'ARCH', 'VERSION/BUILD'))
    need((edition, arch, build) == ('Enterprise', '5', '15035'), 'expected Enterprise ARM32 build 15035')
    modules, images = {}, {}
    with ExitStack() as stack:
        for name, pin in PINS.items():
            path = '/Windows/System32/' + name
            data = read_wim('extract', image, '1', path, '--no-globs', '--to-stdout')
            sha = hashlib.sha256(data).hexdigest()
            need(sha == pin, 'unexpected WIM member SHA-256: ' + path)
            pe = stack.enter_context(pefile.PE(data=data, fast_load=True))
            need((pe.FILE_HEADER.Machine, pe.OPTIONAL_HEADER.Magic) == (0x1c4, 0x10b), name + ' expected ARMNT PE32')
            pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_EXPORT'],
                                                 pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_IMPORT']])
            images[name] = ThumbImage(pe)
            modules[name] = {'path': path, 'bytes': len(data), 'sha256': sha, 'format': 'ARMNT PE32'}

        api = REF['API']
        hosts = BASE['schema_v6'](images['apisetschema.dll'].pe)[api.removesuffix('.dll')]
        host = hosts.get('gdi32.dll', hosts.get(''))
        need(host == 'gdi32full.dll', 'unexpected API-set host for gdi32.dll')
        exports = {}
        for public in EXPORTS:
            native = public.replace('D3DKMT', 'NtGdiDdDDI', 1)
            first = images['gdi32.dll'].thunk(public, api, native)
            second = images[host].thunk(native, 'win32u.dll', native)
            provider = images['win32u.dll']
            entry = provider.entry(native)
            ins = provider.decode(entry & ~1, 3)
            need([i.mnemonic for i in ins] == ['movw', 'svc', 'bx'] and ins[2].op_str == 'lr', native + ' service stub')
            exports[public] = {'gdi32.dll': first, host: second,
                               'win32u.dll': {'name': native, 'export_rva': hex(entry), 'thumb_service_stub': True}}
        usage = windows_usage(images['dxdiagn.dll'])
    return {
        'wim': {'index': 1, 'name': index.findtext('NAME'), 'edition': edition, 'architecture': 'ARM32',
                'arch_code': int(arch), 'build': int(build), 'sha256': digest},
        'modules': modules, 'api_set': {'contract': api, 'importer': 'gdi32.dll', 'host': host},
        'exports': exports, 'windows_usage': usage,
        'scope': 'Static ARM32 exports, import thunks, API-set mapping and one Windows caller.',
        'runtime': {'path_publication': 'unmeasured', 'adapter_open_query_close': 'unmeasured', 'rendering': 'unmeasured'},
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wim', type=Path, help='local copy of the same pinned install WIM')
    print(json.dumps(run(parser.parse_args().wim), indent=2, sort_keys=True))
