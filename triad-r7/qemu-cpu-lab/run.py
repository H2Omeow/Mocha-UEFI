#!/usr/bin/env python3
"""Fresh, diskless QEMU-virt experiment. Source excerpts are built only in private scratch."""
import hashlib
import json
from pathlib import Path
import re
import runpy
import stat
import struct
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
K = ROOT / '.deps/mocha-touch-kernel-temp'
MACH = K / 'arch/arm/mach-tegra'
CFG = ROOT / 'build/windows-avwifi-15035/wifi-board/xiaomi-mocha_user_defconfig'
REV = '79b4898e25fe3b506ff902e182b47068598c838a'
FILES = {'headsmp.S':'417dbc9a7c5b075b8138e7f965f165a749ffe820',
         'reset.h':'98cdd369484e8483d1a0aa6e4e8aff07fa2cd93a',
         'reset.c':'d6ca89d99bdcecd4876175749620e083bdf1034a',
         'platsmp.c':'209c92ca7bc57b398c720b213aba1c0d583888e2',
         'board-ardbeg.c':'26bf003234daf7f9c5bae71c6ba9e12e91f277f8'}
SHARED = 0x41000000
TOOLS = ROOT / '.deps/sysroot/usr'
QROOT = ROOT / '.deps/qemu/sysroot/usr'
QEMU = QROOT / 'bin/qemu-system-arm'
MACHINE = 'virt,gic-version=2,secure=off,virtualization=off,highmem=off'
NAMES = {1:'linux_secondary', 2:'die_before_mmio', 3:'lp2_destination', 4:'lp1_destination',
         5:'raw_secondary_slot', 6:'unexpected_a9'}
# Present, LP1, LP2, common secondary slot; expected CPU1/2/3 destinations.
CASES = {'normal':(15,0,0,'tegra_secondary_startup',(1,1,1)),
         'mixed': (15,4,8,'tegra_secondary_startup',(1,2,3)),
         'absent':(11,0,4,'tegra_secondary_startup',(1,2,1)),
         'null':  (15,0,0,'0',(2,2,2)),
         'raw':   (15,0,0,'raw_target',(5,5,5))}
GUARDS = {'unmodified_r0':1, 'own_page':2, 'neighbor_page':3, 'bad_claims':4}
CASES.update({k:CASES['normal'] for k in GUARDS})
PAGE0 = 0x41100000
RESIDENT = ROOT / 'build/windows-triad-r7/cpu-handoff'


def need(v, message):
    if not v:
        raise RuntimeError(message)


def command(args, w, env, *, binary=False):
    r = subprocess.run(list(map(str,args)),cwd=w,env=env,stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE,text=not binary,timeout=12)
    need(r.returncode == 0, f'{args[0]}: exit={r.returncode}: {r.stderr!r}')
    return r.stdout


def sha(data):
    return hashlib.sha256(data).hexdigest()


