#!/usr/bin/python3
"""Produce a new local QEMU WinPE boot image from the untouched ADK WIM."""
import argparse
import gzip
import hashlib
import importlib.util
import io
import json
import mmap
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from PIL import Image

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DEP = ROOT / '.deps'
MEDIA = DEP / 'windows-media/adk-1809/media-trees.ivkqtU/complete'
RT = DEP / 'windows-media/surface-rt-80-cn/sources/Install.wim'
BASE_SHA = 'fcdca3fbf4fba55ad2c1c910efb7787a3a1173015bdf73d84fa1436be051e0b9'
RT_SHA = 'dcc09af03d9cbc7125a814e235de6b41cb73ac55a6bb63ddb24ae37791033951'
WALL = '/Windows/Web/Wallpaper/Windows/img0.jpg'
WALL_SHA = 'c90b3aba62f3aa303cbe9bb7e67745a431e712bed223abf3f61efd7d5a2cbcfc'
WIMUSR = DEP / 'windows-tools/wimlib-noble-1.14.4/sysroot/usr'
HIVEUSR = DEP / 'windows-tools/winpe-offline-tools/sysroot/usr'
FATUSR = DEP / 'windows-tools/sysroot/usr'
CROSS = DEP / 'sysroot/usr'
QCONFIG = ROOT / 'build/winprobe-gicc-parking/qemu/.config'
UBOOT = ROOT / 'build/u-boot-src'
WENV = dict(os.environ, LD_LIBRARY_PATH=str(WIMUSR/'lib/x86_64-linux-gnu'), LC_ALL='C.UTF-8')


def sha(path):
    with path.open('rb') as src:
        return hashlib.file_digest(src,'sha256').hexdigest()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def wim(*arguments, **kwargs):
    return subprocess.check_output([WIMUSR/'bin/wimlib-imagex',*arguments],env=WENV,**kwargs)


def extract(image, name):
    return wim('extract',image,'1',name,'--to-stdout')


