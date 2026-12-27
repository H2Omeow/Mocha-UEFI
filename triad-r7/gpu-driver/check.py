#!/usr/bin/python3
"""Build and test the isolated Windows ARMNT GK20A control-plane core. Offline only."""
import argparse
import collections
import ctypes as ct
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = ROOT / 'build/windows-triad-r7/gpu-driver'
FW = ROOT / 'gpu-r6/firmware-format'
sys.path.insert(0, str(FW))
from get_inputs import CACHE, PIN, collect, require
from verify import CC, LD, Thumb, ARGS, END, OUT as DEST, STACK, STOP, rg, uc

VERSION = 17997577
OK, EMPTY, SPACE, ARG, CAPTURE, FRAME, VERSION_ERR = range(7)
NAMES = {'init': 'mocha_pmu_layout_v1', 'rx': 'mocha_pmu_receive', 'tx': 'mocha_pmu_stage_perfmon_stop'}
REF = {'init': 'ref_layout', 'rx': 'ref_receive', 'tx': 'ref_stop'}
LENGTHS = {'init': 84, 'rx': 52, 'tx': 4}
BLOBS = ('pmu_transport.obj', 'pmu-replay.dll')
SLICES = {'wire.inc': ('pmu_gk20a.h', [(24, 865), (894, 900)]),
          'functions.inc': ('pmu_gk20a.c', [(188, 205), (456, 464), (629, 727), (1058, 1073),
                                             (1141, 1151), (1298, 1492), (2176, 2327), (2880, 2948), (2950, 2986)]),
          'envelope.inc': ('pmu_gk20a.c', [(3012, 3016)]), 'stop.inc': ('pmu_gk20a.c', [(2493, 2509)])}

def sha(b): return hashlib.sha256(b).hexdigest()
def words(*nums): return struct.pack('<' + 'I'*len(nums), *nums)
def value(b): return struct.unpack_from('<I', b)[0]
def changed(b, off, data): return b[:off] + data + b[off+len(data):]
def rounded(n): return (n+3) & ~3
def run(args, cwd): subprocess.run(args, cwd=cwd, check=True)

def target(work):
    run([CC, '--target=thumbv7-pc-windows-msvc', '-mcpu=cortex-a15', '-mno-unaligned-access',
         '-mfpu=none', '-mno-incremental-linker-compatible', '-ffreestanding', '-std=c11', '-Os', '-Wall', '-Wextra', '-Werror',
         '-isystem', ROOT/'.deps/wdk-rs5/VC/14.15.26726/include', '-c', HERE/'pmu_transport.c',
         '-o', BLOBS[0]], work)
    run([LD, '/dll', '/noentry', '/machine:arm', '/subsystem:console,10.0', '/base:0x10000000',
         '/nodefaultlib', '/opt:ref', '/timestamp:0', '/out:'+BLOBS[1], BLOBS[0],
         *('/export:'+v for v in NAMES.values())], work)
    machine, _, stamp = struct.unpack_from('<HHI', (work/BLOBS[0]).read_bytes()); require(machine==0x1c4 and stamp==0,'not reproducible ARMNT COFF')

def build_refs(work, cache):
    for name, (src, spans) in SLICES.items():
        lines = (cache/'sources'/src).read_text().splitlines(keepends=True)
        (work/name).write_text(''.join(''.join(lines[i-1:j]) for i,j in spans))
    base = ['gcc', '-std=c11', '-O2', '-fPIC', '-shared', '-Wall', '-Wextra', '-Werror']
    run([*base, '-Wpedantic', '-fsanitize=undefined', '-fno-sanitize-recover=undefined', HERE/'pmu_transport.c', '-o','native.so'],work)
    run([*base, '-Wno-unused-variable', '-I', work, '-fno-strict-aliasing', '-ftrivial-auto-var-init=pattern', HERE/'reference.c', FW/'mocha_fw.c', '-o','reference.so'],work)

