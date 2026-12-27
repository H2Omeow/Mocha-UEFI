#!/usr/bin/python3 -B
"""Audit the two desktop ARM32 draw providers against the 5 December field WIM."""
import argparse
from collections import Counter
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import pefile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.dont_write_bytecode = True
sys.path[:0] = [str(HERE.parent / 'gpu-inbox-scope'), str(ROOT / 'cpu-gpu-check')]
import field_compare as field
import build

DRAW_DLLS = ('dxgi.dll', 'd3d11.dll')
TABLES = {'ordinary': 'DIRECTORY_ENTRY_IMPORT', 'delay': 'DIRECTORY_ENTRY_DELAY_IMPORT'}
need = build.need


class MissingFieldProvider(FileNotFoundError):
    """The audited field namespace and desktop pair contain no such provider."""


class MemoryProviders(build.Providers):
    """Use the frozen ordinal/forwarder resolver with in-memory PE files."""

    def __init__(self, stack, wim, index, desktop):
        self.stack, self.wim, self.index, self.desktop = stack, wim, index, desktop
        self.tables, self.files, self.hashes = {}, {}, {}
        self.extract(['apisetschema.dll'])
        with pefile.PE(self.files['apisetschema.dll'], fast_load=True) as pe:
            self.apisets = build.schema_v6(pe)

    def extract(self, names):
        for dll in names:
            if dll in self.desktop:
                raw = self.desktop[dll]
            else:
                path = self.index.get('/windows/system32/' + dll)
                if path is None:
                    raise MissingFieldProvider(f'{dll} absent from field System32 and the two in-memory additions')
                raw = field.media['wim_file'](self.wim, path)
            # Providers.exports opens a file by name. memfd avoids writing DLLs to disk.
            stream = self.stack.enter_context(os.fdopen(os.memfd_create(dll), 'w+b'))
            stream.write(raw)
            stream.flush()
            self.files[dll] = f'/proc/self/fd/{stream.fileno()}'
            self.hashes[dll] = field.sha(raw)

    def slot(self, importer, dll, symbol):
        row = dict(dll=dll, symbol=symbol)
        host = dll
        if dll.startswith(('api-', 'ext-')):
            key = dll.removesuffix('.dll')
            if key not in self.apisets:
                key = key.rsplit('-', 1)[0]
            hosts = self.apisets.get(key, {})
            alias = importer if importer in hosts else ''
            host = hosts.get(alias)
            row.update(schema_key=key if key in self.apisets else None, schema_alias=alias, host=host)
            if not host:
                return dict(row, status='no API-set host', reason=f'{dll} has no mapping for {importer} or default')
        try:
            resolution = self.resolve(host, symbol)
        except MissingFieldProvider as error:
            return dict(row, status='provider absent', reason=str(error))
        except ValueError as error:
            reason = str(error)
            if reason.startswith('Not a Thumb code export: '):
                # The code-only resolver also encounters imported data. Keep its exact
                # refusal and inspect the export address and section independently.
                chain = reason.removeprefix('Not a Thumb code export: ').split(' -> ')
                module, entry = chain[-1].split('!')
                _, rva, _ = self.exports(module)[entry]
                with pefile.PE(self.files[module], fast_load=True) as pe:
                    section = pe.get_section_by_rva(rva)
                return dict(row, status='resolver rejects existing export', reason=reason, path=chain,
                            export_rva=hex(rva), section=section.Name.rstrip(b'\0').decode() if section else None,
                            section_flags=hex(section.Characteristics) if section else None)
            status = 'missing export' if reason.startswith('Missing 15035 export: ') else 'resolver error'
            return dict(row, status=status, reason=reason)
        return dict(row, status='Thumb export', **resolution)


def import_slots(pe, descriptor, delayed):
    """Check each decoded slot against its 32-bit lookup thunk, including the terminator."""
    info = descriptor.struct
    if delayed:
        need(info.grAttrs == 1, 'Unsupported delay-import address format')
        lookup, iat = info.pINT or info.pIAT, info.pIAT
    else:
        lookup, iat = info.OriginalFirstThunk or info.FirstThunk, info.FirstThunk
    for index, item in enumerate(descriptor.imports):
        raw = pe.get_dword_at_rva(lookup + 4 * index)
        need(raw and bool(raw & 0x80000000) == bool(item.import_by_ordinal), 'Invalid import thunk')
        if item.import_by_ordinal:
            need(raw & 0x7fffffff == item.ordinal, 'Import ordinal mismatch')
            symbol = '#' + str(item.ordinal)
        else:
            need(pe.get_string_at_rva(raw + 2) == item.name, 'Import name mismatch')
            symbol = item.name.decode('ascii')
        yield iat + 4 * index, symbol
    need(pe.get_dword_at_rva(lookup + 4 * len(descriptor.imports)) == 0, 'Incomplete import table')