def load(name,path):
    spec = importlib.util.spec_from_file_location(name,path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def report(path, obj):
    path.write_text(json.dumps(obj,indent=2,ensure_ascii=False)+'\n')


def read_service(hive):
    env = dict(os.environ,LD_LIBRARY_PATH=str(HIVEUSR/'lib/x86_64-linux-gnu'),
               PYTHONPATH=str(HIVEUSR/'lib/python3/dist-packages'),PYTHONDONTWRITEBYTECODE='1')
    code = '''import hivex,json,sys
h=hivex.Hivex(sys.argv[1]); root=h.root(); sel=h.node_get_child(root,'Select')
c=h.value_dword(h.node_get_value(sel,'Current')); name='ControlSet%03d'%c
s=h.node_get_child(h.node_get_child(root,name),'Services')
print(json.dumps({'current':name,'services_count':len(h.node_children(s)),'Themes':bool(h.node_get_child(s,'Themes'))}))'''
    return json.loads(subprocess.check_output(['/usr/bin/python3','-c',code,hive],env=env))


def compile_helper(work,source_wim):
    pe = load('peimports',ROOT/'desktop/build.py').PE
    usr = ROOT/'desktop/.build/tools/usr'
    clang, link = usr/'bin/clang-18', usr/'lib/llvm-18/bin/lld-link'
    libraries = []
    exports = {}
    for name in ('kernel32','user32','ole32','oleacc','oleaut32'):
        dll = work/(name+'.dll')
        dll.write_bytes(extract(source_wim,'/Windows/System32/'+dll.name))
        binary = pe(dll)
        if binary.machine != 0x1c4:
            raise ValueError(f'{dll.name} must be ARMNT')
        exports[dll.name] = binary.exports()
        definition = work/(name+'.def')
        definition.write_text('LIBRARY '+dll.name+'\nEXPORTS\n'+'\n'.join(sorted(exports[dll.name]))+'\n')
        lib = work/(name+'.lib')
        subprocess.run([link,'/lib','/machine:arm','/def:'+str(definition),'/out:'+str(lib)],check=True)
        libraries.append(lib)
    obj = work/'startup.obj'
    subprocess.run([clang,'--target=armv7-pc-windows-msvc','-mcpu=cortex-a15','-mthumb','-Os','-ffreestanding',
                    '-fno-builtin','-fno-stack-protector','-mno-stack-arg-probe','-Wall','-Wextra','-Werror',
                    '-c',HERE/'startup.c','-o',obj],check=True)
    target = work/'PeNativeStart.exe'
    subprocess.run([link,'/machine:arm','/nodefaultlib','/entry:mainCRTStartup','/subsystem:console,6.02',
                    '/dynamicbase','/nxcompat','/timestamp:0','/opt:ref','/out:'+str(target),obj,*libraries],check=True)
    payload = pe(target)
    imports = payload.imports()
    if payload.machine != 0x1c4 or not payload.entry & 1 or any(set(names)-exports[dll] for dll,names in imports.items()):
        raise ValueError('Startup helper import or ARMNT validation failed')
    return target,imports


def build(output):
    base = MEDIA/'sources/boot.wim'
    if sha(base)!=BASE_SHA or sha(RT)!=RT_SHA:
        raise ValueError('Original Microsoft WIM identity mismatch')
    output.mkdir(parents=True,exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='qemu-pe-media-') as tmp:
        work = Path(tmp)
        next_wim = work/'media/sources/boot.wim'
        shutil.copytree(MEDIA,work/'media')
        paths = {p.casefold() for p in wim('dir',base,'1').decode().splitlines()}
        probe_paths = ['/Windows/explorer.exe','/Windows/System32/devmgmt.msc','/Windows/System32/devmgr.dll',
                       '/Windows/System32/mmc.exe','/Windows/System32/notepad.exe','/Windows/System32/comdlg32.dll',
                       '/Windows/System32/shell32.dll','/Windows/System32/uxtheme.dll','/Windows/Resources/Themes/aero/aero.msstyles']
        components = {p:p.casefold() in paths for p in probe_paths}
        hive = work/'SYSTEM.hiv'
        hive.write_bytes(extract(base,'/Windows/System32/config/SYSTEM'))
        registry = read_service(hive)
        helper,imports = compile_helper(work,base)
        wallpaper = work/'winpe.jpg'
        wallpaper.write_bytes(extract(RT,WALL))
        if sha(wallpaper)!=WALL_SHA:
            raise ValueError('Microsoft wallpaper identity mismatch')
        bmp = work/'PeWallpaper.bmp'
        with Image.open(wallpaper) as image:
            image.convert('RGB').save(bmp)
        files = {'/Windows/System32/startnet.cmd':HERE/'startnet.cmd','/Windows/System32/winpe.jpg':wallpaper,
                 '/Windows/System32/PeWallpaper.bmp':bmp,'/Windows/System32/PeNativeStart.exe':helper}
        commands = ''.join(f'add "{path}" "{dst}"\n' for dst,path in files.items())
        wim('update',next_wim,'1',input=commands.encode())
        for dst,path in files.items():
            if extract(next_wim,dst)!=path.read_bytes():
                raise ValueError(f'Updated WIM read-back failed for {dst}')
        critical = ['/Windows/System32/'+f for f in ('notepad.exe','comdlg32.dll','shell32.dll','ci.dll','ntoskrnl.exe',
                    'Boot/winload.efi','winpeshl.exe','wpeinit.exe','config/DEFAULT','config/SYSTEM','config/SOFTWARE')]
        preserved = {}
        for path in critical:
            original = digest(extract(base,path))
            if digest(extract(next_wim,path))!=original:
                raise ValueError(f'Original WIM component changed: {path}')
            preserved[path] = original
        wim('verify',next_wim)
        disk = work/'qemu-pe.img.gz'
        pack = load('packdisk',ROOT/'make_winprobe_disk.py')
        pack.package(work/'media',disk,256,FATUSR/'bin')
        raw = work/'verify.img'
        with gzip.open(disk,'rb') as source, raw.open('wb') as dest:
            shutil.copyfileobj(source,dest,1024*1024)
        readback = work/'readback'
        outer = {}
        for rel in ('sources/boot.wim','EFI/Boot/bootarm.efi','EFI/Microsoft/Boot/BCD','Boot/boot.sdi','bootmgr.efi'):
            subprocess.run([FATUSR/'bin/mcopy','-i',str(raw)+'@@1048576','-o','::/'+rel,readback],check=True)
            expected = sha(next_wim if rel=='sources/boot.wim' else MEDIA/rel)
            if sha(readback)!=expected: raise ValueError(f'GPT read-back failed for {rel}')
            outer[rel] = expected
        readback.unlink(); raw.unlink()
        print('Building QEMU U-Boot with verified private RAM disk',flush=True)
        obj = work/'firmware'
        (obj/'cmd').mkdir(parents=True)
        shutil.copyfile(QCONFIG,obj/'.config')
        os.link(disk,obj/'cmd/mocha_winprobe_disk.gz')
        env = dict(os.environ, PATH=f'{CROSS}/bin:'+os.environ['PATH'],
                   LD_LIBRARY_PATH=f'{CROSS}/lib/x86_64-linux-gnu:{CROSS}/lib',SWIG_LIB=str(CROSS/'share/swig4.0'),
                   PYTHONPATH=str(CROSS/'lib/python3/dist-packages'),PYTHONDONTWRITEBYTECODE='1',
                   LC_ALL='C',TZ='UTC',SOURCE_DATE_EPOCH='1536971574')
        make = ['make','-C',str(UBOOT),'O='+str(obj),'CROSS_COMPILE='+str(CROSS/'bin/arm-linux-gnueabihf-')]
        with (output/'build.log').open('w') as log:
            for args in (['olddefconfig'],['-j6','KCFLAGS=-DCFG_PRAM=0x38400','u-boot.bin']):
                subprocess.run(make+args,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
        firmware = obj/'u-boot.bin'
        with firmware.open('rb') as src, mmap.mmap(src.fileno(),0,access=mmap.ACCESS_READ) as data, disk.open('rb') as payload:
            at = data.find(payload.read(256))
            if at<0 or digest(memoryview(data)[at:at+disk.stat().st_size])!=sha(disk):
                raise ValueError('Linked firmware does not contain the verified GPT image')
        info = {'source_wim':str(base.relative_to(ROOT)),'source_sha256':BASE_SHA,'edition':'Windows PE ARM 17763.1 en-US',
                'components':components,'active_control_set':registry,'wallpaper_source':str(RT.relative_to(ROOT)),
                'wallpaper_source_sha256':RT_SHA,'wallpaper_inside_wim':WALL,'wallpaper_sha256':WALL_SHA,
                'original_winpe_jpg_sha256':digest(extract(base,'/Windows/System32/winpe.jpg')),
                'updates_sha256':{dst:sha(p) for dst,p in files.items()},'helper_imports':imports,
                'preserved_wim_files_sha256':preserved,'gpt_readback_sha256':outer,'disk_sha256':sha(disk),
                'firmware_sha256':sha(firmware),'firmware_gzip_offset':at,'qemu_config_sha256':sha(obj/'.config')}
        for src,name in ((next_wim,'boot.wim'),(firmware,'qemu-pe.bin'),(disk,'qemu-pe.img.gz'),(wallpaper,'winpe.jpg')):
            shutil.copyfile(src,output/name)
        report(output/'manifest.json',info)
        print(str(output/'manifest.json'),flush=True)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path,help='new output directory under the project build directory')
    args = parser.parse_args()
    out = args.output.resolve()
    if not out.is_relative_to(ROOT/'build') or any(out.is_relative_to(ROOT/'build'/n) for n in ('winpe-live-view','winpe-native-live')):
        parser.error('Select a new project build subdirectory')
    build(out)