def build_source(w, env):
    stock = runpy.run_path(str(HERE.parent/'cpu-os-owner/inputs.py'))['stock']()
    git_env = dict(env, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null',
                   GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='', GIT_TERMINAL_PROMPT='0',
                   GIT_OPTIONAL_LOCKS='0', GIT_NO_REPLACE_OBJECTS='1')
    inputs = {('arch/arm/mach-tegra/'+n): (MACH/n, h) for n,h in FILES.items()}
    inputs['arch/arm/configs/mocha_user_defconfig'] = (CFG,'b2125da5d7c9947b74d3ef3f221dd83f9e36a128')
    for n,(path,expected) in inputs.items():
        oid = command(['git','-c','protocol.allow=never','-C',K,'rev-parse','--verify',REV+':'+n],w,git_env).strip()
        b = path.read_bytes()
        need(oid == expected == hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest(),n)
    cfg = CFG.read_text()
    flags = set(cfg.splitlines())
    need({'CONFIG_ARCH_TEGRA_12x_SOC=y','CONFIG_ARM_SAVE_DEBUG_CONTEXT=y','CONFIG_TEGRA_USE_SECURE_KERNEL=y',
          'CONFIG_PM_SLEEP=y','CONFIG_SMP=y','CONFIG_ARM_L1_CACHE_SHIFT=6','# CONFIG_THUMB2_KERNEL is not set',
          '# CONFIG_TEGRA_VIRTUAL_CPUID is not set','# CONFIG_ARM_PSCI is not set'} <= flags, 'stock config')
    reset = (MACH/'reset.c').read_text()
    need('__tegra_cpu_reset_handler_data[TEGRA_RESET_STARTUP_SECONDARY]=virt_to_phys((void*)tegra_secondary_startup);' in ''.join(reset.split()), 'secondary slot binding')
    s = (MACH/'headsmp.S').read_text()
    def section(a,b):
        need(s.count(a) == s.count(b) == 1, 'unexpected source delimiters '+a+' .. '+b)
        return s[s.index(a):s.index(b,s.index(a)+len(a))]
    chunks = [section('ENTRY(tegra_secondary_startup)','ENDPROC(tegra_secondary_startup)')+'ENDPROC(tegra_secondary_startup)\n',
              section('\n__invalidate_cpu_state:', '\ncortex_a9:'),
              section('ENTRY(__tegra_cpu_reset_handler)\n',"/*\n * We don't know why"),
              section('\t.type\t__tegra_cpu_reset_handler_data, %object','\t.globl\t__tegra_cpu_reset_handler_data_offset')]
    defs = ''.join(f'#define {k} {"1" if v=="y" else v}\n' for k,v in re.findall(r'^(CONFIG_\w+)=(y|\d+)$',cfg,re.M))
    text = (defs+'#define __ASSEMBLY__ 1\n#define L1_CACHE_SHIFT CONFIG_ARM_L1_CACHE_SHIFT\n'
            '#define DEBUG_CPU_RESET_HANDLER 0\n#define ENTRY(n) .global n; n:\n#define ENDPROC(n) .size n,.-n\n'
            '#include "reset.h"\n.syntax unified\n.cpu cortex-a15\n.arm\n.text\n'+chunks[0]+chunks[1]+
            '\n.ltorg\n.section .lab_reset,"ax",%progbits\n.align L1_CACHE_SHIFT\n'+chunks[2]+
            '\n.align L1_CACHE_SHIFT\n'+chunks[3]+'\n.section .note.GNU-stack,"",%progbits\n')
    (w/'selected.S').write_text(text)
    assembly = command(['cpp','-P','-nostdinc','-x','assembler-with-cpp','-I',MACH,'selected.S'],w,env)
    need(not re.search(r'\b(smc|writel|mov32)\b',assembly),'unexpected platform operation in selected path')
    (w/'selected.s').write_text(assembly)
    return {'commit':REV, 'headsmp_git_blob':FILES['headsmp.S'], 'config_git_blob':inputs['arch/arm/configs/mocha_user_defconfig'][1],
            'board_compatible':stock['dt']['compatible'], 'stock_dt_sha256':stock['dt_sha256'],
            'stock_psci':stock['dt']['psci_nodes'], 'stock_kernel_ARM_PSCI':stock['MiCode_ARM_PSCI']}


def cross(w, env, tool, *args):
    return command([TOOLS/('bin/arm-linux-gnueabihf-'+tool), *args],w,env)


