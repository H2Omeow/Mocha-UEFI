"""Replay the two published ARM32 receivers, from the reset branch to the return of fdtdec_setup."""
import hashlib
import mmap
from pathlib import Path
import struct

import unicorn as uc
from unicorn import arm_const as arm

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT / 'build/windows-triad-r7'
STOCK_DT = ROOT / 'build/windows-avwifi-15035/wifi-board/miui-cn-board.dtb'
STOCK_HASH = '4a274221594e83fee7a721a69e3178f5a8c1474302eb948165f2166e78661f54'
TREE_HASH = '319a56983e1e3a3f7d1847f199becb19c38a8e78bbfda9d8d620032c69949063'
ENV_HASH = 'f50350b59ab7c22fb99ad454eec6acc8c1804423fdf50f18ad4a187e2dfccdbb'
PACKS = {
    'field-v2': ('audio-host-path-2', 'passive-board', '79aba4c268166f93c5be8091edf71b562d126641827d1041c29a4df8a653e3ff',
                 'bb47bad44cd5bc1385e5f66adaa16dc266def0bfa903c1d70d4fec635646cfab'),
    'cpu-console': ('cpu-identity-console-1', 'ram-passive-cpu-identity-1', '8bef76116173e3aa9d299a98ed89c033dc58455de6b1f9449a2b71264bca66df',
                    '9a7f63a3dfccbf67254a74e9fe0126166e9cbd4424cdc044e113ba0078a78f6c'),
}
STOCK, ALT, WORK, END = 0x21000000, 0x21100000, 0x22000000, 0x2200f000
GD, MARKER = 0x80aea090, 0x13578642
REG = [getattr(arm, 'UC_ARM_REG_R'+str(i)) for i in range(13)]
sha = lambda blob: hashlib.sha256(blob).hexdigest()
u32 = lambda blob, off=0: struct.unpack_from('<I', blob, off)[0]
page = lambda n: (n+4095) & -4096


def need(test, why):
    if not test:
        raise ValueError(why)


