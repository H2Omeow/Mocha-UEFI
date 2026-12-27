#!/usr/bin/python3
"""Link two inert ARMNT WDDM probes. Nothing here installs or loads a driver."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
import pefile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
KIT = ROOT / '.deps/wdk-rs5'
VER = '10.0.17763.0'
KL = KIT / 'Lib' / VER / 'km/arm'
LLVM = ROOT / 'desktop/.build/tools/usr'
CC = LLVM / 'bin/clang-18'
LD = LLVM / 'lib/llvm-18/bin/lld-link'
WIMROOT = ROOT / '.deps/windows-tools/wimlib-noble-1.14.4/sysroot/usr'
WIM = ROOT / '.deps/windows-media/15035-arm32/sources/install.wim'
WIM_SHA = '527e6fa915058247ff3e3bf886dc74fff1132044e574a92fcf5b7463fca5b178'
DISP_SHA = 'ff8a73dfdaeb2e2c0375e035c14af6a0103e304a00b28a77ca07946af117201c'
DISP_ISO = 'Program Files/Windows Kits/10/Lib/10.0.17763.0/km/arm/displib.lib'
DISP_EXTENT = (1334603776, 665474)
VARIANTS = {'dod':'DxgkInitializeDisplayOnlyDriver', 'full':'DxgkInitialize'}
KLIBS = ('ntoskrnl.lib', 'bufferoverflowfastfailk.lib', 'cfg_support_v1.lib', 'libcntpr.lib', 'hal.lib')


def require(ok, why):
    if not ok:
        raise ValueError(why)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def saved(obj):
    return json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True) + '\n'


def library(local, direct):
    if local is not None:
        data = local.read_bytes()
    else:
        sys.path.insert(0, str(ROOT / 'touch-platform'))
        from stage_wdk_rs5 import Volume
        v = Volume(direct)
        kind, n, extents = v.entry(v.locate(DISP_ISO))
        require((kind, n, extents) == (5, DISP_EXTENT[1], [DISP_EXTENT]), 'unexpected Microsoft ISO allocation')
        data = v.fetch(*DISP_EXTENT)
    require((len(data), sha(data)) == (DISP_EXTENT[1], DISP_SHA), 'ARM displib.lib hash/size mismatch')
    return data


def tool_env(tmp):
    # Keep implicit compiler temps in the private directory. No changes to kit, image or system.
    return dict(os.environ, TMPDIR=str(tmp), TEMP=str(tmp), TMP=str(tmp), LC_ALL='C', TZ='UTC')


def run(args, wd, **kwargs):
    return subprocess.run(args, cwd=wd, env=tool_env(wd), check=True, **kwargs)


def compile_link(work, blob, variant):
    work.mkdir()
    incl = [KIT/'Include'/VER/p for p in ('km','shared','km/crt')] + [KIT/'VC/14.15.26726/include']
    (work/'case.json').write_text(saved({'version':0, 'case-sensitive':False, 'roots':[
        {'type':'directory','name':str(p),'contents':[
            {'type':'file','name':f.name,'external-contents':str(f)} for f in sorted(p.iterdir()) if f.is_file()]} for p in incl]}))
    (work/'displib.lib').write_bytes(blob)
    flags = ['--target=thumbv7-pc-windows-msvc','-fms-extensions','-fms-compatibility-version=19.15','-Os',
             '-ffunction-sections','-fdata-sections','-mno-incremental-linker-compatible',
             '-Werror=implicit-function-declaration','-Werror=incompatible-pointer-types','-D_ARM_=1','-D_KERNEL_MODE=1',
             '-D_WIN32_WINNT=0x0A00','-DNTDDI_VERSION=0x0A000003','-DDXGKDDI_INTERFACE_VERSION=0x300E',
             '-DPROBE_'+variant.upper(),'-ivfsoverlay','case.json']
    for p in incl:
        flags.extend(('-isystem',str(p)))
    run([CC,*flags,'-MD','-MF','probe.d','-c',HERE/'probe.c','-o','probe.obj'],work)
    # LLD 18 lacks the MS LINK absolute symbol for a missing dynamic-value relocation table.
    # This is zero-valued PE load-config metadata, not a callable DDI or an IAT entry.
    (work/'empty-dvrt.S').write_text('.globl __dynamic_value_reloc_table\n.set __dynamic_value_reloc_table, 0\n')
    run([CC,flags[0],'-c','empty-dvrt.S','-o','empty-dvrt.obj'],work)
    flags = ['/driver','/machine:arm','/subsystem:native,10.00','/entry:DriverEntry','/nodefaultlib','/opt:ref',
             '/opt:noicf','/dynamicbase','/nxcompat','/integritycheck','/release','/timestamp:0',
             '/include:MochaLinkReference','/map:probe.map','/out:probe.link-only.pe','probe.obj','empty-dvrt.obj']
    libs = [KL/s for s in KLIBS]
    # Only difference from the control is the explicit ARM display support library.
    control = subprocess.run([LD,*flags,*libs],cwd=work,env=tool_env(work),capture_output=True,text=True)
    errors = re.findall(r'undefined symbol: ([^\s]+)',control.stderr)
    require(control.returncode != 0 and errors == [VARIANTS[variant]], 'unexpected no-displib result: '+control.stderr)
    require(not (work/'probe.link-only.pe').exists(), 'control should not produce an image')
    run([LD,*flags,'displib.lib',*libs],work)
    return work/'probe.link-only.pe', errors[0]


def kit_inputs(work):
    manifest = KIT/'manifest.json'
    catalog = json.loads(manifest.read_text())['files']
    dep = (work/'probe.d').read_text().partition(':')[2].replace('\\\n',' ')
    paths = {Path(p).resolve() for p in shlex.split(dep)}
    require(HERE/'probe.c' in paths,'dependency file lacks source')
    paths.remove(HERE/'probe.c')
    require(KIT/'Include'/VER/'km/dispmprt.h' in paths and KIT/'Include'/VER/'shared/d3dkmddi.h' in paths,
            'actual WDK display headers were not used')
    out = {}
    for p in paths | {KL/s for s in KLIBS}:
        rel = str(p.relative_to(KIT)); h = digest(p)
        require(h == catalog[rel]['sha256'],'mismatched kit header/library: '+rel)
        out[rel] = h
    return dict(manifest_sha256=digest(manifest),checked_header_count=len(paths),files_sha256=out)


def media(reports, work):
    import xml.etree.ElementTree as ET
    from verify import imports
    require(digest(WIM) == WIM_SHA, 'not the pinned original Enterprise 15035 WIM')
    env = dict(tool_env(work),LD_LIBRARY_PATH=str(WIMROOT/'lib/x86_64-linux-gnu'))
    def wim(*args):
        return subprocess.check_output([WIMROOT/'bin/wimlib-imagex',*args],cwd=work,env=env)
    xml = ET.fromstring(wim('info',WIM,'--xml'))
    idx = xml.find("IMAGE[@INDEX='1']")
    require(idx is not None and idx.findtext('WINDOWS/VERSION/BUILD') == '15035' and
            idx.findtext('WINDOWS/ARCH') == '5','WIM index is not ARM 15035')
    req = {}
    for rep in reports.values():
        for mod,names in rep['ordinary_imports'].items():
            req.setdefault(mod,set()).update(names)
    require(set(req) == {'ntoskrnl.exe'}, 'unexpected module; do not synthesize providers')
    files = {}
    for rel in ('ntoskrnl.exe','drivers/dxgkrnl.sys','drivers/BasicDisplay.sys'):
        source = '/Windows/System32/'+rel
        data = wim('extract',WIM,'1',source,'--to-stdout')
        p = pefile.PE(data=data)
        v = p.VS_FIXEDFILEINFO[0]; version = (v.FileVersionMS>>16,v.FileVersionMS&65535,v.FileVersionLS>>16,v.FileVersionLS&65535)
        require(p.FILE_HEADER.Machine == 0x1c4 and p.OPTIONAL_HEADER.Magic == 0x10b and version[2] == 15035,
                'unexpected stock PE: '+rel)
        row = dict(sha256=sha(data),version='.'.join(map(str,version)),bytes=len(data),machine='ARMNT (0x01c4)')
        if rel == 'drivers/BasicDisplay.sys':
            row['ordinary_import_provider_counts'] = {n:len(syms) for n,syms in imports(p).items()}
            row['delay_import_directory'] = bool(p.OPTIONAL_HEADER.DATA_DIRECTORY[13].Size)
        else:
            exports = {s.name.decode():s for s in p.DIRECTORY_ENTRY_EXPORT.symbols if s.name}
            if rel == 'ntoskrnl.exe':
                receipts = {}
                for sym in sorted(req[rel]):
                    e = exports.get(sym)
                    require(e is not None and e.address != 0 and not e.forwarder, 'no direct export: '+rel+'!'+sym)
                    receipts[sym] = dict(ordinal=e.ordinal,rva=hex(e.address),forwarder=None)
                row['verified_named_exports'] = receipts
            else:
                row['registration_ddi_named_exports'] = {name:name in exports for name in VARIANTS.values()}
                require(not any(row['registration_ddi_named_exports'].values()),'unexpected stock dxgkrnl exports')
        files[source] = row
    return dict(wim=str(WIM.relative_to(ROOT)),wim_sha256=WIM_SHA,index=1,image=idx.findtext('NAME'),
                architecture='5 (ARM)',build='15035',files=files)


def main():
    from verify import archive, inspect
    import capstone
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--displib',type=Path,help='read the pinned ARM displib.lib from your local licensed EWDK')
    parser.add_argument('--direct',action='store_true',help='bypass proxy for official Microsoft ISO range reads')
    parser.add_argument('--write-report',metavar='NAME',help='write a NEW JSON file in this directory; otherwise check report.json')
    parser.add_argument('--keep',metavar='NEW_DIR',help='keep two .link-only.pe and .map pairs locally, without INF/SYS/CAT')
    args = parser.parse_args()
    def here_child(name):
        require(name not in ('','.','..') and Path(name).name == name, 'output must be directly under wddm-link')
        p = HERE/name
        require(not p.exists() and not p.is_symlink(),'refusing to overwrite: '+name)
        return p
    out = here_child(args.write_report) if args.write_report else None
    if out:
        require(out.suffix == '.json','report must end in .json')
    keep = here_child(args.keep) if args.keep else None
    require(not keep or keep != out,'output paths must differ')
    blob = library(args.displib,args.direct)
    members = archive(blob,VARIANTS.values())
    with tempfile.TemporaryDirectory(dir=HERE,prefix='.link-check-') as tmp:
        work = Path(tmp)
        runs = []; kit = None
        for i in (1,2):
            result = {}
            for name,api in VARIANTS.items():
                wd = work/f'build-{i}-{name}'
                image, err = compile_link(wd,blob,name)
                deps = kit_inputs(wd)
                if kit is None:
                    kit = deps
                require(deps == kit,'unexpected difference in WDK inputs')
                rep = inspect(image,api,members['public_function_definitions'][api]['member'],err)
                require(rep['ordinary_import_count'] == len(rep['ordinary_imports']['ntoskrnl.exe']),
                        'normal import count does not match the kernel name table')
                result[name] = rep
                if i == 2:
                    prev = work/f'build-1-{name}'
                    for fn in ('probe.map','probe.link-only.pe'):
                        require((prev/fn).read_bytes() == (wd/fn).read_bytes(),f'{name} {fn}: different rebuild')
            runs.append(result)
        require(runs[0] == runs[1],'mismatched rebuild receipts')
        report = dict(scope='Static link and ordinary PE import/export checks only; no execution, load, registration, device or 3D test.',
                      build=dict(target='thumbv7-pc-windows-msvc',wdk_version=VER,ntddi_version='0x0a000003',
                                 public_ddi_version='DXGKDDI_INTERFACE_VERSION_WIN8 = 0x300e',
                                 source_sha256={s:digest(HERE/s) for s in ('probe.c','build.py','verify.py')},
                                 clang=run([CC,'--version'],work,capture_output=True,text=True).stdout.splitlines()[0],
                                 linker=run([LD,'--version'],work,capture_output=True,text=True).stdout.strip(),
                                 clang_sha256=digest(CC),linker_sha256=digest(LD),
                                 pefile_version=pefile.__version__,capstone_version=capstone.__version__,kit_inputs=kit),
                      displib=dict(iso_path=DISP_ISO,iso_offset=DISP_EXTENT[0],bytes=len(blob),sha256=DISP_SHA,**members),
                      probes=runs[0],rebuild=dict(independent_directories=2,pe_and_map_byte_identical=True),
                      target_media=media(runs[0],work))
        result = saved(report)
        if out:
            with out.open('x',encoding='utf-8') as f:
                f.write(result)
        else:
            require(result == (HERE/'report.json').read_text(encoding='utf-8'),'report differs from recorded result')
        if keep:
            keep.mkdir(mode=0o700)
            for name in VARIANTS:
                for ext in ('map','link-only.pe'):
                    shutil.copyfile(work/f'build-1-{name}'/('probe.'+ext),keep/(name+'.'+ext))
    for name, r in runs[0].items():
        print(f"{name}: {r['bytes']} bytes, {r['sha256']}; {r['ordinary_import_count']} direct 15035 kernel exports verified")
    print('Two clean identical builds, two expected unresolved-symbol controls; entry returns STATUS_NOT_SUPPORTED. No image executed.')


if __name__ == '__main__':
    main()
