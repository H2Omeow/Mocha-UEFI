#!/usr/bin/python3 -B
"""Build a separate CPU0 identity RAM image or verify it by reading both published images. Host only."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
T = HERE.parent
ROOT = T.parent
B = ROOT/'build/windows-triad-r7'
OLD = B/'ram-passive-cpu-identity-1/mocha-triad-passive-cpu-identity-1.img'
OUT = B/'ram-passive-cpu-identity-console-1'
NAME = 'mocha-triad-passive-cpu-identity-console-1.img'
CPU = 'MochaCompute.exe'
OLD_PIN = 'e461ff4c21f1511ce3088e401d74f9f761c14a58c792fc20d2f227d79b1219c3'
OLD_PROOF = '3a2d76878fe18b924a3de8a0ae7a64ff4386c1d284720fa25846406f63675390'
V2_PROOF = '6cdd8b293a6c791277bfa11a4324591198013072f7b28e6d5007302324909672'
OLD_CPU = 'ac779bf1893ae88cd05f648a7386c276ce006e12220e94fb38a4c89e33f46687'
OLD_MENU = '8ea27c65155b4517de37223b5f7db3f7ea9b431d7b57208c0b75cc78175810b0'
CPU_SOURCE = '6c574ffa4a56caf1a16aedb06a8ee15c113483d75ee37b83b88ca550393d4ab5'
NEW_CPU = '39af2b1162b5c6f3e272338210de8d7ec304b55402118152b9f29d5b9b057a4d'
NEW_MENU = 'ea51da8b29fc1d51cea628dbe249a33ad385c49c1132ffd6693fc75507192db7'
READER_PROOF = '82578645cd821ba4042a88839eebd2256a37e341f97af315871b125b06605986'


def load(path, pin, name):
    if path.resolve(strict=True) != path or hashlib.sha256(path.read_bytes()).hexdigest() != pin:
        raise ValueError('Changed helper: '+str(path))
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


v = load(T/'audio-host-path-console/build.py', '1820ef030774923fb24327d6003cdfb11991ada3968fbe9bbd163dc09e70a592', 'frozen_console')
p, r, media, image, checks = v.p, v.r, v.media, v.image, v.checks
need, sha, digest = v.require, v.sha, v.digest
compute = load(ROOT/'cpu-gpu-check/build.py', '3c2a62623dae8ea1d855583886ecbeefe11c8d10c6ca310f362b96c6537b571a', 'identity_compute')
meta = load(T/'audio-host-path-field/metadata.py', 'eb44a9892b19a586a3f08d778522240004dcf158f73d641dedf28f43e3296c75', 'identity_metadata')
MENU = v.MENU
KEYS = {'/'+(media.NAME+'/'+n).lower() for n in (MENU, CPU)}


def source(work):
    fw = r.pinned_json(OLD.parent/'verification.json', OLD_PROOF)
    vp = r.pinned_json(B/'ram-passive-audio-host-path-2/verification.json', V2_PROOF)
    pack = fw['packing']
    need(fw['format']=='mocha-passive-cpu-identity-v1' and not fw['hardware_run'] and
         fw['acpi_matches_linked_control'] and len(fw['inventory'])==23 and len(fw['acpi'])==4 and
         pack['image_sha256']==OLD_PIN and pack['image']==OLD.name and pack['ram_disk_byte_identical'] and
         (pack['source_sha256'],pack['disk_sha256'])==(vp['sha256'],vp['gpt_sha256']) and
         (vp['programs'][MENU]['sha256'],vp['wim_delta']['unchanged_payload_sha256'][CPU])==(OLD_MENU,OLD_CPU), 'Wrong source receipts')
    offset, size, total = pack['candidate_disk_offset'], pack['disk_bytes'], pack['image_bytes']
    need((offset,size,total)==(968704,268435456,269516800), 'Wrong CPU identity RAM layout')
    with image.regular(OLD).open('rb') as f:
        first = f.read(offset); f.seek(offset+size); last = f.read()
    layout = dict(disk_offset=offset,disk_bytes=size,image_bytes=total,suffix_offset=offset+size,
                  suffix_bytes=total-offset-size,prefix_sha256=digest(first),suffix_sha256=digest(last))
    src = r.unpack(OLD,layout,work)
    need(src.sha256==OLD_PIN and src.disk_sha256==pack['disk_sha256'], 'Unrecognized complete CPU identity image')
    src.vol = media.volume(src.disk)
    src.tree,src.fat = v.fat(src.vol)
    need((media.check_disk(src.disk),media.boot_chain(src.vol),src.tree,src.fat)==
         (vp['gpt'],vp['boot_chain'],vp['fat_tree'],vp['non_wim_fat_sha256']), 'Unexpected source GPT/FAT/boot chain')
    src.wim = work/'source.wim'
    image.copy_wim(src.vol,src.wim)
    need(sha(src.wim)==vp['wim_sha256'] and media.wim_index(src.wim)==vp['index']==p.INDEX, 'Wrong source WIM')
    media.run('wimlib-imagex','verify',src.wim)
    src.inventory = media.ref.names(src.wim)
    src.pins = vp['wim_delta']['unchanged_payload_sha256']; src.names = vp['runtime_groups']
    need(set(src.pins)==set(src.names) and len(src.pins)==18 and src.names[CPU]==20, 'Wrong pin roster')
    src.layout,src.fw,src.proof = layout,fw,vp
    src.policy = v.policy(src.wim,src.inventory,work)
    need(src.policy==vp['offline_policy'] and src.policy['system']['values']=={'NoAutoMount':1,'SanPolicy':3}, 'Source policy differs')
    return src


def pin_table(raw,pins,groups):
    """Dereference compiled path/hash/group rows; require the full original ordered table."""
    out = {}
    with media.pefile.PE(data=raw,fast_load=True) as pe:
        sec, = (s for s in pe.sections if s.Name.rstrip(bytes(1))==b'.rdata')
        need(not sec.Characteristics & 0x80000000,'Writable menu pin table')
        base = pe.OPTIONAL_HEADER.ImageBase+sec.VirtualAddress
        data = sec.get_data()
        for name in sorted(pins):
            path = ('X:/'+media.NAME+'/'+name).replace('/',chr(92)).encode('utf-16le')+bytes(2)
            hashed = pins[name].encode('ascii')+bytes(1)
            candidates = [i for i in range(0,len(data)-11,4) if struct.unpack_from('<I',data,i+8)[0]==groups[name]]
            hits=[]
            for i in candidates:
                x,y = struct.unpack_from('<II',data,i)
                if x>=base and y>=base and data.startswith(path,x-base) and data.startswith(hashed,y-base):
                    hits.append(i)
            need(len(hits)==1, 'Missing or ambiguous compiled pin '+name)
            out[name]=dict(rva=sec.VirtualAddress+hits[0],sha256=pins[name],group=groups[name])
    addrs=[row['rva'] for row in out.values()]
    need(addrs==list(range(addrs[0],addrs[0]+12*len(pins),12)), 'Noncontiguous pin table')
    return out


def menu_assembly(work, label, exe, pin):
    """Reassemble the explicit compiler output and bind it to the complete linked PE."""
    stage=work/('assembly-'+label); stage.mkdir()
    asm,obj,linked=stage/'triad.s',stage/'triad.obj',stage/MENU
    target=['--target=armv7-pc-windows-msvc','-mthumb','-mcpu=cortex-a15']
    flags=['-Os','-ffreestanding','-fno-builtin','-fno-stack-protector','-mno-stack-arg-probe','-ffunction-sections','-Wall','-Wextra','-Werror']
    source=work/'menu-stage/triad-r7/media/triad.c'
    subprocess.run([compute.CLANG,*target,*flags,'-I',work,'-S',source,'-o',asm],check=True)
    # LLVM 18's ARM COFF printer emits '.code16'; its assembler parses '.code 16'.
    # Keep raw compiler output for comparison and alter only complete mode directives.
    adapted,count=re.subn(rb'(?m)^(\s*\.code)16(?=[ \t]*(?:@|$))',rb'\g<1> 16',asm.read_bytes())
    need(count>0,'No Thumb directives in menu assembly')
    assembly_input=stage/'assembler-input.s'; assembly_input.write_bytes(adapted)
    subprocess.run([compute.CLANG,*target,'-mfpu=neon-vfpv4','-c',assembly_input,'-o',obj],check=True)
    libs=[work/(name+'.lib') for name in ('kernel32','advapi32','crypt32','user32')]
    subprocess.run([compute.LINK,'/machine:arm','/nodefaultlib','/entry:mainCRTStartup','/subsystem:console,6.02',
                    '/dynamicbase','/nxcompat','/timestamp:0','/opt:ref','/out:'+str(linked),obj,*libs],check=True)
    need(linked.read_bytes()==exe.read_bytes(), 'Assembly relink does not reproduce '+label+' menu')
    text=asm.read_bytes(); data=pin.encode(); literal=b'.asciz\t"'+data+b'"'
    labels=re.findall(rb'^((?:"\?\?_C@_0EB@[A-P]{8}@)'+data[:32]+rb'@"):\n\t'+re.escape(literal)+rb'$',text,re.M)
    need(len(labels)==1 and text.count(labels[0])==5 and text.count(data)==1,'Unexpected CPU string references in '+label+' assembly')
    normalized=text.replace(labels[0],b'"CPU_PIN_SYMBOL"').replace(literal,b'.asciz\t"CPU_PIN_VALUE"')
    return (work/'pins.h').read_bytes(), normalized, dict(assembly_sha256=digest(text),relinked_sha256=sha(linked),
                                                         sha256_symbol=labels[0].decode('ascii'),symbol_uses=5,thumb_directives=count)


def programs(src,work):
    work.mkdir(); app = work/media.NAME
    r.members(src.wim,src.inventory,src,app)
    providers=media.WinREProviders(work/'providers',src.wim,src.inventory)
    old_bytes=media.ref.file_in(src.wim,src.inventory,media.NAME+'/'+MENU)
    old_cpu=p.audit_console(app/CPU,providers)
    need(sha(T/'audio-host-path-console/menu.h')==src.proof['package_source_sha256']['menu.h'], 'Unreviewed menu source')
    overlay=load(T/'audio-host-path-console/overlay.py','2b8be0c1fa118ba8bd95b895f0edeac44435fc5f6a569d0a9dc34fbe910a3460','identity_menu')
    compile_menu=overlay.loader(work/'menu-stage',media)
    old=compile_menu(work,app,src.names,providers,**v.OPTIONS)
    need(old.read_bytes()==old_bytes and sha(old)==OLD_MENU,'Old menu did not rebuild byte for byte')
    old_pins=pin_table(old_bytes,src.pins,src.names)
    old_header,old_asm,old_proof=menu_assembly(work,'control',old,OLD_CPU)
    need(sha(compute.HERE/'cpu.c')==CPU_SOURCE,'CPU identity reader source changed')
    new_dir=work/'new-reader'; build=compute.build(out=new_dir)
    frozen=json.loads((compute.OUT/'build.json').read_bytes()); old_sources=frozen['sources_sha256']; new_sources=build['sources_sha256']
    need(frozen['sha256']==old_cpu['sha256']==OLD_CPU and set(old_sources)==set(new_sources) and
         {k for k in new_sources if new_sources[k]!=old_sources[k]}=={'cpu.c'}, 'Non-CPU change in rebuilt reader')
    shutil.copyfile(new_dir/CPU,app/CPU)
    audited={CPU:p.audit_console(app/CPU,providers)}
    cpu=audited[CPU]; fixture=r.pinned_json(HERE/'reader-proof.json',READER_PROOF)
    need(cpu['sha256']==build['sha256']==NEW_CPU and fixture['clean_link_sha256']==[NEW_CPU,NEW_CPU], 'Wrong tested CPU tool')
    need(r.symbol_set(cpu['imports'])==r.symbol_set(old_cpu['imports'])|{('kernel32.dll','RegGetValueW')} and
         'RegGetValueW' not in old_cpu['imports']['kernel32.dll'], 'Wrong CPU reader import change')
    new=compile_menu(work,app,src.names,providers,**v.OPTIONS)
    audited[MENU]=p.audit_console(new,providers)
    # lld sorts COFF string COMDATs by label, so pointers and instructions using them can move.
    new_header,new_asm,new_proof=menu_assembly(work,'candidate',new,NEW_CPU)
    need(old_header.count(OLD_CPU.encode())==1 and old_header.replace(OLD_CPU.encode(),NEW_CPU.encode())==new_header and
         old_asm==new_asm and audited[MENU]['sha256']==NEW_MENU,'Change beyond the CPU pin in menu source/assembly')
    asm_proof=dict(control=old_proof,candidate=new_proof,normalized_assembly_sha256=digest(new_asm),
                   equality='entire compiler output after replacing just one string and its five COFF symbol uses; both outputs reassembled and relinked byte for byte')
    pins=src.pins|{CPU:cpu['sha256']}
    now=pin_table(new.read_bytes(),pins,src.names)
    need(all(now[n]|{'sha256':old_pins[n]['sha256']}==old_pins[n] for n in now), 'Pin schema/addresses changed')
    return SimpleNamespace(app=app,audited=audited,table=now,pins=pins,old_cpu=old_cpu,build=build,assembly=asm_proof)


def manifest_delta(src,wim,work,progs):
    before,bg=checks.details(src.wim); after,ag=checks.details(wim); keys=set(before); retained=sorted(keys-KEYS)
    need(len(keys)==src.proof['wim_delta']['entries_after'] and keys==set(after) and KEYS<=keys and
         all(before[k]==after[k] for k in retained) and all(before[k][:4]==after[k][:4] and before[k][4]!=after[k][4] for k in KEYS),
         'Unexpected WIM path, attribute, security or stream delta')
    links=checks.links(bg,keys)
    need(links==checks.links(ag,keys) and not any(KEYS.intersection(g) for g in links) and
         p.fingerprint(links)==src.proof['wim_delta']['hardlink_manifest_sha256'],'Changed hardlink groups')
    sd,brec=meta.records(src.wim,before); sd2,arec=meta.records(wim,after)
    need(sd==sd2 and sd==src.proof['wim_delta']['exact_metadata']['security_descriptor_table_sha256'] and
         all(brec[k]==arec[k] for k in retained),'Retained raw WIM metadata changed')
    for k in KEYS:
        a,b=arec[k],brec[k]; need(a[:40]==b[:40] and a[84:]==b[84:], 'Replacement changed more than FILETIMEs and data hash: '+k)
    a=p.file_bytes(src.wim,before,work); b=p.file_bytes(wim,after,work)
    need(len(a)==src.proof['wim_delta']['files_after'] and set(a)==set(b) and {k for k in b if b[k]!=a[k]}==KEYS, 'Unexpected decompressed file change')
    for n,report in progs.audited.items():
        need(b['/'+(media.NAME+'/'+n).lower()]==report['sha256'],'Readback stream hash: '+n)
    return dict(entries=len(keys),files=len(a),identical_files=len(a)-len(KEYS),added=[],removed=[],
                changed={k:{'before':a[k],'after':b[k]} for k in sorted(KEYS)},unchanged_raw_metadata=len(retained),
                retained_files_manifest=p.fingerprint([(k,b[k]) for k in sorted(set(b)-KEYS)]),
                sd_table_sha256=sd,hardlink_manifest_sha256=p.fingerprint(links),retained_hardlink_groups=len(links))


def inspect(path,src,progs,work,pin):
    final=r.unpack(path,src.layout,work)
    need(final.sha256==pin!=OLD_PIN and (src.prefix,src.suffix)==(final.prefix,final.suffix),'Firmware exterior or image pin changed')
    vol=media.volume(final.disk)
    need((media.check_disk(final.disk),checks.disk_edges(src.disk,final.disk),v.fat(vol),media.boot_chain(vol))==
         (src.proof['gpt'],src.proof['gpt_edges'],(src.tree,src.fat),src.proof['boot_chain']), 'GPT/non-ESP/EFI/BCD or FAT roster changed')
    wim=work/'packed.wim'; image.copy_wim(vol,wim); media.run('wimlib-imagex','verify',wim)
    need(media.wim_index(wim)==p.INDEX,'Unexpected boot WIM index')
    delta=manifest_delta(src,wim,work,progs)
    inv=media.ref.names(wim); policy=v.policy(wim,inv,work)
    need(policy==src.policy, 'Security, storage or startup changed')
    app=work/media.NAME; r.members(wim,inv,SimpleNamespace(pins=progs.pins),app)
    (app/MENU).write_bytes(media.ref.file_in(wim,inv,media.NAME+'/'+MENU))
    providers=media.WinREProviders(work/'providers',wim,inv)
    audits={n:p.audit_console(app/n,providers) for n in (CPU,MENU)}
    need(audits==progs.audited and pin_table((app/MENU).read_bytes(),progs.pins,src.names)==progs.table,'Packed programs or imports differ')
    packages=media.verify_packages(work,app)
    need(packages==src.proof['signed_packages'],'Touch/audio package signatures changed')
    return dict(format='mocha-passive-cpu-identity-console-v1',image=NAME,bytes=path.stat().st_size,sha256=pin,
                source_image=OLD.name,source_sha256=OLD_PIN,source_firmware_receipt_sha256=OLD_PROOF,cpu0_firmware_unchanged=True,
                layout=src.layout,base_disk_sha256=src.disk_sha256,disk_sha256=final.disk_sha256,wim_sha256=sha(wim),wim_index=p.INDEX,
                wim_delta=delta,boot_chain=src.proof['boot_chain'],policy=policy,signed_packages=packages,
                menu_source_delta='only SHA-256 literal of CPU group 20; linker reorders string data',menu_assembly=progs.assembly,
                reader_fixture_sha256=READER_PROOF,pin_table=progs.table,programs=audits,
                old_reader_sha256=OLD_CPU,old_menu_sha256=OLD_MENU,old_menu_clean_link_matched=True,
                reader_build=progs.build,packed_provider_sha256=v.provider_hashes(providers),source_build_sha256=sha(HERE/'build.py'),
                hardware_run=False,windows_registry_name=None,scheduled_physical_cores=None)


def publish(src,progs,work):
    disk,wim=work/'copy.gpt',work/'copy.wim'; shutil.copyfile(src.disk,disk); shutil.copyfile(src.wim,wim)
    command=''.join(f'add "{progs.app/n}" /{media.NAME}/{n}\n' for n in (CPU,MENU))
    media.run('wimlib-imagex','update',wim,'1','--rebuild','--threads=2',input=command.encode())
    media.run('mcopy','-o','-i',media.volume(disk),wim,'::/sources/boot.wim')
    with tempfile.TemporaryDirectory(dir=OUT.parent,prefix='.cpu-identity-console-') as temp:
        stage=Path(temp)/'verified'; stage.mkdir(); path=stage/NAME
        with path.open('xb') as out,disk.open('rb') as inside:
            out.write(src.prefix); shutil.copyfileobj(inside,out,length=4<<20); out.write(src.suffix)
        pin=sha(path); report=inspect(path,src,progs,work/'readback',pin)
        need((report['wim_sha256'],report['disk_sha256'])==(sha(wim),sha(disk)), 'Readback not identical to staged RAM GPT/WIM')
        image.save(stage/'verification.json',report)
        r.publish_new(stage,OUT)
    return report


def main():
    a=argparse.ArgumentParser(description=__doc__); m=a.add_mutually_exclusive_group(required=True)
    m.add_argument('--check-programs',action='store_true'); m.add_argument('--publish',action='store_true'); m.add_argument('--verify',metavar='IMAGE_SHA256')
    args=a.parse_args()
    if args.verify:
        need(re.fullmatch('[a-f0-9]{64}',args.verify),'Expected an independent SHA-256'); v.roster(OUT,NAME)
    elif args.publish:
        need(OUT.parent.resolve(strict=True)==OUT.parent and not os.path.lexists(OUT) and shutil.disk_usage(OUT.parent).free>=300<<20,'Refusing existing/redirected output or low space')
    scratch=Path('/var/tmp'); need(shutil.disk_usage(scratch).free>=4<<30,'Need 4 GiB scratch; no target volume')
    with tempfile.TemporaryDirectory(dir=scratch,prefix='mocha-cpu-id-console-') as tmp:
        work=Path(tmp); src=source(work/'base'); progs=programs(src,work/'programs')
        for n,audit in progs.audited.items(): print(n,audit['sha256'],flush=True)
        if args.check_programs: return
        if args.verify:
            report=inspect(OUT/NAME,src,progs,work/'readback',args.verify)
            need(report==image.load(OUT/'verification.json'), 'Published result does not reproduce')
        else: report=publish(src,progs,work)
        print('PASS:',report['image'],report['bytes'],report['sha256'],report['wim_delta']['identical_files'],'unchanged WIM files; no device accessed')


if __name__=='__main__': main()