def build_guest(w, env, case):
    p,l1,l2,slot,_ = CASES[case]
    guest = command(['cpp','-P','-nostdinc','-x','assembler-with-cpp', f'-DPRESENT={p}', f'-DLP1={l1}',
                     f'-DLP2={l2}', f'-DSECONDARY={slot}', f'-DGUARD={GUARDS.get(case,0)}', HERE/'guest.S'],w,env)
    (w/'guest.s').write_text(guest)
    cross(w,env,'as','-mcpu=cortex-a15','-o','guest.o','guest.s')
    cross(w,env,'ld.bfd','--no-undefined','--fatal-warnings','-T',HERE/'virt.ld','-o','guest.elf','guest.o','selected.o')
    sy = {n:int(a,16) for a,_,n in (l.split() for l in cross(w,env,'nm','-n','--defined-only','guest.elf').splitlines() if len(l.split())==3)}
    need(sy['_start']==0x40200000 and sy['__tegra_cpu_reset_handler']==0x40f00000,'unexpected load map')
    need(sy['__tegra_cpu_reset_handler_end'] - sy['__tegra_cpu_reset_handler'] <= 1024, 'reset dispatch extent')
    for seg in ('boot','dispatch'):
        cross(w,env,'objcopy','-O','binary','-j','.'+seg,'guest.elf',seg+'.bin')
        need(0 < (w/(seg+'.bin')).stat().st_size <= 2048,'unexpected section size')
    need(sy['guard_pages']==PAGE0,'wrong frozen pages address')
    cross(w,env,'objcopy','-O','binary','-j','.guards','guest.elf','guards.bin')
    page = (bytes.fromhex('ffffffff')+bytes(0x7fc)+(w/'resident.bin').read_bytes()).ljust(4096,bytes(1))
    need((w/'guards.bin').read_bytes()==page*3,'resident bytes on distinct pages')
    return sy


def qargs(w, machine):
    return list(map(str,[QEMU,'-no-user-config','-nodefaults','-machine',machine,'-accel','tcg,thread=multi',
                         '-cpu','cortex-a15','-smp','4','-m','32M','-display','none','-monitor','none',
                         '-serial','none','-nic','none','-no-reboot','-kernel',w/'guest.elf']))


def qdt(w, env):
    path = w/'virt.dtb'
    command(qargs(w,MACHINE+',dumpdtb='+str(path)),w,env)
    nodes = runpy.run_path(str(HERE.parent/'cpu-os-owner/inputs.py'))['dt_nodes'](path.read_bytes())
    ps = nodes['/psci']
    need(ps['method']==b'hvc\0' and b'arm,psci-0.2' in ps['compatible'].split(b'\0'),'wrong virtual PSCI conduit')
    ids = sorted(struct.unpack('>I',v['reg'])[0] for p,v in nodes.items() if p.startswith('/cpus/') and v.get('enable-method')==b'psci\0')
    need(ids==[0,1,2,3], 'wrong virtual PSCI CPU nodes')
    memory = [(p,v['reg']) for p,v in nodes.items() if v.get('device_type')==b'memory'+bytes(1)]
    ints = [v['reg'] for v in nodes.values() if b'arm,cortex-a15-gic' in v.get('compatible',b'').split(bytes(1))]
    need(len(memory)==len(ints)==1 and len(memory[0][1])==16 and len(ints[0])>=32,'virtual memory/GIC map')
    ram,ram_size = struct.unpack('>QQ',memory[0][1])
    gicd,_,gicc,_ = struct.unpack_from('>4Q',ints[0])
    need((ram,ram_size,gicd,gicc)==(0x40000000,0x02000000,0x08000000,0x08010000),'unexpected virt map')
    return {'ram':[hex(ram),hex(ram+ram_size)],'gicd':hex(gicd),'gicc':hex(gicc),'method':'hvc','ids':ids,'compatible':ps['compatible'].rstrip(b'\0').decode().split('\0')}


def expected_gate(case, idx, sy):
    base = PAGE0 + idx*4096
    if case=='bad_claims' and idx in (1,2):
        return (sy['id_reject']+8,'full_MPIDR_mismatch') if idx==1 else (sy['page_reject']+8,'page_claim_mismatch')
    if case in ('own_page','bad_claims'):
        return base+0xdbc, 'SCTLR.I'
    return base+0xb20, 'r0_mismatch'


