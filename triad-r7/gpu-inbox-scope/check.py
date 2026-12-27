#!/usr/bin/env python3
"""Read only the pinned desktop install.wim; verify public ARM32 WDK table layouts, never call a driver."""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
from xml.etree import ElementTree as ET

sys.dont_write_bytecode = True
import capstone
import pefile

ROOT = Path(__file__).resolve().parents[2]
MEDIA = runpy.run_path(str(ROOT / 'gpu-r6/board/audit_media.py'))
WIM = MEDIA['MEDIA']['enterprise']
WIM_SHA = '527e6fa915058247ff3e3bf886dc74fff1132044e574a92fcf5b7463fca5b178'
REPO = '/Windows/System32/DriverStore/FileRepository/'
PKGS = {'basicdisplay':'basicdisplay.inf_arm_863d48108a7c3f9f',
        'basicrender':'basicrender.inf_arm_c247843a1e399bd0', 'display':'display.inf_arm_c361d25f52441b37'}
PINS = {'basicdisplay.inf':'e5e139b05e1a013e9bc5a741b74e96d45d893c5703e195443cac76761167a4f1',
        'basicrender.inf':'72bb38ca70bbe9dc296ef71c2d08b41e6a52b1a381b445abbfa3a3c2df132a31',
        'display.inf':'590a1da8734e3816f4678220cac36c32569fe714fbd57ef722c8077051fe7166',
        'BasicDisplay.sys':'3c8fe4fe2e2cddb61b1e272744b8d8a7020aa241c0c2632930283eec200e3711',
        'BasicRender.sys':'390cf392bf448d5b396cb28363538c191d02c9f825b11e01e683a25571c56ee8',
        'dxgkrnl.sys':'26cee683a97911b07ba46e9026847930a5a6f7a59c0b52358654d7936b327538'}
KIT = ROOT / '.deps/wdk-rs5/Include/10.0.17763.0'
HEADERS = {'km/dispmprt.h':'4c079b5cfc72de822b0f01c47c15c1e1e8f06885bb894dda36b79e4b588fef0f',
           'shared/d3dukmdt.h':'ca46980ca4b3540be169aac223674f8358b8438705200fc6ed768190bfd2007d',
           'shared/d3dkmddi.h':'341f4740cfcce053bf5adb57efd15651dd8e40362839855f046cff81bb1b7708'}
DOD, FULL = 'KMDDOD_INITIALIZATION_DATA', 'DRIVER_INITIALIZATION_DATA'
LAYOUT = {DOD: (0xa8, {'DxgkDdiQueryAdapterInfo':0x44, 'DxgkDdiPresentDisplayOnly':0x80,
                       'DxgkDdiSystemDisplayEnable':0x88, 'DxgkDdiSystemDisplayWrite':0x8c}),
          FULL: (0x204, {'DxgkDdiQueryAdapterInfo':0x44,'DxgkDdiPatch':0x64,'DxgkDdiSubmitCommand':0x68,
                         'DxgkDdiPreemptCommand':0x6c,'DxgkDdiBuildPagingBuffer':0x70,'DxgkDdiSubmitCommandVirtual':0x168})}


def need(condition, description):
    if not condition:
        raise ValueError(description)


def public_layout():
    """Syntax only; no COFF, linked image, test harness, or target execution."""
    for name, pin in HEADERS.items():
        need(MEDIA['sha'](KIT/name) == pin, 'public reference header hash: '+name)
    checks = ['sizeof(void*) == 4', 'DXGKDDI_INTERFACE_VERSION_WDDM2_2 == 0x700a']
    for typ, (size, fields) in LAYOUT.items():
        checks.extend([f'sizeof({typ}) == {size}', f'__builtin_offsetof({typ}, Version) == 0'])
        checks.extend(f'__builtin_offsetof({typ}, {name}) == {off}' for name, off in fields.items())
    src = '#include <ntddk.h>\n#include <dispmprt.h>\n'+''.join(f'_Static_assert({c}, "layout");\n' for c in checks)
    includes = [KIT/'km', KIT/'shared', KIT/'km/crt', KIT.parents[1]/'VC/14.15.26726/include']
    llvm = ROOT/'desktop/.build/tools/usr'
    roots = [{'type':'directory', 'name':str(p), 'contents':[{'type':'file','name':f.name,'external-contents':str(f)}
              for f in sorted(p.iterdir()) if f.is_file()]} for p in includes]
    with os.fdopen(os.memfd_create('wdk-inbox-layout'), 'w+') as overlay:
        json.dump({'version':0,'case-sensitive':False,'roots':roots},overlay); overlay.seek(0)
        cmd = [llvm/'bin/clang-18', '--target=thumbv7-pc-windows-msvc','-std=c11','-fms-extensions',
               '-fms-compatibility-version=19.15','-D_ARM_=1','-D_KERNEL_MODE=1','-D_WIN32_WINNT=0x0A00',
               '-DNTDDI_VERSION=0x0A000003','-DDXGKDDI_INTERFACE_VERSION=0x700a','-Wno-everything',
               '-ivfsoverlay',f'/proc/self/fd/{overlay.fileno()}', *[a for d in includes for a in ('-isystem',str(d))],
               '-fsyntax-only','-x','c','-']
        subprocess.run(cmd,input=src,text=True,check=True,pass_fds=(overlay.fileno(),),env=dict(os.environ,
                       LD_LIBRARY_PATH=f'{llvm}/lib/x86_64-linux-gnu:{llvm}/lib/llvm-18/lib'))


