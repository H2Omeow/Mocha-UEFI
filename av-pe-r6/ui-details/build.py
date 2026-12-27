#!/usr/bin/env python3
"""Build only the alternative, read-only-Details ARMNT dashboard."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
TC = runpy.run_path(str(PROJECT / 'touch/check/build.py'))
LLVM, WIMTOOLS, PE = (TC[k] for k in ('LLVM', 'WIMTOOLS', 'PE'))
RUN = subprocess.run

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--wim', type=Path, default=PROJECT / '.deps/windows-media/15035-arm32/recovery/winre.wim')
    ap.add_argument('--index', default='1')
    ap.add_argument('--output', type=Path, default=HERE)
    args = ap.parse_args()
    args.output = args.output.resolve()
    if args.output != HERE and HERE not in args.output.parents:
        ap.error('--output must stay within ui-details')
    args.output.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, LD_LIBRARY_PATH=str(WIMTOOLS / 'lib/x86_64-linux-gnu'))
    linker = LLVM / 'lib/llvm-18/bin/lld-link'
    with tempfile.TemporaryDirectory(prefix='.work-', dir=HERE) as tmp:
        work = Path(tmp)
        libraries, exports, refs, objects = [], {}, {}, []
        for name in ('kernel32', 'user32', 'gdi32', 'advapi32'):
            dll = name + '.dll'
            ref = work / dll
            with ref.open('wb') as f:
                RUN([WIMTOOLS / 'bin/wimlib-imagex', 'extract', args.wim, args.index,
                     '/Windows/System32/' + dll, '--to-stdout'], stdout=f, env=env, check=True)
            source = PE(ref)
            assert source.machine == 0x1c4, dll
            exports[dll], refs[dll] = source.exports(), digest(ref)
            deffile, lib = work / (name+'.def'), work / (name+'.lib')
            deffile.write_text('LIBRARY '+dll+'\nEXPORTS\n'+'\n'.join(sorted(exports[dll]))+'\n')
            RUN([linker, '/lib', '/machine:arm', f'/def:{deffile}', f'/out:{lib}'], check=True)
            libraries.append(lib)
        for src in (HERE/'avcheck.c', HERE/'details.c', PROJECT/'desktop/common.c'):
            obj = work/(src.stem+'.obj')
            RUN([LLVM/'bin/clang-18', '--target=armv7-pc-windows-msvc', '-mcpu=cortex-a15', '-mthumb',
                 '-Os','-std=c11','-ffreestanding','-fno-builtin','-fno-stack-protector','-mno-stack-arg-probe',
                 '-Wall','-Wextra','-Werror','-c',src,'-o',obj],check=True)
            objects.append(obj)
        image = work/'AVCHECK.EXE'
        RUN([linker,'/machine:arm','/nodefaultlib','/entry:mainCRTStartup','/subsystem:windows,6.02',
             '/timestamp:0','/dynamicbase','/nxcompat','/opt:ref',f'/out:{image}',*objects,*libraries],check=True)
        out = PE(image)
        assert out.machine == 0x1c4 and out.magic == 0x10b and out.entry & 1 and out.subsystem == 2
        imports = out.imports()
        for dll, names in imports.items():
            assert dll in exports and set(names) <= exports[dll], dll
        shutil.copyfile(image, args.output/image.name)
        info = dict(bytes=image.stat().st_size, sha256=digest(image), target=args.wim.name,
                    index=args.index, machine=hex(out.machine), pe=hex(out.magic), thumb=bool(out.entry & 1),
                    subsystem=out.subsystem, dll_sha256=refs, imports=imports,
                    sources={p.name:digest(p) for p in (HERE/'avcheck.c', HERE/'verdict.h', HERE/'details.h', HERE/'details.c', HERE/'wifi_reasons.inc', HERE/'build.py', PROJECT/'desktop/common.c', PROJECT/'desktop/win32.h')})
        (args.output/'build.json').write_text(json.dumps(info,indent=2)+'\n')
        print(info['sha256'],image.name, info['bytes'])

if __name__=='__main__':
    main()
