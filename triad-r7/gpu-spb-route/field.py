#!/usr/bin/python3
"""Check the frozen ARM WIM's SPB class provider. No PE loading or execution."""
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import struct
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
import pefile

TRI = Path(__file__).resolve().parent.parent
ROOT = TRI.parent
HELPERS = {
    'triad-r7/gpu-pmic-connection/target.py': 'c9d92cf7ab62e551a6a7419f514788c91a2a6fe7b500c18735aefae55ac0e181',
    'triad-r7/gpu-smps45-state/field.py': '852f437438128d23824190f8246d61180a9adb9d40d6ef1e7e3a469570a4856f',
}
for rel, digest in HELPERS.items():
    path = ROOT / rel
    if path.is_symlink() or not path.is_file() or sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError('changed extraction helper: ' + rel)
T = runpy.run_path(str(TRI / 'gpu-pmic-connection/target.py'))
F = T['FIELD']
need, sha = F['need'], F['sha']
PACKED_SHA = '1b96a9cab36fd7b91e8f6786f23130128690bdd1e3a69f4cf99865b1df402891'
MEDIA_SHA = 'ef30b9c824208b41121a5360088d66218ca0ba5e6d9bcc28bd3f612769f4d187'
DRIVER = 'Windows/System32/drivers/SpbCx.sys'
DRIVER_SHA = '00afa31292af4e12d2de7776e8d9c0aed86d2fb1c80d0af9c79a95f0494bece2'
COMPONENT = 'arm_microsoft-windows-spb-classextension_31bf3856ad364e35_10.0.15035.0_none_6f095c235eed4032'
MANIFEST_SHA = 'e42deaf947b7d13593319cc701c2b3c48ccdeb940d7cbb2762f86aa68985e4ca'
HEADERS = Path('.deps/wdk-rs5/Include/10.0.17763.0/km/spb/1.0')
HEADER_SHA = {'spbfuncenum.h': 'b18845b7bf423de012c5ff1246281879ec54ef00b926758d3096375a04e2e217',
              'spbcx.h': '21551b4d490c8bee31baef12a751d193cf010511fb89c4bb2c1cbe27fc560d72'}


def public_interface():
    """Identify the slot/return type from the public headers, NOT from a WIM export."""
    text = {name: F['pinned'](ROOT / HEADERS / name, digest).decode('ascii')
            for name, digest in HEADER_SHA.items()}
    entries = dict(re.findall(r'^\s*(\w+)\s*=\s*(\d+),\s*$', text['spbfuncenum.h'], re.MULTILINE))
    index = int(entries['SpbTargetGetFileObjectTableIndex'])
    count = int(entries['SpbFunctionTableNumEntries'])
    need((index, count) == (6, 13), 'unexpected public SPB function enum')
    decl = 'WDFFILEOBJECT FORCEINLINE SpbTargetGetFileObject( _In_ SPBTARGET Target )'
    call = ('return ((PFN_SPBTARGETGETFILEOBJECT) SpbFunctions[SpbTargetGetFileObjectTableIndex])'
            '(SpbDriverGlobals, Target);')
    need(f'{decl} {{ {call} }}' in ' '.join(text['spbcx.h'].split()), 'SPB file-object wrapper changed')
    return {'provenance': 'local WDK 10.0.17763.0 headers, not WIM members',
            'header_dir': HEADERS.as_posix(), 'headers_sha256': HEADER_SHA.copy(),
            'spb_version': [1, 0], 'api': 'SpbTargetGetFileObject', 'input': 'SPBTARGET',
            'return_type': 'WDFFILEOBJECT', 'table_index': index, 'number_of_entries': count}


def thumb_reference(sites, addr):
    """ARMNT function references are relocated VAs with bit zero set; RVAs here omit it."""
    need(addr in sites.highlow, f'no HIGHLOW relocation for dispatch pointer at {addr:#x}')
    ptr = sites.pe.get_dword_at_rva(addr)
    need(ptr is not None and ptr & 1 and ptr >= sites.base, f'not a Thumb VA at {addr:#x}')
    rva = (ptr & ~1) - sites.base
    sec = sites.pe.get_section_by_rva(rva)
    need(sec is not None and sec.Characteristics & 0x20000000 and
         rva + 2 <= sec.VirtualAddress + min(sec.SizeOfRawData, sec.Misc_VirtualSize),
         f'not a file-backed executable entry at {rva:#x}')
    return rva