def extract(path):
    data = MEDIA['wim']('extract', WIM, '1', path, '--to-stdout')
    digest = hashlib.sha256(data).hexdigest()
    need(digest == PINS[Path(path).name], 'WIM member hash mismatch: '+path)
    return data, {'path':path,'bytes':len(data),'sha256':digest}


def inf(name):
    path = REPO+PKGS[name]+'/'+name+'.inf'; data, report = extract(path)
    installed, _ = extract('/Windows/INF/'+name+'.inf'); need(installed == data, 'INF projection: '+name)
    # Preserve repeated model keys (display.inf uses the same description for five compatible IDs).
    section = ''; sections = {}
    for line in MEDIA['text_inf'](data).splitlines():
        line = line.partition(';')[0].strip()
        if line.startswith('['):
            section = line[1:-1].casefold(); sections[section] = []
        elif '=' in line:
            k, _, v = line.partition('='); sections[section].append((k.strip().casefold(),v.strip()))
    base, arch = (s.strip() for s in sections['manufacturer'][0][1].split(',')); need(arch == 'NTarm',name+' arch')
    models = [v.split(',') for _,v in sections[(base+'.'+arch).casefold()]]
    configs = {m[0].strip() for m in models}; need(len(configs)==1, name+' configs'); config = configs.pop()
    version = dict(sections['version']); services = dict(sections[config.casefold()+'.services'])
    report.update(setup_class=version['class'], driverver=version['driverver'], models=[m[1].strip() for m in models],
                  install=config, service_directives=services)
    if 'addservice' in services:
        service, flags, install, *_ = (x.strip() for x in services['addservice'].split(','))
        need(int(flags,0)==2 and len(models)==1, 'associated root fallback'); svc = dict(sections[install.casefold()]);
        need((svc['servicetype'],svc['starttype'],svc['loadordergroup'])==('1','1','Video'),name+' kernel service')
        report['associated_service'] = service; report['service_binary'] = svc['servicebinary']
    else:
        need(services=={'include':'basicdisplay.inf','needs':'MSBDD_Fallback.Services'}, 'display service inheritance')
    return report


def entry_table(pe, dod):
    # Pinned success-path windows: stop AT the local registration call; never follow the callee.
    entry = pe.OPTIONAL_HEADER.AddressOfEntryPoint & ~1; base = pe.OPTIONAL_HEADER.ImageBase
    body, begin, call, reg, bias, typ = ((0xc000,0xc04c,0xc0c8,'sp',0x28,DOD) if dod else
                                         (0x1910,0x1940,0x1a44,'r6',0,FULL))
    md = capstone.Cs(capstone.CS_ARCH_ARM,capstone.CS_MODE_THUMB)
    def decode(at, n): return list(md.disasm(pe.get_data(at,n),at))
    thunk = next(i for i in decode(entry,32) if i.mnemonic=='b.w')
    need(thunk.op_str==f'#{body:#x}', 'entry wrapper target')
    clear = decode(0xc042 if dod else 0x1934, 10 if dod else 12)
    signature = [(i.mnemonic,i.op_str) for i in clear]
    expected = ([('add','r0, sp, #0x2c'),('movs','r2, #0xa4'),('movs','r1, #0'),('bl','#0x1984')] if dod else
                [('mov.w','r2, #0x204'),('movs','r1, #0'),('mov','r0, r6'),('bl','#0x18a4')])
    need(signature == expected,'table extent just before version and slot stores')
    stores = {}; value = None; arg3 = ('add','r2, sp, #0x28') if dod else ('mov','r2, r6'); got_arg3 = False
    instructions = decode(begin,call+4-begin)
    need(instructions[-1].address == call and instructions[-1].mnemonic=='bl','table passed to local call')
    for i in instructions[:-1]:
        op = i.op_str; pair = (i.mnemonic,op)
        if pair==('movw','r3, #0x700a'):
            value = 0x700a
        elif i.mnemonic=='ldr' and (m:=re.fullmatch(r'r3, \[pc, #(0x[0-9a-f]+)\]',op)):
            value = pe.get_dword_at_rva(((i.address+4)&~3)+int(m[1],0))
        elif i.mnemonic in ('str','str.w') and (m:=re.fullmatch(r'r3, \['+reg+r'(?:, #(0x[0-9a-f]+|[0-9]+))?\]',op)):
            off = int(m[1] or '0',0)-bias
            need(value is not None and off not in stores and 0<=off<LAYOUT[typ][0] and not off%4,'unique table field')
            stores[off] = value; value = None
        elif pair==arg3: got_arg3 = True
        else: need(pair in (('mov','r0, r6'),('mov','r1, r5'),('mov','r0, r5'),('mov','r1, r4')),'unexpected instruction: '+str(pair))
    need(got_arg3 and stores.pop(0)==0x700a, 'versioned table as third argument')
    targets = {}
    for name, off in LAYOUT[typ][1].items():
        ptr = stores[off]; rva = (ptr&~1)-base; sec = pe.get_section_by_rva(rva)
        need(ptr&1 and sec is not None and sec.Characteristics&0x20000000,'expected executable Thumb pointer: '+name)
        targets[name] = {'offset':hex(off),'target_code_rva':hex(rva)}
    if not dod: need(stores[0x68] != stores[0x168], 'expected distinct submit callbacks')
    return {'pe_entry_code_rva':hex(entry),'driver_body_rva':hex(body),'callsite_rva':hex(call),'shape':typ,
            'bytes':LAYOUT[typ][0],'version':'0x700a','public_version_constant':'DXGKDDI_INTERFACE_VERSION_WDDM2_2',
            'explicit_callback_stores':len(stores),'checked_fields':targets}


