#!/usr/bin/python3
"""Offline: build WIFICHECK.EXE from existing LLVM, verified headers and original 15035 WinPE."""
import shutil
import re
import json
import runpy
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from subprocess import PIPE, DEVNULL
import pefile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
base = runpy.run_path(str(ROOT/'cpu-gpu-check/build.py'))
sha, run, need = (base[x] for x in ('sha', 'run', 'need'))
wim = base['wim']
BOOT = ROOT/'.deps/windows-media/15035-arm32/sources/boot.wim'
INDEX = '2'
EXPECTED = '88648199847b7972591d6e16e5a8d267661c056ad83f077f1f7edde89083a8ec'
STATIC = ('kernel32.dll','msvcrt.dll','ntdll.dll','setupapi.dll','cfgmgr32.dll','advapi32.dll','ole32.dll','iphlpapi.dll','bcrypt.dll')
SOURCES = ('main.c','identity.c','radio.c','ip.c','pnp.c')
NAME = 'WIFICHECK.EXE'

class PEProviders(base['Providers']):
    def __init__(self, tmp):
        self.tmp, self.tables, self.files = tmp, {}, {}
        self.extract([*STATIC,'apisetschema.dll'])
        with pefile.PE(str(self.files['apisetschema.dll']), fast_load=True) as pe:
            self.apisets = base['schema_v6'](pe)

    def extract(self, names):
        for n in names:
            need(re.fullmatch(r'[\w-]+\.dll', n), 'Invalid provider name')
        wim('extract', BOOT, INDEX, *['/Windows/System32/'+n for n in names],
            '--dest-dir='+str(self.tmp), '--no-acls', stdout=DEVNULL)
        byname = {p.name.lower():p for p in self.tmp.iterdir()}
        self.files.update({n:byname[n] for n in names})

def build():
    need(sha(BOOT)==EXPECTED,'Original 15035 boot.wim hash mismatch')
    tree=ET.fromstring(wim('info',BOOT,'--xml',stdout=PIPE).stdout)
    im=tree.find("./IMAGE[@INDEX='2']/WINDOWS")
    need(im is not None and [im.findtext(k) for k in ('ARCH','VERSION/BUILD')]==['5','15035'], 'Wrong PE index/arch/build')
    sdk=base['SDK'];need(sha(sdk)==base['SDK_SHA'],'Wrong offline SDK');include=base['verified_sdk'](sdk)
    clang,link=base['CLANG'],base['LINK'];flags=base['FLAGS'];ldflags=base['LINKFLAGS']
    names={p.lower() for p in wim('dir',BOOT,INDEX,'--path=/Windows/System32',stdout=PIPE).stdout.decode().splitlines()}
    probes='wlanapi.dll wlansvc.dll wlanext.exe drivers/nwifi.sys drivers/sdbus.sys drivers/sdport.sys drivers/ndis.sys drivers/tcpip.sys'.split()
    inventory={n:'/windows/system32/'+n in names for n in probes}
    with tempfile.TemporaryDirectory(prefix='mocha-wifi-details-',dir='/dev/shm') as tmpname:
        tmp=Path(tmpname); dlls=tmp/'providers';dlls.mkdir(); providers=PEProviders(dlls)
        libs=[]
        for dll in STATIC:
            exports=sorted(n for n in providers.exports(dll) if not n.startswith('#'));stem=dll[:-4]
            (tmp/(stem+'.def')).write_text('LIBRARY '+dll+'\nEXPORTS\n'+'\n'.join(exports)+'\n')
            lib=tmp/(stem+'.lib');run([link,'/lib','/machine:arm','/def:'+stem+'.def','/out:'+str(lib)],cwd=tmp);libs.append(lib)
        images=[]
        for attempt in ('A','B'):
            work=tmp/attempt;work.mkdir();objs=[]
            for src in SOURCES:
                obj=src+'.obj';run([clang,*flags,'-isystem',include,'-c',HERE/src,'-o',obj],cwd=work);objs.append(obj)
            run([link,*ldflags,'/map:link.map','/out:'+NAME,*objs,*libs],cwd=work);images.append(work/NAME)
        image=images[0];digest=sha(image);need(digest==sha(images[1]),'Rebuild differs')
        with pefile.PE(str(image)) as pe:
            opt=pe.OPTIONAL_HEADER
            need((pe.FILE_HEADER.Machine,opt.Magic,opt.AddressOfEntryPoint & 1,opt.Subsystem,pe.FILE_HEADER.TimeDateStamp)==(0x1c4,0x10b,1,3,0),'Not deterministic ARMNT CUI Thumb PE32')
            imports={d.dll.decode().lower(): [i.name.decode() for i in d.imports] for d in pe.DIRECTORY_ENTRY_IMPORT}
            need(not set(imports)-set(STATIC) and 'wlanapi.dll' not in imports,'Unexpected PE static import')
            resolved={d:{n:providers.resolve(d,n) for n in fns} for d,fns in imports.items()}
            linkmap=(image.parent/'link.map').read_text()
            symbols={}
            for fn in ('mainCRTStartup','board','transfer','radio','peer_pair','echo_evidence'):
                m=re.search(r'^\s*[0-9a-f]+:[0-9a-f]+\s+'+re.escape(fn)+r'\s+([0-9a-f]+)\s',linkmap,re.I|re.M)
                need(m,'Missing symbol '+fn); symbols[fn]=hex((int(m[1],16)&~1)-opt.ImageBase)
            need(not any(opt.DATA_DIRECTORY[d].Size for d in (0,4,9,13)),'Unexpected signature, TLS or delay import')
            entry=hex(opt.AddressOfEntryPoint)
        dynamic=re.findall(r'X\((Wlan\w+)\)',(HERE/'radio.c').read_text())
        for n in dynamic:need(n.encode()+b'\x00' in image.read_bytes(),'Missing dynamic symbol in EXE')
        report=dict(file=NAME,bytes=image.stat().st_size,sha256=digest,reproducible_builds=2,
                    target='ARMNT 0x01c4 PE32 Windows CUI',entry_rva=entry,
                    image={'wim':'sources/boot.wim','index':int(INDEX),'sha256':EXPECTED,'windows_build':15035},
                    target_files=inventory,static_imports=imports,import_resolutions=resolved,
                    providers={n:sha(p) for n,p in providers.files.items()},optional_wlan_api=dynamic,
                    optional_pnp={'SetupDiGetDevicePropertyW':providers.resolve('setupapi.dll','SetupDiGetDevicePropertyW')},
                    sources={s:sha(HERE/s) for s in (*SOURCES,'check.h','pnp.h','build.py')},
                    sdk_sha256=sha(sdk),compiler=run([clang,'--version'],stdout=PIPE,text=True).stdout.splitlines()[0],
                    symbol_rvas=symbols,hardware_tested=False)
        shutil.copy2(image,HERE/NAME)
        (HERE/'build.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
        print(f'{NAME} {report["bytes"]} bytes; SHA256={digest}; 2 builds. No VM/hardware test.')
if __name__=='__main__':
    build()
