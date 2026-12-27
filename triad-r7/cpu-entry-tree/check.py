#!/usr/bin/python3
"""Pair the incoming ARM registers, selected firmware tree, relocation and passive ACPI tables."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from early import ALT, GD, HERE, MARKER, PACKS, ROOT, STOCK, STOCK_DT, STOCK_HASH, TREE_HASH, Machine, Pack, need, sha
from consume import publish, relocate


def fdt(tool, *args):
    return subprocess.run([ROOT/'.deps/sysroot/usr/bin'/tool, *args], check=True, capture_output=True, text=True).stdout.strip()


def describe(p):
    get = lambda *args: fdt('fdtget', *args)
    root = get('-l', p, '/').splitlines(); cpus = []
    if 'cpus' in root:
        for name in get('-l', p, '/cpus').splitlines():
            node = '/cpus/'+name; props = get('-p', p, node).splitlines()
            cpus.append(dict(node=name, reg=int(get('-t','x',p,node,'reg'),16),
                             enable_method='enable-method' in props, release_address='cpu-release-addr' in props))
    return dict(sha256=sha(p.read_bytes()), bytes=p.stat().st_size, model=get(p,'/','model'),
                compatible=get('-t','s',p,'/','compatible').split(), cpus=cpus,
                pmu_interrupt_cells=[int(v,16) for v in get('-t','x',p,'/pmu','interrupts').split()] if cpus else None)


def trees(original, stock, folder):
    p = folder/'control.dtb'; blobs = {}; info = {}
    def save(key): blobs[key] = p.read_bytes(); info[key] = describe(p)
    p.write_bytes(stock); save('stock'); p.write_bytes(original); save('packed')
    orig = [0,0x90,4,0,0x91,4,0,0x92,4,0,0x93,4]; need(info['packed']['pmu_interrupt_cells']==orig,'unexpected original PMU routing')
    # Give both four/one fixtures identical, internally valid CPU0-only PMU references.
    affinity = fdt('fdtget','-t','x',p,'/pmu','interrupt-affinity').split()
    need(len(affinity)==4 and affinity[0]==fdt('fdtget','-t','x',p,'/cpus/cpu@0','phandle'),'PMU affinity fixture')
    fdt('fdtput','-t','x',p,'/pmu','interrupt-affinity',affinity[0]); fdt('fdtput','-t','x',p,'/pmu','interrupts','0','90','4')
    save('four_cpu0_pmu')
    for i in range(1,4): fdt('fdtput','-r',p,'/cpus/cpu@'+str(i))
    save('one_cpu0_pmu')
    p.write_bytes(original); marked = list(orig); marked[1] = 0x98
    fdt('fdtput','-t','x',p,'/pmu','interrupts',*(format(v,'x') for v in marked)); save('marked_irq')
    need(info['stock']['sha256']==STOCK_HASH and info['stock']['compatible']==['nvidia,mocha','nvidia,tegra124'] and not info['stock']['cpus'],'OEM fixture')
    need(info['packed']['sha256']==TREE_HASH,'packed fixture')
    for k,ids,irqs in [('packed',[0,1,2,3],orig),('four_cpu0_pmu',[0,1,2,3],orig[:3]),('one_cpu0_pmu',[0],orig[:3]),('marked_irq',[0,1,2,3],marked)]:
        row = info[k]; need(row['compatible']==['xiaomi,mocha','nvidia,tegra124'] and row['model']==info['packed']['model'] and
              [c['reg'] for c in row['cpus']]==ids and all(not(c['release_address'] or c['enable_method']) for c in row['cpus']) and
              row['pmu_interrupt_cells']==irqs,'tree control: '+k)
    return blobs, info


def scenarios():
    base=(0,0xffffffff,STOCK,0); one='one_cpu0_pmu'; default=('packed',0,0); cpu0=(True,176,0x4011)
    def case(name, regs=base, alt=one, env=None, broken=False, expect=default, board=None):
        return name,regs,alt,env,broken,expect,board
    yield case('oem_in_r2',board=cpu0)
    yield case('marker_in_r0',regs=(MARKER,*base[1:]))
    yield case('other_r1',regs=(0,0x0badc0de,STOCK,0))
    yield case('null_r2',regs=(0,base[1],0,0))
    yield case('tags_hint_in_r2',regs=(0,base[1],0x10000100,0))
    yield case('unmapped_r2',regs=(0,base[1],0xdead0000,0))
    yield case('one_cpu_tree_in_r2',regs=(0,base[1],ALT,0),board=cpu0)
    yield case('alternate_in_r3',regs=(*base[:3],ALT))
    yield case('unrelated_environment',env='another_key=21000000')
    yield case('zero_environment_address',env='fdtcontroladdr=0')
    yield case('damaged_packed_with_valid_r2',broken=True,expect=('packed',0,-2))
    yield case('unaligned_explicit_override',env='fdtcontroladdr=21100001',expect=('unaligned',4,-2))
    yield case('oem_by_explicit_override',regs=(0,base[1],ALT,0),env='fdtcontroladdr=21000000',expect=('stock',4,0),board=(False,None,0x4011))
    for name,alt,perf in [('four_cpu_by_override','four_cpu0_pmu',176),('one_cpu_by_override',one,176),('marked_irq_by_override','marked_irq',184)]:
        yield case(name,alt=alt,env='fdtcontroladdr=21100000',expect=('alternate',4,0),board=(True,perf,0x4011))
    yield case('default_tree_wrong_chip',board=(False,None,0x3511))


def measure():
    stock=STOCK_DT.read_bytes(); need(len(stock)==84648 and sha(stock)==STOCK_HASH,'stock OS DT')
    profiles={}; paths=[]; results={}; total=dict(entries=0,relocations=0,publish_calls=0,installations=0,early_rejections=0)
    with tempfile.TemporaryDirectory(prefix='mocha-cpu-tree-') as temp:
        for label in PACKS:
            p=Pack(label); blobs,info=trees(p.tree,stock,Path(temp)); rows={}; tables={}
            for name,regs,alt,env,broken,expect,board in scenarios():
                vm=Machine(p,stock,blobs[alt]); row=vm.early(regs,env,broken,expect); total['entries']+=1
                trace=row.pop('call_path')
                if trace not in paths: paths.append(trace)
                row['call_path_index']=paths.index(trace); row['alternate_tree']=alt; rows[name]=row
                if expect[2]: total['early_rejections']+=1; need(board is None,'attempt after invalid header')
                if board is None: continue
                selected=expect[0]; tree=blobs[alt if selected=='alternate' else selected]
                ptr={'packed':p.s['_end'],'stock':STOCK,'alternate':ALT}[selected]
                row['relocation']=relocate(vm,selected,ptr,tree); total['relocations']+=1
                accepted,perf,hid=board; outcome,madt=publish(vm,tree,accepted=accepted,perf=perf,hid=hid)
                row['acpi']=outcome; total['publish_calls']+=1; total['installations']+=int(madt is not None)
                if name=='oem_by_explicit_override': need(outcome['hidrev_reads']==0,'OEM unexpectedly reached chip read')
                if name=='default_tree_wrong_chip': need(outcome['hidrev_reads']==1,'wrong chip rejection cause')
                if madt is not None: tables[name]=madt
            ref=tables['oem_in_r2']; marked=tables['marked_irq_by_override']
            need({k for k,v in tables.items() if v==ref}=={'oem_in_r2','one_cpu_tree_in_r2','four_cpu_by_override','one_cpu_by_override'},'four/one tables differ')
            diff=[i for i,(a,b) in enumerate(zip(ref,marked)) if a!=b]
            need(len(ref)==len(marked)==144 and diff==[9,64] and (ref[64],marked[64])==(176,184),'marked IRQ not isolated')
            for name in ('marker_in_r0','other_r1','null_r2','tags_hint_in_r2','unmapped_r2','one_cpu_tree_in_r2','alternate_in_r3'):
                for k in ('gd_writes','linear_environment','call_path_index','validated_header_at','entry_tree_reads','selection_tree_reads','return_signed'):
                    need(rows[name][k]==rows['oem_in_r2'][k],'register-only control changed '+k)
            profiles[label]=dict(**p.info,early_gd=hex(GD),trees=info,cases=rows,marked_madt_differing_offsets=diff); results[label]=tables
        need(results['field-v2']==results['cpu-console'],'variants published different MADTs')
    need(total==dict(entries=34,relocations=14,publish_calls=14,installations=10,early_rejections=4),'matrix coverage: '+str(total))
    field=json.loads((HERE.parent/'2026-12-03-passive-audio-trace.json').read_bytes()); v2=json.loads((HERE.parent/'2026-12-04-passive-audio-host-path.json').read_bytes())
    need(v2['image']['host_sha256']==PACKS['field-v2'][2] and [field['cpu'][k] for k in ('active_logical','madt_gicc_count','madt_enabled','scheduled_cpu0_ok')]==[1,1,1,True],'photo transcription')
    return dict(scope='Two packed ARM receivers; selected relocation blocks and passive ACPI installer. No complete boot, vendor entry capture, real EFI service, AP launch or target access.',
                counts=total,early_call_paths=paths,profiles=profiles,existing_field_cpu=dict(record='2026-12-03-passive-audio-trace.json',cpu=field['cpu']))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__); mode=parser.add_mutually_exclusive_group(); mode.add_argument('--record-new',action='store_true'); mode.add_argument('--verify',action='store_true')
    args=parser.parse_args(); report=measure(); receipt=HERE/'receipt.json'; data=(json.dumps(report,indent=2)+'\n').encode()
    if args.record_new:
        with receipt.open('xb') as f: f.write(data)
    elif args.verify: need(receipt.read_bytes()==data,'fresh receipt differs')
    else: print(data.decode())
    print('PASS:',report['counts'],'receipt SHA-256',sha(data))