class Host:
    def __init__(self, lib, names):
        self.lib = ct.CDLL(str(lib)); self.names = names
        P, U = ct.c_void_p, ct.c_uint32
        for op,name in names.items():
            f=getattr(self.lib,name); f.restype=ct.c_int
            f.argtypes={'init':[P,P,U,P], 'rx':[P,P,P,P], 'tx':[P,P,P,U,P]}[op]

    def call(self, op, d, s, l=None, arg=0):
        # Always audit both data and output, including canaries and untouched bytes.
        buf=lambda b: ct.create_string_buffer(b,len(b))
        guard=b'\xa9'*8; mem=buf(guard+d+guard); sample=buf(s); layout=buf(l) if l else None
        dest=buf(guard + b'\xc7'*LENGTHS[op]+guard)
        args=[ct.byref(mem,8),sample,arg if op=='init' else layout]
        if op=='tx': args.append(arg)
        status=getattr(self.lib,self.names[op])(*args,ct.byref(dest,8))
        require(mem.raw[:8]==mem.raw[-8:]==dest.raw[:8]==dest.raw[-8:]==guard, 'host canary')
        require(sample.raw==s and (not layout or layout.raw==l), 'host metadata changed')
        return status, mem.raw[8:-8], dest.raw[8:-8]

class Arm(Thumb):
    def __init__(self, pe):
        super().__init__(pe, NAMES.values()); self.writeable=False
        self.meta=0x6000000; self.u.mem_map(self.meta,4096,uc.UC_PROT_READ)

    def call(self, op, d, s, l=None, arg=0, override=None):
        u=self.u; size=LENGTHS[op]; dest=DEST+4096-size-8; guard=b'\xa9'*8
        ptr=END-len(d); meta=self.meta; lay=meta+128
        if self.writeable!=(op=='tx'):
            self.writeable=op=='tx'; prot=uc.UC_PROT_READ | (uc.UC_PROT_WRITE if self.writeable else 0)
            u.mem_protect(END-65536,65536,prot)
        u.mem_write(ptr-8,guard); u.mem_write(ptr,d); u.mem_write(meta,s)
        if l: u.mem_write(lay,l)
        u.mem_write(dest-8,guard+b'\xc7'*size+guard)
        args=[ptr,meta,arg if op=='init' else lay]
        if op=='tx': args.append(arg)
        args.append(dest)
        if override:
            i,key=override; args[i]={'data':ptr,'layout':lay,'sample':meta,'out+1':dest+1,'data+1':ptr+1,
                                      'near32':0xfffffffc,'null':0}[key]
        for r,v in zip(ARGS,args): u.reg_write(r,v)
        sp=STACK+0x7fe0; u.reg_write(rg.UC_ARM_REG_SP,sp); u.reg_write(rg.UC_ARM_REG_LR,STOP|1)
        if len(args)>4: u.mem_write(sp,words(args[4]))
        u.emu_start(self.sym[NAMES[op]]|1,STOP,count=40000)
        require(u.reg_read(rg.UC_ARM_REG_PC)==STOP and u.reg_read(rg.UC_ARM_REG_SP)==sp,'Thumb return')
        out=bytes(u.mem_read(dest-8,size+16)); require(out[:8]==out[-8:]==guard,'Thumb output canary')
        require(bytes(u.mem_read(ptr-8,8))==guard, 'Thumb DMEM canary')
        return u.reg_read(ARGS[0]), bytes(u.mem_read(ptr,len(d))), out[8:-8]


