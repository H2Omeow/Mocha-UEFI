#!/usr/bin/python3
"""Rebuild the photographed 15035 launcher, then interpose bounded audio ETW in its normal boot."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRI = HERE.parent
ROOT = TRI.parent
IMG = ROOT/'build/windows-triad-r7/ram-passive-cpu-mp-channel-1/mocha-triad-passive-cpu-mp-channel-1.img'
AUDIT = ROOT/'build/windows-triad-r7/ram-passive-audio-channel-1/verification.json'
MEDIA = TRI/'audio-channel-field/build.py'
FIELD = TRI/'audio-channel-backend/audit.py'
PINS = {MEDIA:'65b0d64939a1878466de16690e2e14146347523f6f8c033b871607b2a355652c',
        FIELD:'c25122326ccd4653b5bc800b1bddcc804ec0ee3d2104c35fe4d07c7a58c86263',
        AUDIT:'a909d61af26f6d7542b4df78ec7f02614e49580e38caa40d1783d9d5ee2574f6'}
TARGET = ['--target=armv7-pc-windows-msvc','-mthumb','-mcpu=cortex-a15']
FLAGS = ['-Os','-ffreestanding','-fno-builtin','-fno-stack-protector','-mno-stack-arg-probe',
         '-ffunction-sections','-Wall','-Wextra','-Werror']
WIM_SHA = '7b0ca63fdc05a3a7f91bb403c755189a7085f9fd543aa84a05da69e5010241a9'
ETW_REQ = {'StartTraceW','EnableTraceEx2','ControlTraceW','OpenTraceW','ProcessTrace','CloseTrace'}

def need(ok, message):
    if not ok: raise ValueError(message)

def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()

def once(s,old,new):
    need(s.count(old)==1,'ambiguous or changed hook: '+old); return s.replace(old,new)

def baseline(work):
    for path, pin in PINS.items(): need(sha(path)==pin,'changed source: '+path.name)
    spec = importlib.util.spec_from_file_location('frozen_field_packager',MEDIA)
    ch = importlib.util.module_from_spec(spec); spec.loader.exec_module(ch)
    witness = runpy.run_path(str(FIELD)); helpers=runpy.run_path(str(ROOT/'windows-desktop/touch-pe/media.py'))
    vol = witness['field_volume'](helpers)
    wim=work/'field.wim'; ch.image.copy_wim(vol,wim)
    need(sha(wim)==WIM_SHA and ch.media.wim_index(wim)==ch.p.INDEX, 'wrong WIM')
    inv=ch.media.ref.names(wim); proof=json.loads(AUDIT.read_bytes()); table=proof['runtime_pins']
    pins={n:r['sha256'] for n,r in table.items()}; groups={n:r['group'] for n,r in table.items()}
    app=work/ch.media.NAME; ch.r.members(wim,inv,SimpleNamespace(pins=pins),app)
    original=ch.media.ref.file_in(wim,inv,ch.media.NAME+'/'+ch.MENU)
    providers=ch.media.WinREProviders(work/'providers',wim,inv)
    stage=work/'menu-stage'; compile_base=ch.overlay.frozen.loader(stage,ch.media)
    source=ch.overlay.add_reader(stage/'triad-r7/media')/'triad.c'
    exe=compile_base(work,app,groups,providers,**ch.v.OPTIONS)
    need(original==exe.read_bytes() and sha(exe)==proof['programs'][ch.MENU]['sha256'],'current WIM launcher not reproduced')
    need(ch.cpu.pin_table(original,pins,groups)==table,'base executable pin table')
    orig_audit=ch.p.audit_console(exe,providers); need(orig_audit==proof['programs'][ch.MENU],'base imports or build differ')
    print('Field launcher reproduced:',sha(exe),flush=True)
    return ch,source,providers,pins,groups,orig_audit

def hook(text):
    begin=' native("WPEINIT",'
    finish='both("A driver exit is not device binding, GPU rendering or audible output.'
    decl='void mainCRTStartup(void)'
    text=once(text,decl,'void ml_begin(void);\nvoid ml_finish(void);\nvoid ml_line(const char *s){both(s);}\n'+decl)
    text=once(text,begin,' ml_begin();\n'+begin)
    text=once(text,finish,'ml_finish();\n '+finish)
    required=['void mainCRTStartup(void){if(!safe_pe()', 'if(!group(12,1))',' ml_begin();',begin,
              ' driver("AUDIO",','native("AudioEndpointBuilder",','native("Audiosrv",','ml_finish();\n ',finish]
    offsets=[text.index(s) for s in required]; need(offsets==sorted(offsets),'capture must enclose original board load')
    return text

def build(work,mon,obj_sha):
    ch,source,providers,pins,groups,original=baseline(work)
    if not mon: return None
    need(mon.resolve(strict=True)==mon and sha(mon)==obj_sha and mon.read_bytes()[:2]==bytes.fromhex('c401'), 'wrong recorder object')
    baseline_source=source.read_text(); source.write_text(hook(baseline_source))
    cc,ld=ch.cpu.compute.CLANG,ch.cpu.compute.LINK; obj=work/'triad_live.obj'; exe=work/'TRIAD.EXE'
    subprocess.run([cc,*TARGET,*FLAGS,'-I',work,'-c',source,'-o',obj],check=True)
    libs=[work/(n+'.lib') for n in ('kernel32','advapi32','crypt32','user32')]
    mapfile=work/'live.map'
    subprocess.run([ld,'/machine:arm','/nodefaultlib','/entry:mainCRTStartup','/subsystem:console,6.02',
                    '/dynamicbase','/nxcompat','/timestamp:0','/opt:ref','/map:'+str(mapfile),'/out:'+str(exe),obj,mon,*libs],check=True)
    audit=ch.p.audit_console(exe,providers); added=ch.r.symbol_set(audit['imports'])-ch.r.symbol_set(original['imports'])
    need(ch.r.symbol_set(original['imports'])<=ch.r.symbol_set(audit['imports']),'original imports lost')
    need(all(('advapi32.dll',name) in added for name in ETW_REQ),'missing core ETW imports')
    table=ch.cpu.pin_table(exe.read_bytes(),pins,groups)
    need(all((table[n]['sha256'],table[n]['group'])==(pins[n],groups[n]) for n in table),'changed field payload pins')
    from capstone import Cs,CS_ARCH_ARM,CS_MODE_THUMB
    import re
    with ch.media.pefile.PE(str(exe)) as pe:
        base=pe.OPTIONAL_HEADER.ImageBase; image=pe.get_memory_mapped_image()
        def rva(name):
            m=re.findall(r'^\s*[0-9a-fA-F]{4}:[0-9a-fA-F]{8}\s+'+re.escape(name)+r'\s+([a-fA-F0-9]{8,16})\s',mapfile.read_text(),re.M)
            need(len(m)==1,'missing unique linked symbol '+name); return (int(m[0],16)-base)&~1
        symbols={n:rva(n) for n in ('mainCRTStartup','ml_begin','ml_finish')}; main=symbols['mainCRTStartup']
        need((pe.OPTIONAL_HEADER.AddressOfEntryPoint & ~1) == main,'unexpected PE entry point')
        # ARMNT freestanding code need not have unwind entries. Use the compiler's
        # function-section relocations, then verify each patched instruction in the PE.
        from call_sites import entry_calls
        from capstone.arm import ARM_OP_IMM
        decoder=Cs(CS_ARCH_ARM,CS_MODE_THUMB); decoder.detail=True
        resolved=[]
        for name,offset in entry_calls(obj.read_bytes()):
            pc=main+offset
            section=pe.get_section_by_rva(pc)
            need(section is not None and section.Characteristics & 0x20000000 and
                 pe.get_section_by_rva(pc+3)==section, 'call outside executable code')
            ins=list(decoder.disasm(image[pc:pc+4],pc))
            need(len(ins)==1 and ins[0].size==4 and ins[0].mnemonic=='bl' and
                 len(ins[0].operands)==1 and ins[0].operands[0].type==ARM_OP_IMM and
                 ins[0].operands[0].imm==symbols[name], 'linked call target mismatch: '+name)
            resolved.append((name,hex(pc)))
    return (exe.read_bytes(),dict(schema='mocha-live-speaker-launcher/1',old_sha256=original['sha256'],new_sha256=sha(exe),
            original_wim_sha256=WIM_SHA,recorder_coff_sha256=obj_sha,original_pin_count=len(table),
            staged_launcher_sha256=sha(source),source_sha256=sha(Path(__file__).resolve()),imports_added=sorted([list(x) for x in added]),
            symbols={n:hex(a) for n,a in symbols.items()},main_calls=resolved,windows_ran=False))

def main():
    ap=argparse.ArgumentParser(description=__doc__); ap.add_argument('--check-base',action='store_true')
    ap.add_argument('--object',type=Path); ap.add_argument('--object-sha256'); ap.add_argument('--output',type=Path); args=ap.parse_args()
    need((args.check_base and not(args.object or args.object_sha256 or args.output)) or
         (not args.check_base and args.object and args.object_sha256 and args.output),'select --check-base or a pinned COFF object and fresh --output')
    with TemporaryDirectory(prefix='mocha-live-launcher-') as tmp:
        result=build(Path(tmp),args.object.absolute() if args.object else None,args.object_sha256)
    if result:
        data,receipt=result; dest=args.output.absolute(); dest.mkdir(exist_ok=False)
        (dest/'TRIAD.EXE').write_bytes(data); (dest/'launcher.json').write_text(json.dumps(receipt,sort_keys=True,indent=2)+'\n'); print(receipt['new_sha256'])

if __name__=='__main__': main()