def binary(name):
    data, row = extract('/Windows/System32/drivers/'+name+'.sys'); pe = pefile.PE(data=data)
    need((pe.FILE_HEADER.Machine,pe.OPTIONAL_HEADER.Magic,pe.OPTIONAL_HEADER.Subsystem)==(0x1c4,0x10b,1),'ARMNT native PE32')
    imports = {d.dll.decode().lower():len(d.imports) for d in pe.DIRECTORY_ENTRY_IMPORT}
    ex = getattr(pe, 'DIRECTORY_ENTRY_EXPORT', None); syms = ex.symbols if ex else []
    delay = pe.OPTIONAL_HEADER.DATA_DIRECTORY[13]; need(not (delay.Size or delay.VirtualAddress),'unexpected delay imports')
    labels = {x.group()[::2].decode('ascii') for x in re.finditer(rb'(?:[ -~]\x00){4,}',data)}
    wanted = {'DdiSubmitCommand','DdiSubmitCommandVirtual','DdiPresentDisplayOnly','WarpOverrideWDDMVersion'}
    row.update(ordinary_import_counts=imports, delay_imports=False, named_exports=sum(s.name is not None for s in syms),
               exact_printable_utf16le_labels=sorted(labels & wanted))
    if name=='dxgkrnl':
        need(ex.struct.NumberOfFunctions==len(syms)==36 and all(s.name and s.address and not s.forwarder for s in syms),'export count')
        names = {s.name.decode() for s in syms}
        need('DxgCoreInterface' in names and not {'DxgkInitialize','DxgkInitializeDisplayOnlyDriver'} & names,'named initializers')
        need({'DdiSubmitCommand','DdiSubmitCommandVirtual'}<=labels,'both submit labels')
        row['named_public_initializers'] = []; row['named_DxgCoreInterface'] = True
    else:
        store, _ = extract(REPO+PKGS[name.lower()]+'/'+name+'.sys'); need(store==data,'driver store projection')
        need(not syms and 'dxgkrnl.sys' not in imports,'miniport named exports or direct core import')
        row['entry_table'] = entry_table(pe,name=='BasicDisplay')
    return row


def main():
    need(MEDIA['sha'](WIM)==WIM_SHA,'not the stock Enterprise desktop WIM')
    image, = ET.fromstring(MEDIA['wim']('info',WIM,'--xml')).findall('IMAGE')
    name = image.findtext('NAME'); need((image.get('INDEX'),image.findtext('WINDOWS/ARCH'),image.findtext('WINDOWS/VERSION/BUILD'),name)==
                                      ('1','5','15035','Windows 10 Enterprise VL Insider Preview'),'unexpected desktop index')
    public_layout()
    result = {'scope':'Desktop WIM only, not the 5 Dec RAM image. Static entry construction, not successful registration, queried caps, a selected submission, trust, PnP binding or hardware rendering.',
              'wim':{'path':str(WIM.relative_to(ROOT)),'bytes':WIM.stat().st_size,'sha256':WIM_SHA,'index':1,'name':name,'arch':5,'build':15035},
              'public_layout_reference':{'kit':'10.0.17763.0 (later reference, not a 15035 kit)','header_sha256':HEADERS},
              'infs':{n:inf(n) for n in PKGS}, 'pes':{n:binary(n) for n in ('BasicDisplay','BasicRender','dxgkrnl')}}
    print(json.dumps(result,indent=2))


if __name__=='__main__': main()
