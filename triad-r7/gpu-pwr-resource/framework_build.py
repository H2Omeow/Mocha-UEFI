"""Build an isolated ARMNT callback fixture using only the recorded local WDK/KMDF."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
KIT = ROOT / '.deps/wdk-rs5'
FW = ROOT / 'touch/vhf/.build/kmdf-1.21'
LLVM = ROOT / 'desktop/.build/tools/usr'
CC, LD = LLVM / 'bin/clang-18', LLVM / 'lib/llvm-18/bin/lld-link'
VER = '10.0.17763.0'
PINS = {CC: '8ef402d453d1ba4902e4ee0f0f847f6cfa01400c95aa43c24e97818b9c0e3f45',
        LD: '7ad9a0e8fe6d0e79b71172d731e33872c0274e49fceb7b516d774876d5a58ade',
        KIT/'manifest.json': 'f50c9fdf176e25570b0ef351a6f14d74f4beeaec692c966f02cd13740d46d28f',
        FW/'manifest.json': 'adba3c41dd120ddd193e60054b629c7a065de2e62ec9276f5d912788fabcc8c5'}
CONFIG = 'MochaPwrConfigureCallbacks'
ABI = 'MochaPwrFrameworkAbi'
TABLE = 'WdfFunctions_01021'
GLOBALS = 'WdfDriverGlobals'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def build(work):
    for p, pin in PINS.items():
        require(digest(p) == pin, 'changed local compiler input: ' + str(p))
    manifests = {KIT: json.loads((KIT/'manifest.json').read_bytes())['files'],
                 FW: json.loads((FW/'manifest.json').read_bytes())}
    inc = [KIT/'Include'/VER/p for p in ('km','shared','km/crt')] + [
        KIT/'VC/14.15.26726/include', FW/'Include/wdf/kmdf/1.21']
    overlay = {'version': 0, 'case-sensitive': False, 'roots': [
        {'name': str(p), 'type': 'directory', 'contents': [
            {'name': f.name, 'type': 'file', 'external-contents': str(f)}
            for f in sorted(p.iterdir()) if f.is_file()]} for p in inc]}
    (work/'vfs.json').write_text(json.dumps(overlay))
    flags = ['--target=thumbv7-pc-windows-msvc','-mcpu=cortex-a15','-mfpu=none','-mno-unaligned-access',
             '-mno-incremental-linker-compatible','-fms-extensions','-fms-compatibility-version=19.15',
             '-fno-vectorize','-fno-slp-vectorize','-ffreestanding','-nostdinc','-std=c11','-O2',
             '-Wall','-Wextra','-Werror','-D_ARM_=1','-D_KERNEL_MODE=1','-D_WIN32_WINNT=0x0a00',
             '-DNTDDI_VERSION=0x0a000003','-DKMDF_VERSION_MAJOR=1','-DKMDF_VERSION_MINOR=21',
             '-ivfsoverlay','vfs.json', *[i for p in inc for i in ('-isystem', str(p))]]
    env = {'PATH': '/usr/bin:/bin', 'LC_ALL':'C','TMPDIR':str(work),
           'LD_LIBRARY_PATH':os.pathsep.join(str(LLVM/p) for p in ('lib/x86_64-linux-gnu','lib/llvm-18/lib'))}
    def command(args):
        subprocess.run(args, cwd=work, env=env, timeout=60, check=True)
    units = ('resource', 'prepare', 'lifecycle', 'kmdf_fixture')
    headers = {}
    for n in units:
        command([CC,*flags,'-MD','-MF',n+'.d','-c',HERE/(n+'.c'),'-o',n+'.obj'])
        deps = shlex.split((work/(n+'.d')).read_text().partition(':')[2].replace('\\\n',' '))
        for path in map(Path, deps):
            if path.parent == HERE:
                require(path.name in {n+'.c','resource.h','prepare.h'}, 'unrecognized private source')
                continue
            base, = [p for p in manifests if path.is_relative_to(p)]
            key = path.relative_to(base).as_posix()
            if path not in headers:
                headers[path] = digest(path)
                require(headers[path] == manifests[base][key]['sha256'], 'changed local header: '+key)
    require({'ntddk.h','wdm.h','wdf.h','wdfresource.h','wdfobject.h','wdfdevice.h','wdffuncenum.h'}
            <= {p.name.lower() for p in headers}, 'missing framework contract header')
    command([LD,'/dll','/noentry','/nodefaultlib','/machine:arm','/subsystem:console','/timestamp:0',
             '/out:framework.dll', *(n+'.obj' for n in units), '/export:'+CONFIG,
             *('/export:'+name+',DATA' for name in (ABI,TABLE,GLOBALS))])
    return {'target': 'thumbv7-pc-windows-msvc','wdk':VER,'kmdf':'1.21','ntddi':'0x0a000003',
            'verified_headers':len(headers),'bytes':(work/'framework.dll').stat().st_size,
            'sha256':digest(work/'framework.dll'),'objects':{n:digest(work/(n+'.obj')) for n in units}}