def execute(w, env, case, sy, Qmp):
    log = w/'error.log'
    trace = w/'tcg.log'
    args = qargs(w,MACHINE)+['-S','-qmp','stdio','-d','in_asm','-D',str(trace)]
    with log.open('wb') as err:
        p = subprocess.Popen(args,cwd=w,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=err,bufsize=0)
        try:
            q = Qmp(p,None)
            need(not q.cmd('query-block') and len(q.cmd('query-cpus-fast'))==4,'not a cold diskless 4-vCPU guest')
            for seg,label in [('boot','_start'),('dispatch','__tegra_cpu_reset_handler')]:
                b = (w/(seg+'.bin')).read_bytes()
                need(len(b)%4==0 and struct.pack('<%dI'%(len(b)//4),*q.words(sy[label],len(b)//4))==b,seg+' RAM identity')
            frozen = (w/'guards.bin').read_bytes()
            def page_bytes(base):
                return b''.join(struct.pack('<128I',*q.words(base+i,128)) for i in range(0,4096,512))
            def guards_equal():
                return all(page_bytes(PAGE0+off)==frozen[off:off+4096] for off in (0,4096,8192))
            if case in GUARDS:
                need(guards_equal(),'wrong initial frozen guard pages')
            need(q.words(SHARED,64)==[0]*64,'non-cold receipts')
            q.cmd('cont')
            end = time.monotonic()+4
            while True:
                ver, done = q.words(SHARED,2)
                if done:
                    break
                if time.monotonic()>end:
                    raise RuntimeError(f'{case} deadline; PCs={[hex(q.pc(i)) for i in range(4)]}; RAM={q.words(SHARED,64)}')
                time.sleep(.01)
            need(done==1 and 2<=ver<=0x1ffff,'BSP or PSCI version failure')
            if case in GUARDS:
                want_pcs = [expected_gate(case,idx,sy)[0] for idx in range(3)]
                while [q.pc(i) for i in range(1,4)]!=want_pcs:
                    need(time.monotonic()<end,'frozen gates did not stop at expected WFI')
                    time.sleep(.005)
            q.cmd('stop')
            rows = [q.words(SHARED+(i<<6),16) for i in range(1,4)]
            pcs = [q.pc(i) for i in range(1,4)]
            gates=[]
            if case in GUARDS:
                need(guards_equal(),'guest modified cold guard page')
                for idx,pc in enumerate(pcs):
                    base=PAGE0+idx*4096
                    regs={k:int(v,16) for k,v in re.findall(r'\b(R[0-9]{2})=([0-9a-fA-F]+)',q.hmp('info registers',idx+1))}
                    _,reason = expected_gate(case,idx,sy)
                    if reason=='full_MPIDR_mismatch':
                        need((regs['R02'],regs['R04'])==(0x80000102,0x80000002),'full identity gate')
                    elif reason=='page_claim_mismatch':
                        need((regs['R02'],regs['R04'],regs['R03'],regs['R01'])==
                             (0x80000003,0x80000003,base-4096,base),'misassigned page gate')
                    elif reason=='SCTLR.I':
                        need(regs['R00']==base and regs['R07']&0x1005==0x1000 and regs['R12']==2,'cache guard reason')
                    else:
                        expected=rows[idx][4] if case=='unmodified_r0' else PAGE0+((idx+1)%3)*4096
                        need(regs['R00']==expected and regs['R04']==base,'outer guard reason')
                    gates.append({'cpu':idx+1,'page':hex(base),'pc':hex(pc),'r0':hex(regs['R00']),
                                  'stop':reason,'unchanged_page_bytes':4096})
            q.cmd('quit')
            need(p.wait(timeout=3)==0, 'QEMU quit failure')
        except Exception as e:
            raise RuntimeError(f'{e}; QEMU stderr={log.read_text(errors="replace")[-1500:]}') from e
        finally:
            if p.poll() is None:
                p.kill()
            p.wait(timeout=3)
            p.stdin.close()
            p.stdout.close()
    endpoints = CASES[case][-1]
    asm = trace.read_text()
    executed = {int(a,16) for a in re.findall(r'^0x([0-9a-f]+):',asm,re.M)}
    need(sy['__tegra_cpu_reset_handler'] in executed,'missing translated reset entry')
    if 1 in endpoints:
        need(all(sy[n] in executed for n in ('tegra_secondary_startup','__invalidate_cpu_state','secondary_startup')), 'missing Linux path in TCG')
    else:
        need(sy['secondary_startup'] not in executed,'unexpected Linux path in TCG')
    result=[]
    for cpu,(v,want,pc) in enumerate(zip(rows,endpoints,pcs),1):
        pre,on,post,route,r0,sctlr,actlr,mpidr,cpsr,r7,r8,r9,r10,r11,r12,lr = v
        need((pre,on,post)==(1,0,0) and route==want,(case,cpu,'wrong virtual power or branch',v))
        need(mpidr==0x80000000+cpu and r7==CASES[case][0] and r10==cpu and r11==1<<cpu and r12==sy['__tegra_cpu_reset_handler_data'],(case,cpu,'dispatch identity',v))
        if case in GUARDS:
            base=PAGE0+(cpu-1)*4096
            expect_pc,reason=expected_gate(case,cpu-1,sy)
            need(pc==expect_pc,'wrong gate PC')
            # Some retained QEMU builds report only translated block starts.
            need((base+0xb00 in executed)==(reason in ('r0_mismatch','SCTLR.I'))
                 and (base+0xc3c in executed)==(reason=='SCTLR.I')
                 and base+0xc4c not in executed and base+0x800 not in executed,
                 (case,cpu,'unexpected translated gate blocks'))
        else:
            need(pc in range(sy['lab_hold'],sy['lab_hold']+12),'wrong observer hold '+hex(pc))
        if route==1:
            need(r0==sctlr and sctlr&0x1800==0x1800 and not sctlr&5 and r0 != 0x1234a000+cpu,(case,cpu,'normal A15 ABI',v))
        else:
            need(r0==0x1234a000+cpu,(case,cpu,'fixture context not preserved on bypass',v))
        if route in (3,5):
            need(lr==sy['lp2_target' if route==3 else 'raw_target'],'wrong loaded target')
        result.append({'cpu':cpu,'virtual_affinity_pre_on_post':[pre,on,post], 'endpoint':NAMES[route], 'r0':hex(r0),
                       'SCTLR':hex(sctlr),'ACTLR':hex(actlr),'CPSR_control':hex(cpsr&0x3ff),'MPIDR':hex(mpidr),
                       'reset_data':hex(r12),'mask':hex(r11)})
    return {'frozen_gates':gates,'psci_version':hex(ver),'boot_sha256':sha((w/'boot.bin').read_bytes()),
            'dispatch_sha256':sha((w/'dispatch.bin').read_bytes()), 'ap':result}


def main():
    prev = runpy.run_path(str(HERE.parent/'cpu-wake-test/run.py'))
    with tempfile.TemporaryDirectory(dir=HERE,prefix='.qemu-') as td:
        w=Path(td)
        need(w.resolve().parent==HERE and stat.S_IMODE(w.stat().st_mode)==0o700, 'unsafe scratch directory')
        env,qe = prev['environment'](w,TOOLS),prev['environment'](w,QROOT)
        resident = (RESIDENT/'resident.bin').read_bytes()
        need(len(resident)==1472 and sha(resident)=='5baedc5ef1cb9936978b4d3bd18ca07e52c12d1a34ec0325af8b3999fca42f95','frozen resident hash')
        (w/'resident.bin').write_bytes(resident)
        source = build_source(w,env)
        cross(w,env,'as','-mcpu=cortex-a15','-o','selected.o','selected.s')
        report={'kind':'virtual AP dispatch from board-matched source, not OEM binary or silicon', 'source':source,
                'resident_sha256':sha(resident),'qemu':command([QEMU,'--version'],w,qe).splitlines()[0], 'cases':{}}
        for case in CASES:
            sy=build_guest(w,env,case)
            if case=='normal':
                report['virtual_psci']=qdt(w,qe)
                report['symbols']={n:hex(sy[n]) for n in ('__tegra_cpu_reset_handler','__tegra_cpu_reset_handler_data','tegra_secondary_startup','__invalidate_cpu_state','secondary_startup')}
            report['cases'][case]=execute(w,qe,case,sy,prev['Qmp'])
    need(not w.exists(),'scratch remains')
    report['scratch_removed']=True
    print(json.dumps(report,indent=2))


if __name__=='__main__':
    main()
