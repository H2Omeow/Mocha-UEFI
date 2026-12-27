"""Execute the linked reserve/copy/GD switch blocks, then the passive board ACPI publisher."""
import struct
from uuid import UUID

from early import END, GD, REG, WORK, arm, need, sha, u32, uc

RAM, CAPACITY = 0x23000000, 0x30000
TABLE, BOX, RESULT, TIMER = [WORK+n for n in (0x4000,0x5000,0x6000,0x6100)]
HID = 0x70000804
ACPI = UUID('8868e871-e4f1-11d3-bc22-0080c73c8881').bytes_le
BEFORE_EBS = UUID('8be0e274-3970-4b44-80c5-1ab9502f3bfc').bytes_le
u64 = lambda b,i: struct.unpack_from('<Q',b,i)[0]


def relocate(vm, selected, source, tree):
    m,s = vm.m,vm.s
    need(vm.phase=='select' and vm.reg(0)==0 and vm.reg(9)==GD,'relocation without a valid selection')
    old = vm.word(GD+8); boardf = vm.word(GD+0x14)
    need(old==source and bytes(m.mem_read(old,len(tree)))==tree and struct.unpack_from('>I',tree,4)[0]==len(tree),'unexpected selection bytes')
    # Only the allocation ceiling and missing intermediate board init are modeled. Keep the actual GD/boardf.
    vm.phase='relocate'; top=RAM+CAPACITY-32; m.mem_map(RAM,CAPACITY)
    m.mem_write(RAM,bytes([0xa5])*CAPACITY); vm.put(GD+0x3c,top)
    start=s['board_init_f']; gd=(top-240)&~15; rounded=(len(tree)+31)&~31; dst=(gd-rounded)&~15
    vm.execute(start+0x2c8,start+0x31c,100)
    need((vm.word(GD+4),vm.word(GD+0x3c),vm.word(boardf),vm.word(boardf+4))==(gd,dst,dst,rounded),'packed reserve_global_data / reserve_fdt')
    copies=[]
    def copy(mu,pc,size,data): copies.append(tuple(vm.reg(i) for i in range(3)))
    vm.on('memcpy',copy)
    # reloc_fdt, setup_reloc and the real whole-gd memcpy. No board/device init between these blocks.
    vm.execute(start+0x4a8,start+0x4fc,900000)
    need(copies==[(dst,old,len(tree)),(gd,GD,240)],'incorrect memcpy arguments: '+str(copies))
    need(bytes(m.mem_read(dst,len(tree)))==tree and m.mem_read(gd,240)==m.mem_read(GD,240),'FDT or gd changed in transit')
    need(m.mem_read(dst-16,16)==bytes([0xa5])*16 and m.mem_read(dst+len(tree),rounded-len(tree))==bytes([0xa5])*(rounded-len(tree)), 'FDT copy outside declared extent')
    need({k for k,v in vm.reads['relocate'].items() if v}=={selected} and vm.word(gd+8)==dst,'incorrect relocation source')
    # Run the actual stack/GD switch; do not pretend to relocate code, set up hardware, or boot a guest.
    vm.execute(s['_main']+0x24,s['_main']+0x34,10)
    need(vm.reg(9)==gd and m.reg_read(arm.UC_ARM_REG_SP)==dst and vm.word(gd+0x78)==vm.word(GD+0x78), 'switch did not carry selected GD')
    return dict(selected=selected,source_address=hex(old),reserved_bytes=rounded,copied_bytes=len(tree),
                copied_sha256=sha(tree),gd_copy_bytes=240,new_gd=hex(gd),new_fdt=hex(dst),gd_source=vm.word(gd+0x78),
                source_reads=dict(vm.reads['relocate']),copy_ranges=[[hex(a),hex(b),n] for a,b,n in copies])