def version(ms, ls):
    return '.'.join(map(str, (ms >> 16, ms & 65535, ls >> 16, ls & 65535)))


def inspect_dll(name, raw, providers):
    with pefile.PE(data=raw, fast_load=True) as pe:
        need((pe.FILE_HEADER.Machine, pe.OPTIONAL_HEADER.Magic) == (0x1c4, 0x10b), f'{name}: expected ARMNT PE32')
        pe.parse_data_directories(directories=[1, 2, 13])
        vi, = pe.VS_FIXEDFILEINFO
        entry = dict(bytes=len(raw), sha256=field.sha(raw), file_version=version(vi.FileVersionMS, vi.FileVersionLS),
                     product_version=version(vi.ProductVersionMS, vi.ProductVersionLS))
        for kind, attribute in TABLES.items():
            descriptors = getattr(pe, attribute, ())
            slots = []
            for descriptor in descriptors:
                dll = descriptor.dll.decode('ascii').lower()
                for rva, symbol in import_slots(pe, descriptor, kind == 'delay'):
                    slots.append(dict(iat_rva=hex(rva), **providers.slot(name, dll, symbol)))
            need(len({s['iat_rva'] for s in slots}) == len(slots), f'{name}: duplicate {kind} IAT slot')
            entry[kind] = dict(descriptors=len(descriptors), counts=dict(Counter(s['status'] for s in slots)),
                               ordinal=sum(s['symbol'].startswith('#') for s in slots),
                               api_set=sum('host' in s for s in slots), importer_alias=sum(bool(s.get('schema_alias')) for s in slots),
                               forwarded=sum(len(s.get('path', ())) > 1 for s in slots), slots=slots)
    return entry


def measure():
    boot = field.pinned_json(field.TRIAD / field.BOOT, field.BOOT_SHA)['host_image']
    proof = field.pinned_json(field.TRIAD / boot['media_audit'], field.MEDIA_SHA)
    image = field.TRIAD / boot['path']
    need(build.sha(image) == field.IMAGE_SHA and build.sha(build.WIM) == build.WIM_SHA, 'Unexpected field image or desktop WIM')
    desktop = {dll: field.media['wim_file'](build.WIM, '/Windows/System32/' + dll) for dll in DRAW_DLLS}
    for dll, raw in desktop.items():
        need(field.sha(raw) == field.DLLS[dll][1], 'Unexpected desktop provider: ' + dll)

    with ExitStack() as stack:
        # wimlib needs a named input. Read the archived field image into a temporary RAM file.
        work = Path(stack.enter_context(TemporaryDirectory(dir='/dev/shm', prefix='mocha-draw-imports-')))
        wim = work / 'field.wim'
        field.media['copy_wim'](field.media['fat_volume'](image, proof['layout']['disk_offset']), wim)
        need(build.sha(wim) == field.WIM_SHA, 'Unexpected field WIM')
        index = field.paths(wim)
        for dll in DRAW_DLLS:
            need(not field.named(index, dll), 'Unexpected field copy of ' + dll)
        providers = MemoryProviders(stack, wim, index, desktop)
        modules = {name: inspect_dll(name, raw, providers) for name, raw in desktop.items()}
        return dict(field_wim=field.WIM_SHA, desktop_wim=build.WIM_SHA, field_image=field.IMAGE_SHA, index=1,
                    pefile=pefile.__version__, resolver_sha256=build.sha(Path(build.__file__)),
                    modules=modules, provider_sha256=providers.hashes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--slots', action='store_true', help='write the complete canonical slot report to stdout')
    args = parser.parse_args()
    report = measure()
    raw = (json.dumps(report, sort_keys=True, separators=(',', ':')) + '\n').encode('ascii')
    if args.slots:
        sys.stdout.buffer.write(raw)
        return
    for name, entry in report['modules'].items():
        print(name, entry['file_version'], entry['sha256'])
        for kind in TABLES:
            table = entry[kind]
            counts = ', '.join(f'{count} {status}' for status, count in table['counts'].items())
            print(f"  {kind}: {len(table['slots'])} slots, {counts}")
            for slot in table['slots']:
                if slot['status'] == 'resolver rejects existing export':
                    print(f"    {slot['reason']} (RVA {slot['export_rva']}, {slot['section']}, flags {slot['section_flags']})")
    print('slot report SHA-256', hashlib.sha256(raw).hexdigest())


if __name__ == '__main__':
    main()
