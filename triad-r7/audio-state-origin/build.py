#!/usr/bin/python3
"""Rebuild the ARM32 endpoint history reader using the photographed RAM release's System32."""
import argparse
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile

import pefile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
EXE = 'AUSTATE.EXE'
from events15035 import FIELD_SHA, field_input

media = runpy.run_path(str(TRIAD / 'media/build.py'))
eo = runpy.run_path(str(TRIAD / 'endpoint-owner/build.py'))
compute = media['compute']
sha, require = media['sha'], media['require']
allow = {dll: set(names) for dll, names in eo['ALLOW'].items()}
allow['wevtapi.dll'] = {'EvtClose', 'EvtCreateRenderContext', 'EvtNext', 'EvtQuery', 'EvtRender'}
allow['advapi32.dll'].add('RegQueryValueExW')
allow['kernel32.dll'].add('GetFileAttributesW')
SOURCES = [TRIAD/'endpoint-owner/owner.c', HERE/'reader.c', HERE/'history.c',
           TRIAD/'audio-presence/presence.c', eo['GUARD']/'board.c']
HEADERS = [HERE/'history.h', TRIAD/'endpoint-owner/owner.h', TRIAD/'endpoint-owner/win_reader.c',
           TRIAD/'audio-presence/presence.h', eo['GUARD']/'spk.h', eo['GUARD']/'gate.h']


def compile_program(folder, libs, include):
    folder.mkdir()
    objects = []
    for src in SOURCES:
        obj = folder / (src.stem + '.obj')
        subprocess.run([compute.CLANG, *compute.FLAGS, '-mno-stack-arg-probe', '-isystem', include,
                        '-c', src, '-o', obj], check=True)
        objects.append(obj)
    exe = folder / EXE
    subprocess.run([compute.LINK, *compute.LINKFLAGS, '/opt:icf', '/stack:1048576,65536',
                    '/map:link.map', '/out:'+EXE, *objects, *libs], check=True, cwd=folder)
    return exe


def linked_symbols(image):
    mapping = image.with_name('link.map').read_text()
    with pefile.PE(str(image), fast_load=True) as pe:
        h, o = pe.FILE_HEADER, pe.OPTIONAL_HEADER
        require((h.TimeDateStamp, o.Subsystem, o.MajorSubsystemVersion, o.MinorSubsystemVersion,
                 o.DllCharacteristics & 0x140) == (0, 3, 6, 2, 0x140), 'Unexpected Windows image flags')
        require(all(not o.DATA_DIRECTORY[i].Size and not o.DATA_DIRECTORY[i].VirtualAddress for i in (0, 4, 9, 13)),
                'Unexpected exports, certificate, TLS or delayed imports')
        require(all(s.Characteristics & 0xa0000000 != 0xa0000000 for s in pe.sections), 'Writable code')
        result = {}
        for name, obj in [('ae_history','history'), ('mainCRTStartup','reader'), ('note','reader'),
                          ('collect_history','reader'), ('snapshot','reader'), ('eo_scan','owner'), ('board_id','board')]:
            pat = rf'^\s*[0-9a-f]+:[0-9a-f]+\s+{name}\s+([0-9a-f]+)\s+{obj}\.obj\s*$'
            hits = re.findall(pat, mapping, re.IGNORECASE | re.MULTILINE)
            require(len(hits) == 1, 'Expected one linked symbol '+name)
            rva = (int(hits[0], 16) & ~1) - o.ImageBase
            sec = pe.get_section_by_rva(rva)
            require(sec and sec.Characteristics & 0x20000000 and rva - sec.VirtualAddress < sec.SizeOfRawData,
                    'Expected backed code for '+name)
            result[name] = hex(rva)
        require(int(result['mainCRTStartup'], 0) == o.AddressOfEntryPoint & ~1, 'Wrong process entry')
        return result


def build(work):
    wim = work / 'field.wim'
    with field_input(None) as src, wim.open('xb') as out:
        shutil.copyfileobj(src, out)
    require(sha(wim) == FIELD_SHA, 'Unexpected field WIM')
    index = media['wim_index'](wim)
    require((index['index'], index['architecture'], index['build']) == (1, 'ARM', '15035'), 'Wrong target')
    providers = media['WinREProviders'](work/'providers', wim, media['ref'].names(wim))
    libs = []
    for dll, names in allow.items():
        defined = names & providers.exports(dll).keys()
        df, lib = work / (dll+'.def'), work / (dll+'.lib')
        df.write_text('LIBRARY '+dll+'\nEXPORTS\n'+'\n'.join(sorted(defined))+'\n', encoding='ascii')
        subprocess.run([compute.LINK, '/lib', '/machine:arm', '/def:'+str(df), '/out:'+str(lib)],
                       check=True, stdout=subprocess.DEVNULL)
        libs.append(lib)
    require(sha(compute.SDK) == compute.SDK_SHA, 'Unexpected SDK archive')
    include = compute.verified_sdk(compute.SDK)
    image = compile_program(work / 'first', libs, include)
    repeat = compile_program(work / 'second', libs, include)
    require(image.read_bytes() == repeat.read_bytes(), 'Independent builds differ')
    info = media['audit_app'](image, providers)
    imports = info['imports']
    require(set(imports) == set(allow) and all(set(v) <= allow[k] for k, v in imports.items()),
            'Unexpected named import')
    require(set(imports['wevtapi.dll']) == allow['wevtapi.dll'], 'Wrong event-query imports')
    info.update(image=EXE, symbols_rva=linked_symbols(image), wim_sha256=FIELD_SHA, wim_index=index,
                provider_sha256={n:sha(p) for n,p in sorted(providers.files.items())},
                reproducible_build_sha256=[sha(image),sha(repeat)], sdk_sha256=compute.SDK_SHA,
                sources={str(p.relative_to(ROOT)):sha(p) for p in [*SOURCES, *HEADERS, HERE/'build.py']},
                signed=False, device_run=False, playback=False)
    return image, info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--record-new', action='store_true', help='Create the first build and receipt together')
    args = parser.parse_args()
    exe, receipt = HERE/EXE, HERE/'build.json'
    with tempfile.TemporaryDirectory(prefix='mocha-event-build-') as tmp:
        image, info = build(Path(tmp))
        raw = (json.dumps(info, indent=2, sort_keys=True)+'\n').encode()
        if args.record_new:
            require(not exe.exists() and not receipt.exists(), 'Build already recorded')
            with exe.open('xb') as out:
                out.write(image.read_bytes())
            with receipt.open('xb') as out:
                out.write(raw)
        else:
            require(exe.read_bytes() == image.read_bytes() and receipt.read_bytes() == raw, 'Recorded build differs')
        print(f'{EXE} {info["bytes"]} bytes, SHA-256 {info["sha256"]}, {sum(map(len, info["imports"].values()))} resolved imports')


if __name__ == '__main__':
    main()