class Pack:
    def __init__(self, label):
        tag, mapdir, digest, nm_hash = PACKS[label]
        nm = (BUILD / mapdir / 'firmware.nm').read_bytes()
        need(sha(nm) == nm_hash, 'unrecognized symbol map')
        self.s = {n:int(a,16) for a,t,n in (row.split() for row in nm.decode().splitlines())}
        s = self.s
        start, lo, hi, end = (s[k] for k in ['_start','diagnostic_media','diagnostic_media_end','_end'])
        img = BUILD / ('ram-passive-'+tag) / ('mocha-triad-passive-'+tag+'.img')
        with img.open('rb') as file, mmap.mmap(file.fileno(),0,access=mmap.ACCESS_READ) as raw:
            need(len(raw) == 269516800 and sha(raw) == digest, 'unrecognized packed image')
            hdr = raw[:2048]
            length, load, rdsize, rdload, second, secondload, tags, pg, dt, unused = struct.unpack_from('<10I',hdr,8)
            need(hdr[:8] == b'ANDROID!' and (load,rdsize,second,tags,pg,dt) == (0x10008000,0,0,0x10000100,2048,0), 'Android header')
            need(hi-lo == 256<<20 and len(raw) == pg + ((length+pg-1)//pg)*pg, 'kernel / embedded disk bounds')
            treeoff = pg+end-start
            self.tree = raw[treeoff:pg+length]
            need(sha(self.tree)==TREE_HASH and struct.unpack_from('>II',self.tree)==(0xd00dfeed,28861), 'appended tree')
            self.head = raw[pg:pg+lo-start]
            self.tail = raw[pg+hi-start:pg+length]
        off = s['default_environment']-start
        env = self.head[off:self.head.index(bytes(2),off)+2]
        need(len(env)==3340 and sha(env)==ENV_HASH and not any(v.startswith(b'fdtcontroladdr=') for v in env.split(bytes(1))), 'early default env')
        self.info = dict(image_sha256=digest, map_sha256=nm_hash, kernel_bytes=length, header_load_hint=hex(load),
                         header_tags_hint=hex(tags), header_dt_bytes=dt, tree_file_offset=treeoff, tree_va=hex(end),
                         linked_entry=hex(start), tree_sha256=TREE_HASH, default_env_bytes=len(env), default_env_sha256=ENV_HASH)


class Machine:
    def __init__(self, pack, stock, alt):
        self.s, self.pack = pack.s, pack
        s = self.s
        m = self.m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
        m.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
        def load(addr,data,prot=uc.UC_PROT_ALL):
            m.mem_map(addr,page(len(data))); m.mem_write(addr,data); m.mem_protect(addr,page(len(data)),prot)
        load(s['_start'],pack.head); load(s['diagnostic_media_end'],pack.tail)
        # No RAM disk mapping, no devices, no untrusted physical pointer following.
        load(STOCK,stock,uc.UC_PROT_READ); load(ALT,alt,uc.UC_PROT_READ)
        m.mem_map(WORK,0x10000)
        m.reg_write(arm.UC_ARM_REG_CPSR,0xd3)
        self.phase = 'entry'
        self.reads = {k:{'packed':0,'stock':0,'alternate':0} for k in ('entry','select','relocate','board')}
        for key,a,n in [('packed',s['_end'],len(pack.tree)),('stock',STOCK,len(stock)),('alternate',ALT,len(alt))]:
            def watch(mu,access,addr,size,value,key):
                need(access==uc.UC_MEM_READ,'tree was changed: '+key)
                self.reads[self.phase][key] += 1
            m.hook_add(uc.UC_HOOK_MEM_READ|uc.UC_HOOK_MEM_WRITE,watch,key,begin=a,end=a+n-1)
        self.calls=[]
        def collect(name):
            def record(mu,pc,size,data): self.calls.append(name)
            self.on(name,record)
        for name in ['_start','reset','save_boot_params','save_boot_params_ret','_main','board_init_f_alloc_reserve',
                     'board_init_f_init_reserve','board_init_f','fdtdec_setup','env_get_hex','env_get','env_get_f',
                     'env_get_from_linear','fdtdec_prepare_fdt','fdt_check_header','fdtdec_board_setup']:
            collect(name)
        self.log=[]
        def console(name):
            def record(*args): self.log.append(self.string(args[0]).decode('ascii')); return 0
            self.stub(name,record)
        console('printf'); console('puts')

    def on(self,name,fn):
        a = self.s[name]; self.m.hook_add(uc.UC_HOOK_CODE,fn,begin=a,end=a)

    def reg(self,n): return self.m.reg_read(REG[n])
    def word(self,addr): return u32(self.m.mem_read(addr,4))
    def put(self,addr,n): self.m.mem_write(addr,struct.pack('<I',n))
    def string(self,addr):
        b=bytes(self.m.mem_read(addr,192)); need(0 in b,'missing terminator'); return b.split(bytes(1),1)[0]

    def stub(self,name,fn):
        def h(mu,pc,size,data):
            mu.reg_write(REG[0],fn(*(self.reg(i) for i in range(4))) & 0xffffffff)
            mu.reg_write(arm.UC_ARM_REG_PC,mu.reg_read(arm.UC_ARM_REG_LR))
        self.on(name,h)

    def execute(self,start,end,count):
        try:
            self.m.emu_start(start,end,count=count)
        except uc.UcError as e:
            raise ValueError(f'{e}; pc={self.m.reg_read(arm.UC_ARM_REG_PC):#x}; phase={self.phase}; calls={self.calls[-5:]}') from e
        need(self.m.reg_read(arm.UC_ARM_REG_PC)==end,'instruction budget exhausted')

    def early(self,registers,env,broken,expected):
        m,s = self.m,self.s
        if broken:
            m.mem_write(s['_end'],b'BAD!')  # Fault fixture in this private memory copy only.
        for i,val in enumerate(registers): m.reg_write(REG[i],val)
        self.captured=[]; self.linear=[]; self.gdwrites=[]; self.entrywrites=[]
        def at_select(mu,pc,size,data):
            need(self.reg(9)==GD and self.word(GD+0x24)==0 and self.word(GD+8)==0 and self.m.mem_read(GD+0x56,1)==b'\0','unexpected startup global data')
            self.phase='select'
            if env is not None:
                buf = env.encode('ascii')+bytes(2); mu.mem_write(WORK,buf)
                self.put(GD+0x2c,WORK); mu.mem_write(GD+0x56,b'\1')
        self.on('fdtdec_setup',at_select)
        def at_env(mu,pc,size,data):
            need(self.string(self.reg(0))==b'fdtcontroladdr' and self.reg(1)==0,'unexpected environment query')
        self.on('env_get_hex',at_env)
        def at_linear(mu,pc,size,data): self.linear.append(self.reg(0))
        self.on('env_get_from_linear',at_linear)
        def at_header(mu,pc,size,data): self.captured.append(self.reg(0))
        self.on('fdt_check_header',at_header)
        def store(mu,access,addr,width,value,data):
            if self.phase=='select': self.gdwrites.append((addr-GD,width,value))
        for off in [8,0x78]: m.hook_add(uc.UC_HOOK_MEM_WRITE,store,begin=GD+off,end=GD+off+3)
        def flag(mu,access,addr,width,value,data): self.entrywrites.append([width,value])
        m.hook_add(uc.UC_HOOK_MEM_WRITE,flag,begin=s['from_spl'],end=s['from_spl'])
        # Stop just as fdtdec_setup returns to its real caller, before later board/IO init.
        self.execute(s['_start'],s['board_init_f']+0x2c,300000)
        dest,src,ret = expected
        ptr = {'packed':s['_end'],'stock':STOCK,'alternate':ALT,'unaligned':ALT+1}[dest]
        writes=[(8,4,s['_end']),(0x78,4,0)] + ([(8,4,ptr),(0x78,4,4)] if src==4 else [])
        need(self.gdwrites==writes and (self.word(GD+8),self.word(GD+0x78),self.reg(0))==(ptr,src,ret & 0xffffffff),'selected tree/status/write sequence')
        need(self.entrywrites==[[1,int(registers[0]!=MARKER)]] and int(m.mem_read(s['from_spl'],1)[0])==self.entrywrites[0][1], 'entry marker flag')
        need(self.linear==[s['default_environment'] if env is None else WORK], 'wrong environment source')
        need(self.captured==([] if dest=='unaligned' else [ptr]) and self.calls.count('fdtdec_board_setup')==int(not ret),'header/board check')
        need(not any(self.reads['entry'].values()),'incoming tree dereferenced on entry')
        need({k for k,v in self.reads['select'].items() if v}==(set() if dest=='unaligned' else {dest}),'tree selection read another input')
        return dict(registers=[hex(i) for i in registers],from_spl=self.entrywrites[0][1],linear_environment=hex(self.linear[0]),
                    synthetic_environment=env,damaged_packed_copy=broken,call_path=list(self.calls),gd_writes=[[hex(GD+o),w,hex(v)] for o,w,v in writes],
                    validated_header_at=[hex(a) for a in self.captured],selected=dest,gd_source=src,return_signed=ret,
                    entry_tree_reads=dict(self.reads['entry']),selection_tree_reads=dict(self.reads['select']),selection_console=list(self.log))
