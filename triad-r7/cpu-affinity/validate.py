"""Scratch-only ARM target build and bounded API-fixture replay; no deployment."""
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'cpu-gpu-check'))
sys.path.insert(0, str(HERE.parent / 'cpu-evidence'))
sys.path.insert(0, str(HERE.parent / 'cpu-hal-enumeration'))
import build as field
import pefile
import test_arm as arm
import parse_cores
from fixtures import exercise
from tables import load_cases

# Narrow link allowlist: no file, driver, device-control, dynamic load or privilege APIs.
API = {'bcrypt.dll': ('BCryptGenRandom',),
       'kernel32.dll': ('ExitProcess', 'GetActiveProcessorCount', 'GetActiveProcessorGroupCount',
                       'GetCurrentProcess', 'GetCurrentProcessorNumberEx', 'GetCurrentThread',
                       'GetLastError', 'GetLogicalProcessorInformationEx', 'GetNativeSystemInfo',
                       'GetProcessAffinityMask', 'GetStdHandle', 'GetSystemFirmwareTable',
                       'SetThreadAffinityMask', 'WriteFile'),
       'msvcrt.dll': ('_vsnprintf', 'memset'), 'ntdll.dll': ('RtlGetVersion',)}
FROZEN = 'ac779bf1893ae88cd05f648a7386c276ce006e12220e94fb38a4c89e33f46687'


class CpuProviders(field.Providers):
    """Use the existing export/API-set resolver on just the named system DLLs in one WIM."""

    def __init__(self, directory, wim):
        self.tmp = directory
        self.wim = wim
        self.files, self.tables = {}, {}
        self.extract(['apisetschema.dll'])
        with pefile.PE(str(self.files['apisetschema.dll']), fast_load=True) as pe:
            self.apisets = field.schema_v6(pe)

    def extract(self, names):
        for name in names:
            field.need(re.fullmatch(r'[\w-]+\.dll', name), 'Invalid system provider: ' + name)
            result = field.wim('extract', self.wim, '1', '/Windows/System32/' + name,
                               '--to-stdout', stdout=subprocess.PIPE)
            dest = self.tmp / name
            dest.write_bytes(result.stdout)
            self.files[name] = dest


def compile_one(folder, include):
    folder.mkdir()
    libs = []
    for dll, symbols in API.items():
        stem = dll[:-4]
        (folder / (stem + '.def')).write_text('LIBRARY ' + dll + '\nEXPORTS\n' + '\n'.join(symbols) + '\n', 'ascii')
        lib = stem + '.lib'
        field.run([field.LINK, '/lib', '/machine:arm', '/def:' + stem + '.def', '/out:' + lib], cwd=folder)
        libs.append(lib)
    field.run([field.CLANG, *field.FLAGS, '-isystem', include, '-c', HERE / 'candidate.c', '-o', 'candidate.obj'], cwd=folder)
    field.run([field.LINK, *field.LINKFLAGS, '/map:link.map', '/out:candidate.exe', 'candidate.obj', *libs], cwd=folder)
    return folder / 'candidate.exe'


def audit(path, providers, digests):
    with pefile.PE(str(path)) as pe:
        imports = {d.dll.decode().lower(): sorted(s.name.decode() for s in d.imports) for d in pe.DIRECTORY_ENTRY_IMPORT}
        field.need(len(pe.DIRECTORY_ENTRY_IMPORT) == len(API) and imports == {dll: sorted(names) for dll, names in API.items()},
                   'Candidate imports differ from the CPU allowlist')
        for dll, names in imports.items():
            for name in names:
                providers.resolve(dll, name)  # Through real 15035 API-set/forwarder chains to ARM Thumb code.
        h, o = pe.FILE_HEADER, pe.OPTIONAL_HEADER
        field.need(h.TimeDateStamp == 0 and not h.Characteristics & 0x2000 and o.DllCharacteristics & 0x140 == 0x140
                   and not any(o.DATA_DIRECTORY[i].Size or o.DATA_DIRECTORY[i].VirtualAddress for i in (0, 4, 9, 13)) and
                   not any(s.Characteristics & 0xa0000000 == 0xa0000000 for s in pe.sections), 'Unexpected PE type/permissions')
        link_map = path.with_name('link.map').read_text()
        def symbol(name):
            match, = re.findall(r'^\s*\w+:\w+\s+' + name + r'\s+([0-9a-fA-F]+)\s+candidate.obj\s*$', link_map, re.M)
            return (int(match, 16) & ~1) - o.ImageBase
        field.need(symbol('mainCRTStartup') == (o.AddressOfEntryPoint & ~1), 'Wrong entry')
        return (arm.Binary(path.read_bytes(), {'sha256': digests[0], 'bytes': path.stat().st_size,
                           'reproducible_build_sha256': digests,
                           'symbols_rva': {name: hex(symbol(name)) for name in ('mainCRTStartup', 'inspect_candidate')}}),
                imports)


