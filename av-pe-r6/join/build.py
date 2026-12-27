#!/usr/bin/env python3
"""Build the optional ARMNT GUI against the actual 15035 ARM WinRE DLLs, entirely offline."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LLVM = ROOT / 'desktop/.build/tools/usr'
WIMTOOLS = ROOT / '.deps/windows-tools/wimlib-noble-1.14.4/sysroot/usr'
WIM = ROOT / '.deps/windows-media/15035-arm32/recovery/winre.wim'
INCLUDE = ROOT / 'build/windows-avwifi-15035/check/sdk/usr/share/mingw-w64/include'
PE = runpy.run_path(str(ROOT / 'desktop/build.py'))['PE']
ALLOWED = {
    'kernel32': 'ExitProcess GetCommandLineW GetLastError GetModuleHandleW GetTickCount',
    'user32': '''BeginPaint CreateWindowExW DefWindowProcW DestroyWindow DispatchMessageW DrawTextW EnableWindow
        EndPaint FillRect GetClientRect GetMessageW GetSystemMetrics InvalidateRect IsWindowEnabled KillTimer
        LoadCursorW MessageBoxW MoveWindow PostQuitMessage RegisterClassW SendMessageW SetForegroundWindow
        SetProcessDPIAware SetTimer ShowWindow TranslateMessage UpdateWindow wsprintfW''',
    'gdi32': 'CreateFontW CreateSolidBrush DeleteObject SelectObject SetBkMode SetTextColor',
    'cfgmgr32': 'CM_Get_Device_IDW CM_Get_DevNode_Status CM_Get_Parent',
    'setupapi': '''SetupDiDestroyDeviceInfoList SetupDiEnumDeviceInfo SetupDiGetClassDevsW
        SetupDiGetDeviceRegistryPropertyW SetupDiOpenDevRegKey''',
    'advapi32': 'RegQueryValueExW RegCloseKey',
    'bcrypt': 'BCryptGenRandom',
    'wlanapi': 'WlanConnect WlanOpenHandle WlanCloseHandle WlanEnumInterfaces WlanFreeMemory WlanQueryInterface',
    'msvcrt': 'memcpy memset memcmp',
}


def sha(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def run(args, **kw):
    return subprocess.run(args, check=True, **kw)


def build(wim, index, include, out):
    env = dict(os.environ, LD_LIBRARY_PATH=str(WIMTOOLS / 'lib/x86_64-linux-gnu'))
    wi = WIMTOOLS / 'bin/wimlib-imagex'
    link = LLVM / 'lib/llvm-18/bin/lld-link'
    meta = ET.fromstring(run([wi, 'info', wim, '--xml'], env=env, capture_output=True).stdout)
    im = meta.find(f"IMAGE[@INDEX='{index}']")
    if im is None or (im.findtext('WINDOWS/ARCH'), im.findtext('WINDOWS/VERSION/BUILD')) != ('5','15035'):
        raise ValueError('Need an ARM32 Windows 15035 reference WIM and matching index')
    if not (include/'wlanapi.h').is_file():
        raise ValueError('Set --include to an existing mingw-w64 SDK (no downloads)')
    objects = []
    providers = {}
    flags = ['--target=armv7-w64-windows-gnu', '-mthumb', '-mcpu=cortex-a15', '-std=gnu11', '-Os',
             '-fms-extensions', '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-mno-stack-arg-probe',
             '-ffunction-sections', '-fdata-sections', '-Wall', '-Wextra', '-Werror', '-isystem', str(include)]
    out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=out, prefix='objects-') as temp:
        d = Path(temp)
        for src in ('protocol', 'station', 'gui'):
            obj = d/(src+'.obj')
            run([LLVM/'bin/clang-18', *flags, '-c', HERE/(src+'.c'), '-o', obj]); objects.append(obj)
        run([wi,'extract',wim,index,*('/Windows/System32/'+m+'.dll' for m in ALLOWED),
             '--dest-dir='+temp], env=env, stdout=subprocess.DEVNULL)
        libs = []
        for m, names in ALLOWED.items():
            dll = m+'.dll'; p = next(x for x in d.iterdir() if x.name.lower()==dll); ref = PE(p)
            if ref.machine!=0x1c4: raise ValueError('Non-ARMNT provider: '+dll)
            wanted = set(names.split()); missing = wanted-ref.exports()
            if missing: raise ValueError(f'{dll} does not export {missing}')
            providers[dll] = sha(p)
            defn, lib = d/(m+'.def'), d/(m+'.lib')
            defn.write_text('LIBRARY '+dll+'\nEXPORTS\n'+'\n'.join(sorted(wanted))+'\n')
            run([link, '/lib', '/machine:arm', '/def:'+str(defn), '/out:'+str(lib)]); libs.append(lib)
        exe, linkmap = d/'WIFIJOIN.EXE', d/'join.map'
        run([link, '/machine:arm', '/nodefaultlib', '/entry:mainCRTStartup', '/subsystem:windows,6.02',
             '/timestamp:0', '/dynamicbase', '/nxcompat', '/opt:ref', '/map:'+str(linkmap),
             '/out:'+str(exe), *objects, *libs])
        pe=PE(exe); imports=pe.imports()
        if (pe.machine,pe.subsystem,pe.magic,pe.entry&1)!=(0x1c4,2,0x10b,1):
            raise ValueError('Expected an ARMNT/Thumb PE32 GUI')
        for dll, symbols in imports.items():
            if set(symbols)-set(ALLOWED[dll.removesuffix('.dll')].split()): raise ValueError('Unexpected import: '+dll)
        for dll, needed in {'bcrypt.dll':['BCryptGenRandom'], 'wlanapi.dll':['WlanConnect','WlanQueryInterface']}.items():
            assert set(needed)<=set(imports[dll])
        report=dict(name=exe.name,bytes=exe.stat().st_size,sha256=sha(exe),machine='0x01c4',
                    subsystem='Windows GUI',thumb_entry=hex(pe.entry),image_name=im.findtext('NAME'),
                    wim=wim.name,wim_sha256=sha(wim),index=int(index),build=15035,architecture='ARM32',
                    providers=providers,imports=imports,
                    sources={p:sha(HERE/p) for p in ('gui.c','join.h','station.c','protocol.c','protocol.h','build.py')})
        receipt=d/'build.json'; receipt.write_text(json.dumps(report,indent=2)+'\n')
        os.replace(exe,out/exe.name); os.replace(receipt,out/receipt.name)
        print(report['name'],report['bytes'],report['sha256'],sum(map(len,imports.values())),'verified imports')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--wim',type=Path,default=WIM); p.add_argument('--index',default='1')
    p.add_argument('--include',type=Path,default=INCLUDE); p.add_argument('--out',type=Path,default=HERE)
    a=p.parse_args(); build(a.wim.resolve(),a.index,a.include.resolve(),a.out.resolve())
