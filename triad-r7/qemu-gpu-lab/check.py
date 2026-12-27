#!/usr/bin/python3
"""Build the WDK pair, verify the real imports, run the same objects in diskless QEMU."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess as sp
import sys
import tempfile
import time

sys.dont_write_bytecode = True
import pefile

HERE = Path(__file__).resolve().parent
UP = HERE.parent / 'gpu-start-resources'
ROOT = HERE.parents[1]
spec = importlib.util.spec_from_file_location('resources_build', UP / 'check.py')
u = importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)
need = u.need
QROOT = ROOT / '.deps/qemu/sysroot/usr'
QEMU = QROOT / 'bin/qemu-system-arm'
GDB = ROOT / '.deps/gdb-multiarch/sysroot/usr/bin/gdb-multiarch'
LLD = u.LD.with_name('ld.lld')
BASE = 0x40800000
API = ('MochaGpuAddDevice','MochaGpuCollectAdapterAssignment','MochaGpuRemoveDevice')
IMPORTS = ('ExAllocatePoolWithTag','ExFreePoolWithTag','IoGetDeviceProperty',
           'ObfDereferenceObject','ObfReferenceObject')
SOURCE_PIN = '12f201b8dd0e3409689c3c3c77e929f210381c9878b27c6badb49577023796be'
HEADER_PIN = '5daafbe746a1e96def530f7e0e0627e66b3f6673247a892af90aa87ad5f75301'


def execute(args, w, **kw):
    return sp.run(args, cwd=w, check=True, **kw)


def prepare(w):
    for name, pin in (('start_resources.c',SOURCE_PIN),('start_resources.h',HEADER_PIN)):
        need(u.sha((UP/name).read_bytes()) == pin, 'collector base hash changed: '+name)
        shutil.copyfile(UP/name, w/name)
    with (HERE/'shared-identity.patch').open('rb') as patch:
        execute(['patch','--batch','--forward','--fuzz=0','-p1'], w, stdin=patch, stdout=sp.PIPE)
    # Permit only these two name/linkage changes, not any policy or control-flow change.
    original = (UP/'start_resources.c').read_bytes()
    before = b'static NTSTATUS CheckPdo(PDEVICE_OBJECT pdo)'
    call = b'st = CheckPdo(addPdo);'
    need(original.count(before) == original.count(call) == 1, 'identity boundaries changed')
    wanted = original.replace(before,b'NTSTATUS MochaGpuCheckAdapterPdo(PDEVICE_OBJECT pdo)').replace(
        call,b'st = MochaGpuCheckAdapterPdo(addPdo);')
    need((w/'start_resources.c').read_bytes() == wanted, 'unexpected change in scratch collector')


def build(w, test=False):
    prepare(w)
    adapter, head, upstream = HERE/'adapter.c', HERE/'adapter.h', UP/'start_resources.h'
    used = u.compile_unit(w, adapter, 'adapter.obj', [adapter,head,upstream])
    used.update(u.compile_unit(w, w/'start_resources.c', 'resources.obj',
                               [w/'start_resources.c',w/'start_resources.h']))
    flags = [u.LD,'/dll','/noentry','/machine:arm','/subsystem:console,10.00','/nodefaultlib',
             '/nxcompat','/dynamicbase','/timestamp:0','adapter.obj','resources.obj']
    execute([*flags,u.LIB,'/out:component.dll',*('/export:'+f for f in API)],w)
    if test:
        f = HERE/'fixture.c'
        used.update(u.compile_unit(w,f,'fixture.obj',[f,head,upstream]))
        execute([*flags,'fixture.obj','/base:'+hex(BASE),'/out:fixture.dll','/export:Run'],w)
    return used


def undefined(path):
    b = path.read_bytes(); need(struct.unpack_from('<H',b)[0] == 0x1c4, 'not ARMNT: '+path.name)
    start, n = struct.unpack_from('<II',b,8); strings = b[start+18*n:]; i = 0; result = set()
    while i < n:
        s, _, section, _, storage, aux = struct.unpack_from('<8sIhHBB',b,start+18*i)
        if not section and storage == 2:
            if not any(s[:4]): s = strings[struct.unpack_from('<I',s,4)[0]:].split(b'\0',1)[0]
            result.add(s.rstrip(b'\0').decode('ascii'))
        i += 1 + aux
    return result


def audit(w,kernel):
    need(undefined(w/'adapter.obj') == {'__imp_'+x for x in IMPORTS if x != 'IoGetDeviceProperty'} |
         {'MochaGpuCheckAdapterPdo','MochaGpuCollectStartResourcesEx'}, 'unexpected adapter dependencies')
    need(undefined(w/'resources.obj') == {'__imp_IoGetDeviceProperty'}, 'unexpected collector dependencies')
    pe = pefile.PE(str(w/'component.dll')); h = pe.OPTIONAL_HEADER
    need((pe.FILE_HEADER.Machine,h.Magic,h.Subsystem,h.AddressOfEntryPoint) == (0x1c4,0x10b,3,0), 'not test PE')
    api = {e.name.decode('ascii'): e.address for e in pe.DIRECTORY_ENTRY_EXPORT.symbols}
    need(set(api) == set(API) and all((rva & 1) and pe.get_section_by_rva(rva & ~1).Name.rstrip(b'\0') == b'PAGE'
         for rva in api.values()), 'production callback not in PAGE/Thumb')
    need(not any(s.Characteristics & 0xa0000000 == 0xa0000000 for s in pe.sections) and
         not any(h.DATA_DIRECTORY[i].Size for i in (4,9,13)), 'unexpected W+X/certificate/TLS/delay import')
    imports = {d.dll.decode('ascii').lower(): sorted(i.name.decode('ascii') for i in d.imports)
               for d in pe.DIRECTORY_ENTRY_IMPORT}
    need(imports == {'ntoskrnl.exe':list(IMPORTS)}, 'unexpected kernel imports: '+str(imports))
    target = u.check_target(imports,kernel)
    pe.close()
    return target


def wrap(w):
    # Only the just-built, no-import fixture linked at the guest load address is accepted.
    pe = pefile.PE(str(w/'fixture.dll')); h = pe.OPTIONAL_HEADER
    need((pe.FILE_HEADER.Machine,h.Magic,h.ImageBase,h.AddressOfEntryPoint) == (0x1c4,0x10b,BASE,0) and
         not any(h.DATA_DIRECTORY[i].Size for i in (1,4,9,13)) and 0 < h.SizeOfImage <= 0x100000, 'bad fixture')
    exported = pe.DIRECTORY_ENTRY_EXPORT.symbols
    need(len(exported) == 1 and exported[0].name == b'Run' and exported[0].address & 1 and not exported[0].forwarder and
         pe.get_section_by_rva(exported[0].address & ~1).Characteristics & 0x20000000, 'bad fixture Run export')
    image = pe.get_memory_mapped_image(max_virtual_address=0x100000)
    need(len(image) <= h.SizeOfImage, 'fixture exceeds own declared image')
    (w/'fixture.bin').write_bytes(image.ljust(h.SizeOfImage,b'\0'))
    entry = BASE + exported[0].address
    size = h.SizeOfImage
    pe.close()
    execute([u.CC,'--target=armv7a-none-eabi','-mcpu=cortex-a15','-marm','-x','assembler-with-cpp',
             '-DRUN='+hex(entry),'-c',HERE/'boot.S','-o','boot.o'],w)
    execute([LLD,'-m','armelf','-nostdlib','-T',HERE/'guest.ld','boot.o','-o','guest.elf'],w)
    return size


def run_guest(w, size):
    env = os.environ.copy(); env['LD_LIBRARY_PATH'] = str(QROOT/'lib/x86_64-linux-gnu')
    cmd = [QEMU,'-machine','virt,accel=tcg','-cpu','cortex-a15','-m','64M','-smp','1','-nodefaults',
           '-nic','none','-display','none','-serial','none','-monitor','none','-no-reboot','-S',
           '-gdb','unix:debug.sock,server=on,wait=off','-kernel','guest.elf']
    version = sp.check_output([QEMU,'--version'],env=env,text=True).splitlines()[0]
    with (w/'qemu.log').open('wb') as log:
        proc = sp.Popen(cmd,cwd=w,env=env,stdout=log,stderr=sp.STDOUT)
        try:
            deadline = time.monotonic()+8
            while not (w/'debug.sock').is_socket():
                if proc.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError('QEMU socket not ready: '+(w/'qemu.log').read_text())
                time.sleep(.02)
            # Private Unix socket under a mode-0700 temp dir; no TCP, semihost or host file mappings.
            commands = ['set auto-load off','set pagination off','set confirm off','file guest.elf',
                        'target remote debug.sock','hbreak fixture_done','continue',
                        'printf "RESULTPTR %x\\n", $r0','printf "FIXTURE %s", (char *)$r0','disconnect']
            g = execute([GDB,'-nx','-nh','-q','-batch',*(a for s in commands for a in ('-ex',s))],
                        w,timeout=20,stdout=sp.PIPE,stderr=sp.STDOUT,text=True)
            ptr = re.search(r'^RESULTPTR ([0-9a-fA-F]+)$',g.stdout,re.M)
            need(ptr and BASE <= int(ptr[1],16) < BASE+size, 'invalid test report pointer: '+g.stdout)
            result = re.search(r'^FIXTURE (PASS calls=(\d+) checks=(\d+) allocations=(\d+) frees=(\d+) references=(\d+) dereferences=(\d+))$',g.stdout,re.M)
            need(result and tuple(map(int,result.groups()[1:])) == (28,110,2,2,2,2), 'guest failed or coverage changed: '+g.stdout)
            return {'emulator':version,'guest':'ARM virt/Cortex-A15, TCG, 1 CPU, 64 MiB, no disks or network',
                    'result':result[1]}
        finally:
            if proc.poll() is None:
                proc.terminate()
            try: proc.wait(3)
            except sp.TimeoutExpired:
                proc.kill(); proc.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kernel',type=Path,help='held pinned 15035 ntoskrnl.exe, read-only')
    flags = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='.check-',dir=HERE) as tmp:
        w = Path(tmp); used = build(w,True); target = audit(w,flags.kernel)
        second = w/'repeat'; second.mkdir(); build(second)
        hashes = {}
        for name in ('adapter.obj','resources.obj','component.dll'):
            b = (w/name).read_bytes(); need(b == (second/name).read_bytes(),'non-reproducible '+name)
            hashes[name] = {'bytes':len(b),'sha256':u.sha(b)}
        r = run_guest(w,wrap(w))
        print(json.dumps({'wdk':u.VER,'ntddi':'0x0A000003','graphics_header_version':'0x300e',
            'verified_kit_inputs':len(used),'reproducible':hashes,'target_kernel':target,'qemu':r,
            'windows_booted':False,'dxgk_registered':False,'hardware_access':False},indent=2))


if __name__ == '__main__':
    main()
