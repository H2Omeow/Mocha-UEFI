#!/usr/bin/env python3
"""Build a console ARMNT PE with original 17763 CCD declarations. No SDK binaries are redistributed."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.request import Request, urlopen

import pefile
from verify_exports import REQUIRED

HERE = Path(__file__).resolve().parent
LLVM = HERE.parents[1]/'desktop/.build/tools/usr'
URL = ('https://download.microsoft.com/download/9/F/9/9F9F709B-C0E6-4B89-90C2-CDE3059C61CF/'
       'EWDK_rs5_release_svc_prod2_17763_190129-1747.iso')
TOTAL = 13675290624
# Original UDF file extents (byte offsets), obtained by directory traversal of the Microsoft EWDK.
HEADER = {
    'wingdi.h': (748214272, 239555, '5eaa5d120166c3e46ca40e66cb4a509ae81bc22a826ec886deb91563dfadabb1'),
    'winuser.h': (689416192, 397710, '11287874ade783db35a0a4e08e0aa92151762e2c85253e536d6d1d0789e461bc'),
}


def need(ok, why):
    if not ok:
        raise ValueError(why)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def subset_headers(sdk, work, fetch):
    data = {}
    for name, (start, size, digest) in HEADER.items():
        path = sdk/name
        if path.is_file():
            raw = path.read_bytes()
        elif fetch:
            end = start+size-1
            req = Request(URL, headers={'Range': f'bytes={start}-{end}', 'Accept-Encoding': 'identity'})
            with urlopen(req, timeout=45) as response:
                need(response.status == 206 and response.headers.get('Content-Range') == f'bytes {start}-{end}/{TOTAL}', 'wrong SDK ISO range')
                raw = response.read(size+1)
        else:
            raise FileNotFoundError(f'{path}: supply the original 17763 SDK um directory or use --fetch-sdk')
        need(len(raw) == size and sha(raw) == digest, 'unexpected 17763 header: '+name)
        data[name] = raw.splitlines(keepends=True)
    def lines(name, first, last):
        return b''.join(data[name][first-1:last])
    # Keep the original declaration lines, including union indices, bit fields, SAL and calling convention.
    # Only the upstream Win32 primitive typedefs and SAL's no-op spelling are supplied locally.
    prefix = b'''typedef unsigned int UINT32;
typedef unsigned long DWORD;
typedef long LONG;
typedef int BOOL;
typedef unsigned long long UINT64;
typedef void *HANDLE;
typedef struct { DWORD LowPart; LONG HighPart; } LUID;
typedef struct { LONG x,y; } POINTL;
typedef struct { LONG left,top,right,bottom; } RECTL;
#define DUMMYUNIONNAME
#define DUMMYSTRUCTNAME
#define WINAPI __stdcall
#define WINUSERAPI __declspec(dllimport)
#define _In_
#define _Inout_
#define _Out_
#define _Out_writes_to_(a,b)
#define _Success_(a)
#define _When_(a,b)
#define _Pre_null_
__declspec(dllimport) HANDLE WINAPI GetStdHandle(DWORD);
__declspec(dllimport) BOOL WINAPI WriteFile(HANDLE,const void *,DWORD,DWORD *,void *);
__declspec(dllimport) __declspec(noreturn) void WINAPI ExitProcess(unsigned int);
'''
    (work/'ccd_sdk.h').write_bytes(prefix + lines('wingdi.h', 2796, 3024) + lines('wingdi.h', 3212, 3212)
        + lines('winuser.h', 12830, 12836) + lines('winuser.h', 12848, 12859))


def tool(env, candidate, name):
    p = os.environ.get(env) or (str(candidate) if candidate.exists() else shutil.which(name))
    if not p:
        raise FileNotFoundError('provide '+env+' for '+name)
    return p


def compile_pe(sdk, work, fetch=False):
    cc = tool('CLANG', LLVM/'bin/clang-18', 'clang-18')
    ld = tool('LLD_LINK', LLVM/'lib/llvm-18/bin/lld-link', 'lld-link')
    def call(args):
        subprocess.run(args, cwd=work, check=True, env={**os.environ, 'TMPDIR': str(work)})
    subset_headers(sdk, work, fetch)
    libs = []
    for dll, names in sorted(REQUIRED.items()):
        (work/(dll+'.def')).write_text('LIBRARY '+dll+'\nEXPORTS\n'+'\n'.join(sorted(names))+'\n')
        lib = dll+'.lib'
        call([ld,'/lib','/machine:arm','/def:'+dll+'.def','/out:'+lib]); libs.append(lib)
    call([cc,'--target=thumbv7-pc-windows-msvc','-march=armv7-a','-mfpu=none','-Os','-ffreestanding',
          '-fno-builtin','-fno-stack-protector','-fno-vectorize','-fno-slp-vectorize','-Wall','-Wextra',
          '-Werror','-I.','-c',HERE/'probe.c','-o','probe.obj'])
    call([ld,'/machine:arm','/subsystem:console,6.02','/entry:mainCRTStartup','/nodefaultlib','/dynamicbase',
          '/nxcompat','/timestamp:0','/opt:ref','/opt:icf','/out:DisplayPath.exe','probe.obj',*libs])
    raw = (work/'DisplayPath.exe').read_bytes()
    pe = pefile.PE(data=raw)
    o = pe.OPTIONAL_HEADER
    names = {d.dll.decode('ascii').lower(): sorted(i.name.decode('ascii') for i in d.imports) for d in pe.DIRECTORY_ENTRY_IMPORT}
    need(names == {k:sorted(v) for k,v in REQUIRED.items()}, 'unexpected ordinary imports')
    need(pe.FILE_HEADER.Machine == 0x1c4 and pe.FILE_HEADER.TimeDateStamp == 0 and o.Magic == 0x10b and o.Subsystem == 3
         and o.AddressOfEntryPoint & 1 and o.DllCharacteristics & 0x140 == 0x140 and not o.DATA_DIRECTORY[13].VirtualAddress,
         'wrong PE machine, entry, subsystem, protections or delay imports')
    witness = json.loads((HERE/'exports-15035.json').read_bytes())
    need(witness['wim_sha256'] == '527e6fa915058247ff3e3bf886dc74fff1132044e574a92fcf5b7463fca5b178'
         and witness['build'] == 15035 and witness['index'] == 1, 'wrong original witness')
    for dll, expected in names.items():
        w = witness['dlls'][dll]
        need(w['version'] == '10.0.15035.0' and w['machine'] == 'ARMNT/PE32'
             and sorted(w['exports']) == expected and all(not item['forwarder'] and int(item['rva'],16) for item in w['exports'].values()),
             '15035 named export witness mismatch: '+dll)
    info = {'file': 'DisplayPath.exe', 'bytes': len(raw), 'sha256': sha(raw), 'machine': '0x1c4/ARMNT',
            'pe': 'PE32/Thumb-2/console', 'entry_rva': hex(o.AddressOfEntryPoint),
            'imports': names, 'delay_imports': False, 'tools': {
            'clang': subprocess.check_output([cc,'--version'],text=True).splitlines()[0],
            'lld': subprocess.check_output([ld,'--version'],text=True).splitlines()[0]},
            'sdk_iso': URL, 'sdk': {k:{'offset':v[0],'length':v[1],'sha256':v[2]} for k,v in HEADER.items()},
            'arm_layout_checked_at_compile_time': {'path_bytes':72,'mode_bytes':64, 'target_signal_bytes':48},
            'stock_exports_report_sha256': sha((HERE/'exports-15035.json').read_bytes())}
    return raw, info


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--sdk-um', type=Path, default=HERE/'.local-sdk')
    ap.add_argument('--fetch-sdk', action='store_true', help='fetch missing verified public header ranges into the temporary build (no install)')
    ap.add_argument('--emit', action='store_true', help='write the EXE and build report in this project; default checks them')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(dir=HERE,prefix='.build-') as tmp:
        raw, report = compile_pe(args.sdk_um, Path(tmp), args.fetch_sdk)
    for name, data in [('DisplayPath.exe',raw),('build-report.json',(json.dumps(report,indent=2)+'\n').encode())]:
        if args.emit:
            (HERE/name).write_bytes(data)
        else:
            need((HERE/name).read_bytes() == data, 'rebuild disagrees: '+name)
    print('ARMNT PE',len(raw),'bytes',report['sha256'])


if __name__ == '__main__':
    main()