def publish(vm,tree,*,accepted,perf,hid=0x4011):
    m,s = vm.m,vm.s; vm.phase='board'
    ptr=vm.word(vm.reg(9)+8); need(bytes(m.mem_read(ptr,len(tree)))==tree,'board input is not relocated tree')
    m.mem_write(s['__bss_start'],bytes(s['__bss_end']-s['__bss_start']))
    # Independent synthetic inputs for the real board gate and EFI boundaries, not device observations.
    m.mem_map(HID&~4095,4096); vm.put(HID,hid); m.mem_protect(HID&~4095,4096,uc.UC_PROT_READ)
    vm.put(s['boot'],17); m.mem_write(s['mocha_touch_hw']+20,bytes((0x4a,0)))
    reads=[0,0]; allocations=[]; flushes=[]; events=[]; installed=[]; logs=len(vm.log); looked=[]
    def observe(mu,access,addr,width,value,idx):
        need(access==uc.UC_MEM_READ,'board wrote a read-only input')
        if idx==1: need((addr,width)==(HID,4),'unexpected peripheral access')
        reads[idx]+=1
    m.hook_add(uc.UC_HOOK_MEM_READ|uc.UC_HOOK_MEM_WRITE,observe,0,begin=ptr,end=ptr+len(tree)-1)
    m.hook_add(uc.UC_HOOK_MEM_READ|uc.UC_HOOK_MEM_WRITE,observe,1,begin=0x40000000,end=0x7fffffff)
    def pages(kind,typ,count,out):
        i=len(allocations); need(i<2 and (kind,typ,count)==(0,(9,0)[i],1),'unexpected EFI allocation')
        addr=(TABLE,BOX)[i]; allocations.append(typ); m.mem_write(out,struct.pack('<Q',addr)); return 0
    def get(guid,*_):
        need(bytes(m.mem_read(guid,16))==ACPI and not looked,'unexpected EFI lookup'); looked.append(1); return 0
    def install(guid,address,*_):
        need(bytes(m.mem_read(guid,16))==ACPI and address==TABLE and not installed,'unexpected EFI installation'); installed.append(address); return 0
    def event(kind,tpl,cb,ctx):
        sp=m.reg_read(arm.UC_ARM_REG_SP); group=vm.word(sp); out=vm.word(sp+4)
        need(cb==s['winprobe_timer_before_ebs'] and ctx==s['timer_probe_resources'] and out==TIMER and
             bytes(m.mem_read(group,16))==BEFORE_EBS and (kind,tpl)==(0x200,8),'event arguments')
        vm.put(out,WORK+0x6200); events.append(1); return 0
    def flush(lo,hi,*_): flushes.append((lo,hi)); return 0
    for name,fn in [('efi_allocate_pages',pages),('efi_get_configuration_table',get),('efi_install_configuration_table',install),
                    ('efi_create_event',event),('flush_dcache_range',flush)]: vm.stub(name,fn)
    vm.put(s['systab']+60,s['efi_boot_services']); m.mem_write(TABLE,bytes([0xa5])*8192)
    for i,v in enumerate((RESULT,TIMER,0)): m.reg_write(REG[i],v)
    m.reg_write(arm.UC_ARM_REG_LR,END); vm.execute(s['winprobe_install_acpi'],END,15000000); rc=vm.reg(0)
    need(looked==[1] and reads[0]>0 and not any(vm.reads['board'].values()),'board ignored relocated tree or read a source tree')
    row=dict(efi_status=hex(rc),tree_reads=reads[0],original_source_reads=dict(vm.reads['board']),hidrev=hex(hid),hidrev_reads=reads[1],
             page_types=allocations,before_ebs_events_registered=len(events),cache_flushes=[[hex(l),hex(h)] for l,h in flushes],
             installed=bool(installed),console_formats=vm.log[logs:])
    if not accepted:
        need(rc==0x80000003 and not (allocations or installed or events or flushes) and m.mem_read(TABLE,8192)==bytes([0xa5])*8192,
             'invalid board published ACPI'); return row,None
    need(rc==0 and reads[1]==1 and allocations==[9,0] and installed==[TABLE] and events==[1] and flushes==[(BOX,BOX+4096)],'ACPI publication')
    need(struct.unpack('<QQ',m.mem_read(RESULT,16))==(TABLE,BOX) and m.mem_read(BOX,4096)==bytes([0xff])*4+bytes(4092),'CPU0 parking/result')
    def sdt(a):
        need(TABLE<=a<=TABLE+4096-36,'SDT header outside allocated page'); n=vm.word(a+4)
        need(36<=n<=TABLE+4096-a,'SDT length'); blob=bytes(m.mem_read(a,n)); need(sum(blob)%256==0,'SDT checksum'); return blob
    rsdp=bytes(m.mem_read(TABLE,36)); need(rsdp[:8]==b'RSD PTR ' and rsdp[15]==2 and u32(rsdp,20)==36 and sum(rsdp[:20])%256==sum(rsdp)%256==0,'RSDP')
    r,x=sdt(u32(rsdp,16)),sdt(u64(rsdp,24)); ls=[n for n, in struct.iter_unpack('<I',r[36:])]
    need(r[:4]==b'RSDT' and x[:4]==b'XSDT' and ls==[n for n, in struct.iter_unpack('<Q',x[36:])],'root lists differ')
    tables=[sdt(n) for n in ls]; need([t[:4] for t in tables]==[b'FACP',b'APIC',b'GTDT',b'SSDT'],'wrong SDT list')
    f,madt=tables[:2]; dsdt=sdt(u32(f,40)); need(dsdt[:4]==b'DSDT' and u64(f,140)==u32(f,40) and f[129:131]==bytes(2),'DSDT / ARM boot flags')
    g,d=madt[44:120],madt[120:]; need(g[:2]==bytes((11,76)) and d[:2]==bytes((12,24)) and len(d)==24 and u64(d,8)==0x50041000 and d[20]==2,'not one GICC plus one GICD')
    need([u32(g,i) for i in (4,8,12,16,20)]==[0,0,1,1,perf] and [u64(g,i) for i in (24,32,68)]==[BOX,0x50042000,0],'unexpected CPU0 GICC')
    row.update(madt_sha256=sha(madt),dsdt_sha256=sha(dsdt),enabled_giccs=1,uid=0,interface=0,mpidr=0,performance_gsiv=perf,cpu0_parking_id=hex(vm.word(BOX)))
    return row,madt