def class_provider(pe, iat, interface):
    """Correlate the registered class record, bind callback and the 13-entry SPB table."""
    c = T['Sites'](pe)
    reg = c.literal(0x1c28, 'r0')
    c.seq(0x1c2a, 'ldr r1, [sp, #0x1c]; add r2, sp, #0x10; bl #0x7f88')
    api_va = iat[b'wdfldr.sys', b'WdfRegisterClassLibrary']
    c.seq(0x7f88, f'movw ip, #{api_va & 0xffff:#x}; movt ip, #{api_va >> 16}; ldr pc, [ip]')
    size, major, minor, _ = struct.unpack('<4I', pe.get_data(reg, 16))
    need(reg == 0xa070 and size == 32 and [major, minor] == interface['spb_version'], 'class record version')
    bind = thumb_reference(c, reg + 0x18)
    need(bind == 0x1db8, 'class bind callback changed')
    c.seq(bind + 0xa, 'mov r4, r0; ldr r3, [r4, #8]; cmp r3, #1; beq #0x1de0')
    c.seq(0x1de0, 'ldr r3, [r4, #0xc]; cbz r3, #0x1df4')
    c.seq(0x1df4, 'ldr r3, [r4, #0x18]; cmp r3, #0xd; beq #0x1e16')

    # On the 1/0/13 branch: caller's destination, source = header+8, byte count = 52.
    header = c.literal(0x1e16, 'r3')
    c.seq(0x1e18, 'ldr r0, [r4, #0x14]; movs r2, #0x34; add r1, r3, #8; bl #0x1160')
    length, count = struct.unpack('<II', pe.get_data(header, 8))
    need(count == interface['number_of_entries'] and length == 8 + count * 4 and count * 4 == 0x34,
         'class dispatch table extent')
    table = header + 8
    funcs = [thumb_reference(c, table + 4 * i) for i in range(count)]
    index = interface['table_index']
    return {'register_import': 'WDFLDR.SYS!WdfRegisterClassLibrary', 'class_record_rva': hex(reg),
            'registration_call_rva': '0x1c2e', 'bind_callback_rva': hex(bind), 'major_minor': [major, minor],
            'bind_expected_entry_count': count, 'bind_table_reference_rva': '0x1e16',
            'table_header_rva': hex(header), 'table_header_inclusive_bytes': length,
            'entries_rva': hex(table), 'relocated_thumb_entries': len(funcs),
            'slot_index': index, 'slot_rva': hex(table + 4 * index), 'slot_code_rva': hex(funcs[index]),
            'slot_name_basis': 'SPB 1.0 public header index, not a PE export or a runtime observation'}


def file_callbacks(pe, wdf_table):
    """Follow the 15035 provider's own WDF registration and target dispatch."""
    c = T['Sites'](pe)
    need(c.literal(0x29c6, 'r7') == wdf_table and c.literal(0x2a52, 'r3') == 0x303d and
         c.literal(0x2a5a, 'r3') == 0x3441 and c.literal(0x2a60, 'r3') == 0x3409,
         'unexpected WDF file callback registration')
    for at, instr in [(0x2a58, 'str r3, [sp, #0x14]'), (0x2a5e, 'str r3, [sp, #0x18]'),
                      (0x2a62, 'str r3, [sp, #0x1c]'), (0x2a80, 'ldr r4, [r7]'),
                      (0x2a8a, 'add r2, sp, #0x10')]:
        c.seq(at, instr)
    c.slot(0x2a86, 0x2a96, 'r4', 400)
    c.seq(0x2f1e, 'add r0, r5, #0x40; movs r2, #0x28; mov r1, r8; bl #0x1160')
    c.seq(0x32ae, 'ldr r1, [sl, #4]; ldr r0, [r6, #4]; ldr r3, [r6, #0x4c]; blx r3; mov r4, r0')
    c.seq(0x32e4, 'cmp r4, #0; bge #0x33ba')
    c.seq(0x33be, 'ldr r3, [sl]; ldr r1, [sp, #0x34]; ldr r0, [r8]')
    c.slot(0x33c8, 0x33ce, 'r3', 263)
    c.seq(0x33cc, 'mov r2, r4')
    c.seq(0x345c, 'mov r5, r0; ldrb r3, [r5, #8]; cmp r3, #1; bne #0x34ae; ldr r4, [r5, #0xc]; bl #0x5720')
    c.seq(0x583e, 'ldr r1, [r4, #4]; ldr r0, [r6, #4]; ldr r3, [r6, #0x50]; blx r3')
    c.seq(0x342a, 'ldr r3, [r2]; ldr r3, [r3, #4]; blx r3')
    need(c.literal(0x524e, 'r3') == 0x9010 and thumb_reference(c, 0x9014) == 0x569c,
         'unexpected target file-cleanup dispatch')
    c.seq(0x5250, 'str r8, [r0, #4]; movs r2, #0x20; str r3, [r5]')
    c.seq(0x5700, 'ldr r4, [r4, #0x294]; blx r4; add sp, #0x1c; pop {r4, fp, pc}')
    c.seq(0x52c0, 'ldrd r3, r2, [r5, #0x10]; movs r1, #0x22; mov r0, r6; str r2, [sp, #4]')
    T['utf16'](pe, c.literal(0x52ca, 'r2'), '%0*I64x')
    c.seq(0x52cc, 'str r3, [sp]; movs r3, #0x10; bl #0x1eb0')
    c.seq(0x52fc, 'str r6, [r5, #0x18]')
    c.seq(0x6160, 'ldr r3, [r0, #0x18]; str r3, [r4, #4]; ldr r3, [r0, #0x20]; str r3, [r4, #8]')
    c.seq(0x61e8, 'ldr r4, [r0, #4]; mov r0, r4')
    return {'wdf_file_config_call': '0x2a96', 'file_create': '0x303c', 'file_cleanup': '0x3408',
            'file_close': '0x3440', 'config_copy': '0x2f26', 'connect_inside_create': '0x32b6',
            'complete_create': '0x33ce', 'disconnect_from_close': ['0x3466', '0x5844'],
            'connection_tag': '16 hexadecimal digits, %0*I64x', 'format_call': '0x52d0',
            'tag_return': '0x6162', 'file_return': '0x61e8'}