def verify(cache, work):
    import pefile
    from vectors import exercise
    evidence = collect(cache, fetch=False)
    target(work); second=work/'second'; second.mkdir(); target(second)
    artifacts={}
    for n in BLOBS:
        data=(work/n).read_bytes(); require(data==(second/n).read_bytes(), n+' did not rebuild identically')
        artifacts[n]={'sha256':sha(data),'bytes':len(data)}
    build_refs(work,cache)
    host=Host(work/'native.so',NAMES); ref=Host(work/'reference.so',REF); arm=Arm(work/BLOBS[1])
    pmu='system/etc/firmware/tegra12x/gpmu_ucode.bin'; image=(cache/'stock/gpmu_ucode.bin').read_bytes()
    parsed=(ct.c_uint32*13)(); probe=ref.lib.mocha_pmu_image
    probe.restype=ct.c_int; probe.argtypes=[ct.c_void_p,ct.c_uint32,ct.c_void_p]
    require(probe(image,len(image),parsed)==1 and parsed[3]==VERSION, 'R6 PMU image or v1 mismatch')
    checks=exercise(sys.modules[__name__],host,arm,ref,parsed[3])
    pe=pefile.PE(str(work/BLOBS[1])); opt=pe.OPTIONAL_HEADER
    require(pe.FILE_HEADER.TimeDateStamp==0 and opt.DATA_DIRECTORY[4].Size==0, 'unexpected timestamp or signature')
    require(not opt.DATA_DIRECTORY[1].Size and not opt.DATA_DIRECTORY[13].Size and not opt.DATA_DIRECTORY[9].Size, 'unexpected import/TLS')
    relevant={'pmu_gk20a.c','pmu_gk20a.h'}
    return dict(format=1,result='PASS',scope='GK20A PMU v1 host-side ring protocol, ordinary serialized DMEM samples and private shadow writes only',
        artifacts=artifacts,identical_clean_builds=2,target=dict(machine='IMAGE_FILE_MACHINE_ARMNT',cpu='Cortex-A15 Thumb-2',
            coff_timestamp=0,pe_timestamp=0,entry_rva=opt.AddressOfEntryPoint,imports=[],delay_imports=[],tls=False,signature=False,exports=sorted(arm.sym)),
        tests=checks,toolchain=dict(clang=subprocess.check_output([CC,'--version'],text=True).splitlines()[0],
            lld=subprocess.check_output([LD,'--version'],text=True).strip(),gcc=subprocess.check_output(['gcc','-dumpfullversion'],text=True).strip(),
            unicorn=uc.__version__,python=sys.version.split()[0]),
        provenance=dict(stock_member=pmu,stock=evidence['stock'][pmu],receipt=evidence['witness'],
            signer_der_sha256=evidence['signer_der_sha256'],pmu_descriptor_bytes=parsed[0],pmu_image_bytes=parsed[1],
            pmu_tools_version=parsed[2],pmu_app_version=parsed[3],kernel_commit=evidence['commit'],
            sources={k:v for k,v in evidence['sources'].items() if k.rsplit('/',1)[-1] in relevant},
            oracle_line_spans={k:{'verified_source':src,'inclusive_lines':spans} for k,(src,spans) in SLICES.items()},
            implementation={n:sha((HERE/n).read_bytes()) for n in ('pmu_transport.c','pmu_transport.h','check.py','reference.c','vectors.py')}),
        limitations=['No actual PMU DMEM/cursor captures. All queue offsets and payloads are synthetic test data.',
            'The verified stock firmware is a data input for the image/version check; it is not executed or redistributed.',
            'Only checked Linux routines are compiled; head/tail I/O, serialized word storage, locks, sequence allocation, GID, heap allocation, work scheduling and time are test boundaries.',
            'Rewind comparison ignores only the two downstream-unspecified flag/sequence bytes. Native output must zero both.',
            'No ACPI binding, SYS/INF/CAT, WDDM registration, I/O, GPU power/DMA setup, queue publication, firmware execution, D3D, VM, device or disk target.'])

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--cache',type=Path,default=CACHE,help='prepopulated, digest-checked cache; never fetches')
    ap.add_argument('--emit',action='store_true',help='after all checks pass, write only object, no-entry replay image and report to the R7 GPU output directory')
    args=ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-pmu-r7-') as tmp:
        work=Path(tmp); report=verify(args.cache.resolve(),work)
        if args.emit:
            OUT.mkdir(parents=True,exist_ok=True)
            for n in BLOBS: (OUT/n).write_bytes((work/n).read_bytes())
            (OUT/'verification.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
        t=report['tests'];print('PASS: %d native/ARM paired, %d checked against Linux, %d additional ARM pointer cases; two identical clean ARMNT builds.' %
            (t['paired_cases'],t['linux_reference_cases'],len(t['arm_pointer_cases'])))
        for n,r in report['artifacts'].items(): print(r['sha256']+'  '+n)
        if args.emit: print('Wrote '+str(OUT.relative_to(ROOT))+'/verification.json')
