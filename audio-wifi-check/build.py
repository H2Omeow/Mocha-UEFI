#!/usr/bin/env python3
"""Build and audit the Thumb/ARMNT console probe against Enterprise 15035 index 1."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = ROOT/'build/windows-avwifi-15035/check'
LLVM = ROOT/'desktop/.build/tools/usr'
WIMTOOLS = ROOT/'.deps/windows-tools/wimlib-noble-1.14.4/sysroot/usr'
WIM = ROOT/'.deps/windows-media/15035-arm32/sources/install.wim'
PE = runpy.run_path(str(ROOT/'desktop/build.py'))['PE']
HEADER_DEB = 'mingw-w64-common_11.0.1-3build1_all.deb'
HEADER_SHA = '4a42fd30fbc3838c58c929d8a4882682fc12408bb7a0e6cafa913c0f0a57c187'


def sha(path):
    with path.open('rb') as src:
        return hashlib.file_digest(src,'sha256').hexdigest()


def run(args, **kw):
    return subprocess.run(args, check=True, **kw)


def headers(cache):
    include = cache/'usr/share/mingw-w64/include'
    cache.mkdir(parents=True,exist_ok=True)
    deb=cache/HEADER_DEB
    if not deb.exists():
        run(['apt-get','download','mingw-w64-common=11.0.1-3build1'],cwd=cache)
    if sha(deb)!=HEADER_SHA:
        raise RuntimeError('Unexpected SDK archive hash')
    if not (include/'wlanapi.h').is_file():
        run(['dpkg-deb','-x',deb,cache])
    return include


def build(out, include):
    clang=LLVM/'bin/clang-18'; link=LLVM/'lib/llvm-18/bin/lld-link'
    modules=('kernel32','ole32','shell32','msvcrt','ntdll','wlanapi')
    env=dict(os.environ,LD_LIBRARY_PATH=str(WIMTOOLS/'lib/x86_64-linux-gnu'))
    out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='objects-',dir=out) as name:
        tmp=Path(name)
        flags=['--target=armv7-w64-windows-gnu','-mthumb','-mcpu=cortex-a15','-std=gnu11','-Os',
               '-fms-extensions','-ffreestanding','-fno-builtin','-fno-stack-protector','-mno-stack-arg-probe',
               '-ffunction-sections','-fdata-sections','-Wall','-Wextra','-Werror','-isystem',str(include)]
        objects=[]
        for file in ('main.c','audio.c','wlan.c'):
            obj=tmp/(file+'.obj')
            run([clang,*flags,'-c',HERE/file,'-o',obj]); objects.append(obj)
        files=['/Windows/System32/'+m+'.dll' for m in modules]
        run([WIMTOOLS/'bin/wimlib-imagex','extract',WIM,'1',*files,'--dest-dir='+name],env=env,stdout=subprocess.DEVNULL)
        libraries=[]; exports={}; witnesses={}
        for m in modules:
            dll=m+'.dll'; provider=next(p for p in tmp.iterdir() if p.name.lower()==dll)
            pe=PE(provider)
            if pe.machine!=0x1c4: raise ValueError('Non-ARMNT target provider '+dll)
            exports[dll]=pe.exports(); witnesses[dll]=sha(provider)
            if m=='wlanapi': continue  # Runtime loading keeps its absence reportable.
            definition=tmp/(m+'.def'); lib=tmp/(m+'.lib')
            definition.write_text('LIBRARY '+dll+'\nEXPORTS\n'+'\n'.join(sorted(exports[dll]))+'\n')
            run([link,'/lib','/machine:arm','/def:'+str(definition),'/out:'+str(lib)]); libraries.append(lib)
        image=tmp/'AvCheck.exe'; link_map=tmp/'AvCheck.map'
        run([link,'/machine:arm','/subsystem:console,6.02','/entry:mainCRTStartup','/nodefaultlib','/timestamp:0',
             '/dynamicbase','/nxcompat','/opt:ref','/map:'+str(link_map),'/out:'+str(image),*objects,*libraries])
        target=PE(image); imports=target.imports()
        # Keep the linked RVA in the hash-bound receipt, not an exported test entry in the PE.
        matches=re.findall(r'^\s*[0-9a-f]+:[0-9a-f]+\s+check_tone\s+([0-9a-f]+)\s+audio\.c\.obj\s*$',
                           link_map.read_text(),flags=re.M|re.I)
        if len(matches)!=1:
            lines=[line.strip() for line in link_map.read_text().splitlines() if 'check_tone' in line]
            raise ValueError('Expected exactly one linked check_tone in audio.c.obj; got '+repr(lines))
        tone_rva=(int(matches[0],16)&~1)-target.u32(target.optional+28)
        target.offset(tone_rva)
        if (target.machine,target.magic,target.entry&1,target.subsystem)!=(0x1c4,0x10b,1,3): raise ValueError('Unexpected ARMNT PE header')
        for dll, names in imports.items():
            if set(names)-exports[dll]: raise ValueError('Unresolved 15035 imports in '+dll)
        dynamic=sorted(set(re.findall(r'X\((Wlan\w+)\)',(HERE/'wlan.c').read_text())))
        if not dynamic or set(dynamic)-exports['wlanapi.dll']: raise ValueError('Missing 15035 Native Wi-Fi export')
        receipt=dict(executable=image.name,bytes=image.stat().st_size,sha256=sha(image),machine='0x01c4',
                     magic='PE32',thumb_entry=hex(target.entry),subsystem='Windows CUI',wim=str(WIM),index=1,
                     symbols_rva={'check_tone':hex(tone_rva)},
                     provider_sha256=witnesses,imports=imports,wlan_dynamic=dynamic,
                     sources={p.name:sha(p) for p in (HERE/f for f in ('check.h','audio.c','main.c','wlan.c','build.py'))})
        report=tmp/'build.json'; report.write_text(json.dumps(receipt,indent=2)+'\n')
        os.replace(report,out/report.name); os.replace(image,out/image.name)
        print(image.name,receipt['bytes'],receipt['sha256'],flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--include',type=Path,help='existing mingw-w64 11 user-mode header directory')
    p.add_argument('--out',type=Path,default=OUT)
    args=p.parse_args()
    build(args.out.resolve(),args.include or headers(OUT/'sdk'))