def packed_reader(work, imports):
    # Resolve the same audited import list in each actual RAM WIM and execute the packed reader.
    media = runpy.run_path(str(ROOT / 'windows-desktop/touch-pe/media.py'))
    base = ROOT / 'build/windows-triad-r7'
    meta = json.loads((base / 'ram-passive-cpu-identity-console-1/verification.json').read_bytes())['reader_build']
    field.need(meta['sha256'] == '39af2b1162b5c6f3e272338210de8d7ec304b55402118152b9f29d5b9b057a4d',
               'Unexpected RAM reader link map')
    pins = {'audio-live-1': '95a10beb0191a88a612728b3847c22c90784f9a116efc8ad4de3fa10cf305d89',
            'audio-endpoint-1': '6a9ef23c147509c7d5db39394645b985d225e62320af9dff40efb1192e0ab00a'}
    reports = {}
    for label, pin in pins.items():
        folder = base / ('ram-passive-' + label)
        receipt = json.loads((folder / 'verification.json').read_bytes())
        image = folder / ('mocha-triad-passive-' + label + '.img')
        field.need(field.sha(image) == receipt['sha256'] == pin, 'Wrong field image: ' + label)
        wim = work / (label + '.wim')
        media['copy_wim'](media['fat_volume'](image, receipt['layout']['disk_offset']), wim)
        index = media['wim_index'](wim)
        field.need(field.sha(wim) == receipt['wim_sha256'] and index == receipt['wim_index'], 'Wrong field WIM')
        raw = media['wim_file'](wim, 'MochaTriad/MochaCompute.exe')
        binary = arm.Binary(raw, meta)
        with pefile.PE(data=raw) as pe:
            field.need(pe.OPTIONAL_HEADER.ImageBase + pe.OPTIONAL_HEADER.AddressOfEntryPoint ==
                       (binary.symbols['mainCRTStartup'] | 1), 'RAM reader entry mismatch')
        directory = work / (label + '-providers')
        directory.mkdir()
        providers = CpuProviders(directory, wim)
        exports = {dll + '!' + name: providers.resolve(dll, name) for dll, names in imports.items() for name in names}
        reports[label] = dict(image_sha256=pin, wim_sha256=receipt['wim_sha256'], index=index,
                              normal_imports=len(exports), delay_imports=0, arm_thumb_exports=exports)
    return binary, reports


def run():
    identity = field.identity()  # Immutable original Enterprise ARM32 15035, index 1.
    field.need(field.sha(field.SDK) == field.SDK_SHA, 'Wrong SDK archive')
    include = field.verified_sdk(field.SDK)
    production = field.OUT / field.EXE
    field.need(field.sha(production) == FROZEN, 'Wrong field executable')
    old = arm.Binary(production.read_bytes(), json.loads(production.with_name('build.json').read_bytes()))
    with tempfile.TemporaryDirectory(prefix='mocha-cpu-affinity-') as scratch:
        work = Path(scratch)
        provider_dir = work / 'providers'; provider_dir.mkdir()
        providers = CpuProviders(provider_dir, field.WIM)
        a, b = (compile_one(work / name, include) for name in ('a', 'b'))
        digests = [field.sha(a), field.sha(b)]
        field.need(digests[0] == digests[1], 'Clean builds differ')
        candidate, imports = audit(a, providers, digests)
        board = load_cases()['candidate_four']
        packed, ram_exports = packed_reader(work, imports)
        results = exercise(old, packed, candidate, arm, parse_cores, board.data, work)
        print(json.dumps(dict(sha256=digests[0], bytes=a.stat().st_size, clean_builds=2, target=identity['metadata'],
                              board_madt_sha256=board.sha256, machine='ARMNT Thumb PE32/CUI', resolved_imports=sum(map(len, imports.values())), old_sha256=old.sha,
                              packed_reader_sha256=packed.sha, ram_images=ram_exports, **results), sort_keys=True))


if __name__ == '__main__':
    run()