def measure(work: Path) -> dict:
    """Read only packed field media. Only the private scratch WIM is materialized."""
    interface = public_interface()
    packed = F['module']('spb_route_packed', TRI / 'cpu-mp-field/replay.py', PACKED_SHA)
    media = F['module']('spb_route_media', ROOT / 'windows-desktop/touch-pe/media.py', MEDIA_SHA)
    image = ROOT / T['IMAGE']
    p = packed.Packed(image, image.with_name('firmware.nm'))
    need((p.digest, p.map_hash) == (T['IMAGE_SHA'], T['MAP_SHA']), 'wrong packed RAM image or map')
    store = f'Windows/WinSxS/{COMPONENT}/SpbCx.sys'
    manifest = f'Windows/WinSxS/Manifests/{COMPONENT}.manifest'
    with TemporaryDirectory(dir=work, prefix='spb-route-field-') as temp:
        wim = Path(temp) / 'boot.wim'
        media.copy_wim(media.fat_volume(image, p.disk_offset), wim)
        wim_sha = media.sha(wim)
        need(wim_sha == T['WIM_SHA'], 'wrong embedded WIM')
        ix = media.wim_index(wim)
        need((ix['index'], ix['architecture'], ix['build']) == (1, 'ARM', '15035'), 'wrong WIM boot index')
        raw = media.wim_file(wim, DRIVER)
        need(sha(raw) == DRIVER_SHA and raw == media.wim_file(wim, store), 'wrong driver/component-store copy')
        packed_manifest = media.wim_file(wim, manifest)
        need(sha(packed_manifest) == MANIFEST_SHA and packed_manifest.startswith(b'DCM\x01PA30'),
             'wrong component manifest')
    with pefile.PE(data=raw) as pe:
        driver, wdf_table, iat = T['pe_metadata'](pe, raw, 0xa000)
        strings, = (table.entries for group in pe.FileInfo for entry in group if entry.Key == b'StringFileInfo'
                    for table in entry.StringTable)
        need((strings[b'FileDescription'], strings[b'OriginalFilename']) == (b'SPB Class Extension', b'SPBCx.sys'),
             'wrong version resource')
        export = pe.OPTIONAL_HEADER.DATA_DIRECTORY[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_EXPORT']]
        need((export.VirtualAddress, export.Size) == (0, 0), 'unexpected PE export directory')
        driver.update(path=DRIVER, subsystem='NATIVE', file_description=strings[b'FileDescription'].decode('ascii'),
                      file_version_string=strings[b'FileVersion'].decode('ascii'), pe_export_directory_present=False)
        provider = class_provider(pe, iat, interface)
        provider['target_lifecycle'] = file_callbacks(pe, wdf_table)
    return {'image': T['IMAGE'].as_posix(), 'image_sha256': p.digest, 'map_sha256': p.map_hash,
            'gpt_offset': p.disk_offset, 'gpt_sha256': p.gpt_hash, 'wim_path': 'sources/boot.wim',
            'wim_sha256': wim_sha, 'index': ix, 'driver': driver,
            'component_store': {'path': store, 'equals_system32_member': True, 'manifest_path': manifest,
                                'manifest_sha256': sha(packed_manifest), 'manifest_decoded': False},
            'public_interface': interface, 'provider_table': provider,
            'scope': {'windows_started': False, 'driver_binding_observed': False, 'live_route_observed': False,
                      'identical_file_objects_established': False, 'signature_trust_verified': False,
                      'spb_transaction_issued': False, 'tablet_accessed': False, 'media_modified': False}}


if __name__ == '__main__':
    with TemporaryDirectory(prefix='mocha-spb-field-') as scratch:
        print(json.dumps(measure(Path(scratch)), indent=2, sort_keys=True))
