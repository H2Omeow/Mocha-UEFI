#!/usr/bin/python3
"""Build a temporary, no-entry ARMNT callback table using the verified WDK."""
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
KIT = ROOT/'.deps/wdk-rs5'
VER = '10.0.17763.0'
LLVM = ROOT/'desktop/.build/tools/usr'
CC = LLVM/'bin/clang-18'
LD = LLVM/'lib/llvm-18/bin/lld-link'
COMMIT = '8e2ed51f321777d3e1f21d9d72effaa9420ddd4e'
BOARD = {'arch/arm/boot/dts/panel-s-wqxga-7-9-x6.dtsi': '59fbe07813bdfad9eb9b5c1a0db7f9bc4ecbb068',
         'arch/arm/boot/dts/tegra124-mocha.dts': '1bd569cb2560dc2ed05d5ce9503dc8152b8a5ab7'}

def need(ok, why):
    if not ok:
        raise ValueError(why)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def board_inputs():
    base = HERE.parent/'board/references'
    tree = json.loads((base/'tree.json').read_bytes())
    need(tree['sha'] == COMMIT and not tree['truncated'], 'unexpected board-source tree')
    entries = {v['path']: v['sha'] for v in tree['tree'] if v['path'] in BOARD}
    need(entries == BOARD, 'board source ids do not match')
    hashes = {}
    for name,val in BOARD.items():
        data = (base/'kernel'/name).read_bytes()
        need(hashlib.sha1(b'blob '+str(len(data)).encode()+bytes(1)+data).hexdigest() == val, name)
        if 'panel-' in name:
            need(b'hactive = <1536>' in data and b'vactive = <2048>' in data,'board timing')
        else:
            need(b'nvidia,fb-bpp = <32>' in data, 'board pixel depth')
        hashes[name] = sha(data)
    return hashes

def build(work, src=None):
    src = (HERE/'present.c' if src is None else Path(src)).resolve()
    stem = src.stem
    inc = [KIT/'Include'/VER/s for s in ('km','shared','km/crt')] + [KIT/'VC/14.15.26726/include']
    roots = [{'type':'directory','name':str(d),'contents':[
        {'type':'file','name':f.name,'external-contents':str(f)} for f in sorted(d.iterdir()) if f.is_file()]} for d in inc]
    (work/'overlay.json').write_text(json.dumps({'version':0,'case-sensitive':False,'roots':roots}))
    flags = ['--target=thumbv7-pc-windows-msvc','-mcpu=cortex-a15','-mfpu=none','-ffreestanding','-fno-builtin',
        '-fno-vectorize','-fno-slp-vectorize','-mno-unaligned-access','-fms-extensions',
        '-fms-compatibility-version=19.15','-mno-incremental-linker-compatible','-O2',
        '-Werror=implicit-function-declaration','-Werror=incompatible-pointer-types',
        '-D_ARM_=1','-D_KERNEL_MODE=1','-D_WIN32_WINNT=0x0A00','-DNTDDI_VERSION=0x0A000003',
        '-DDXGKDDI_INTERFACE_VERSION=0x300e','-ivfsoverlay','overlay.json']
    for d in inc:
        flags.extend(('-isystem',str(d)))
    subprocess.run([CC,*flags,'-MD','-MF','deps.d','-c',src,'-o',stem+'.obj'],cwd=work,check=True)
    subprocess.run([LD,'/dll','/noentry','/machine:arm','/subsystem:native,10.00','/nodefaultlib',
        '/dynamicbase','/nxcompat','/base:0x10000000','/timestamp:0','/out:'+stem+'.dll',stem+'.obj'],cwd=work,check=True)
    dep = (work/'deps.d').read_text().partition(':')[2].replace(chr(92)+chr(10),' ')
    paths = {Path(s).resolve() for s in shlex.split(dep)}
    need(src in paths,'missing callback source'); paths.remove(src)
    manifest = KIT/'manifest.json'; approved = json.loads(manifest.read_bytes())['files']; used = {}
    for p in sorted(paths):
        key = p.relative_to(KIT).as_posix(); h = sha(p.read_bytes())
        need(h == approved[key]['sha256'], 'unexpected header: '+key); used[key] = h
    for key in ('km/dispmprt.h','shared/d3dkmddi.h','shared/d3dkmdt.h'):
        need('Include/'+VER+'/'+key in used,'missing public DDI header: '+key)
    return (work/(stem+'.dll')).read_bytes(),used

if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='mocha-dod-') as t:
        board_inputs(); binary,headers = build(Path(t)); print(len(binary),'bytes;',len(headers),'verified headers;',sha(binary))
