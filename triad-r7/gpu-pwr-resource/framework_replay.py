"""Exercise the recorded KMDF callback pointers with synthetic WDF delivery, never an OS."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import runpy
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from framework_build import ABI, CONFIG, GLOBALS, HERE, TABLE, build, require

HELPER = HERE.parent/'gpu-start-resources/replay.py'
require(sha256(HELPER.read_bytes()).hexdigest() == '27124cd33846f7737aaac397049a6b1f0f1d053678b00e158a3af8bb9a6dfd08',
        'changed Thumb calling harness')
rt = SimpleNamespace(**runpy.run_path(str(HELPER)))
LAYOUT = (448,304,305,202,72,20,24,32,28,24,20,8,12,16,3,1,1,4,12)
GLOB = 0x71010000
DEV = (0x71110000,0x71120000)
CP = (0x03000000,0x03100000)
ZERO = bytes(12)
BAD_STATE = 0xc0000184
PNP, ATTR = rt.OUT+64, rt.OUT+256
STUBS = {rt.CB:('count',304),rt.CB+4:('descriptor',305),rt.CB+8:('context',202)}


def memory_template(text):
    """Decode the actual compiled resource bytes. Returned CM flags are a model, not HAL output."""
    b = bytes.fromhex(text)
    require(b[-2:] == b'\x79\0' and (len(b)-2) % 12 == 0, 'invalid Memory32Fixed template')
    items = []
    for tag, size, rw, base, length in struct.iter_unpack('<BHBII',b[:-2]):
        require((tag,size) == (0x86,9) and rw in (0,1), 'unrecognized memory descriptor')
        items.append((base,length,1-rw))
    return items


def cm(address,length,flags):
    return struct.pack('<BBHQI',3,1,flags,address,length)


class Machine(rt.Thumb):
    def __init__(self, path):
        uc = rt.uc
        self.u = u = uc.Uc(uc.UC_ARCH_ARM,uc.UC_MODE_THUMB|uc.UC_MODE_LITTLE_ENDIAN)
        with rt.pefile.PE(str(path)) as pe:
            oh = pe.OPTIONAL_HEADER; base = oh.ImageBase
            require((pe.FILE_HEADER.Machine,oh.Magic,oh.AddressOfEntryPoint)==(0x1c4,0x10b,0) and
                    not any(oh.DATA_DIRECTORY[i].Size for i in (1,4,9,13)), 'unexpected linked framework image')
            self.sym = {s.name.decode():base+s.address for s in pe.DIRECTORY_ENTRY_EXPORT.symbols if not s.forwarder}
            require(set(self.sym)=={CONFIG,ABI,TABLE,GLOBALS} and self.sym[CONFIG]&1, 'unexpected framework exports')
            self.text = []
            u.mem_map(base,oh.SizeOfImage,uc.UC_PROT_READ); u.mem_write(base,pe.get_memory_mapped_image())
            for s in pe.sections:
                if s.Characteristics & 0x20000000:
                    require(not s.Characteristics&0x80000000,'writable executable section')
                    start = base+s.VirtualAddress
                    self.text.append((start,start+s.Misc_VirtualSize))
                    size = (max(s.SizeOfRawData,s.Misc_VirtualSize)+rt.PAGE-1)&-rt.PAGE
                    u.mem_protect(start,size,uc.UC_PROT_READ|uc.UC_PROT_EXEC)
            self.image_bounds = (base,base+oh.SizeOfImage)
        require(struct.unpack('<19I',u.mem_read(self.sym[ABI],76))==LAYOUT,'changed WDK callback layout')
        for a in (rt.DATA,rt.PROP,rt.IFR): u.mem_map(a,rt.PAGE,uc.UC_PROT_READ)
        for a in (*CP,rt.OUT,rt.STACK): u.mem_map(a,rt.PAGE,uc.UC_PROT_READ|uc.UC_PROT_WRITE)
        for a in (rt.CB,rt.STOP): u.mem_map(a,rt.PAGE,uc.UC_PROT_READ|uc.UC_PROT_EXEC)
        for addr, (_,slot) in STUBS.items():
            u.mem_write(addr,b'\x70\x47'); u.mem_write(rt.IFR+4*slot,rt.P32(addr|1))
        u.mem_write(self.sym[TABLE],rt.P32(rt.IFR)); u.mem_write(self.sym[GLOBALS],rt.P32(GLOB))
        u.hook_add(uc.UC_HOOK_CODE,self.dispatch,begin=rt.CB,end=rt.CB+8)
        self.states = [ZERO,ZERO]; self.events = []; self.totals = Counter()
        for page in CP: u.mem_write(page,b'\xa5'*(rt.PAGE-12)+ZERO)

    def word(self, addr):
        return struct.unpack('<I',self.u.mem_read(addr,4))[0]

    def configure(self):
        cases = {}; u = self.u
        seed = bytearray(b'\xa5'*rt.PAGE)
        records = bytearray(72); struct.pack_into('<I',records,0,72)
        struct.pack_into('<I',records,4,0x10101011)  # unrelated existing callback must survive
        seed[64:136] = records
        attrs = bytearray(32); struct.pack_into('<I',attrs,0,32)
        struct.pack_into('<II',attrs,12,1,1)  # InheritFromParent in both enum fields
        seed[256:288] = attrs
        for name, offset, args in [('missing_pnp',None,(0,ATTR)),('missing_attr',None,(PNP,0)),
                ('pnp_size',64,(PNP,ATTR)),('attr_size',256,(PNP,ATTR)),('prepare_taken',84,(PNP,ATTR)),
                ('release_taken',88,(PNP,ATTR)),('context_taken',284,(PNP,ATTR)),('size_override',280,(PNP,ATTR))]:
            pre = bytearray(seed)
            if offset is not None: struct.pack_into('<I',pre,offset,0x21)
            u.mem_write(rt.OUT,bytes(pre))
            status = self.call(CONFIG,args)
            require(status==rt.INVALID and not self.trace and u.mem_read(rt.OUT,rt.PAGE)==pre,'config rejection: '+name)
            cases[name] = hex(status)
        u.mem_write(rt.OUT,bytes(seed)); require(self.call(CONFIG,(PNP,ATTR))==0 and not self.trace,'configuration failed')
        self.ti = ti = self.word(ATTR+28)
        require(self.image_bounds[0]<=ti<=self.image_bounds[1]-20 and (self.word(ti),self.word(ti+8),self.word(ti+12))
                == (20,12,ti),'wrong private context type or size')
        prepare, release = self.word(PNP+20),self.word(PNP+24)
        require(prepare!=release and all(a&1 and any(lo<=a-1<hi for lo,hi in self.text) for a in (prepare,release)),
                'callbacks not distinct ARM Thumb functions in image')
        self.sym.update(prepare=prepare,release=release)
        expected = bytearray(seed); struct.pack_into('<II',expected,84,prepare,release); struct.pack_into('<I',expected,284,ti)
        require(u.mem_read(rt.OUT,rt.PAGE)==expected, 'configuration altered unrelated fields')
        require(self.call(CONFIG,(PNP,ATTR))==rt.INVALID and not self.trace and u.mem_read(rt.OUT,rt.PAGE)==expected,
                'second configuration altered existing records')
        cases['reconfigured'] = hex(rt.INVALID)
        u.mem_protect(rt.OUT,rt.PAGE,rt.uc.UC_PROT_READ)
        return dict(accepted=1,rejected=cases,context_bytes=12,callback_pointers_from_configured_records=True)

    def dispatch(self, u, addr, size, data):
        op,_ = STUBS[addr]; g,obj,arg = (u.reg_read(r) for r in rt.ARG[:3]); sp = u.reg_read(rt.ar.UC_ARM_REG_SP)
        require(g==GLOB and rt.STACK<=sp<=rt.SP and sp%8==0,'bad framework call ABI')
        if op=='context':
            require(arg==self.ti and obj==self.device,'context lookup mismatch')
            result = 0 if obj not in DEV else CP[DEV.index(obj)]+rt.PAGE-12
            self.trace.append('context')
        else:
            require(obj in self.lists and self.device in DEV,'unrecognized resource list or FDO')
            side,items,ptr = self.lists[obj]
            require(u.mem_read(CP[DEV.index(self.device)]+rt.PAGE-12,12)==ZERO, 'old assignment visible during prepare')
            self.trace.append(op+'_'+side)
            if op=='count': result = len(items)
            else:
                require(arg==0 and len(items)==1,'unexpected descriptor index')
                result = ptr
        u.reg_write(rt.ARG[0],result)

    def event(self,label,fn,device,args,status,want,trace):
        self.device = device
        value = self.call(fn,(device,*args))
        require(value==status and self.trace==trace, f'{label}: status={value:#x}, calls={self.trace}')
        if device in DEV:
            self.states[DEV.index(device)] = ZERO if not want else struct.pack('<QI',want,4)
        for i,page in enumerate(CP):
            require(self.u.mem_read(page,rt.PAGE)==b'\xa5'*(rt.PAGE-12)+self.states[i], label+': wrong per-device state')
        self.totals.update(self.trace)
        self.events.append(dict(case=label,callback=fn,status=f'0x{value:08x}',calls=list(self.trace),
            retained_starts=[hex(struct.unpack_from('<Q',b)[0]) for b in self.states]))

    def prepare(self,label,dev,items,target,want,status=0,*,raw_mode='',tr_mode='',bad_flags=False):
        pairs = [cm(*item) for item in items]; translations = [cm(target+4*i,n,0 if bad_flags else flags)
                                                               for i,(_,n,flags) in enumerate(items)]
        handles = [0x73000000+0x100*(len(self.events)+1)+i*0x10 for i in range(2)]
        self.lists = {}; trace=['context']
        for j,(side,descs,page,mode) in enumerate(zip(('raw','translated'),(pairs,translations),
                                                    (rt.DATA,rt.PROP),(raw_mode,tr_mode))):
            if mode=='empty': descs=[]
            ptr = page+rt.PAGE-len(descs)*16
            if descs: self.u.mem_write(ptr,b''.join(descs))
            self.lists[handles[j]]=(side,descs,0 if mode=='null_descriptor' else ptr)
        if not dev: trace=[]
        elif dev in DEV and raw_mode!='null_list' and tr_mode not in ('null_list','same_list'):
            trace+=['count_raw']
            if len(self.lists[handles[0]][1])==1:
                trace+=['count_translated']
                if len(self.lists[handles[1]][1])==1:
                    trace+=['descriptor_raw']
                    if raw_mode!='null_descriptor': trace+=['descriptor_translated']
        if raw_mode=='null_list': handles[0]=0
        if tr_mode=='null_list': handles[1]=0
        if tr_mode=='same_list': handles[1]=handles[0]
        self.event(label,'prepare',dev,handles,status,want,trace)


def run(work,wire):
    inputs={'candidate':memory_template(wire['fixture']['template_hex'])}
    inputs.update({k:memory_template(v['template_hex']) for k,v in wire['controls'].items()})
    require(inputs['candidate']==[(0x6000667c,4,1)] and set(inputs)=={'candidate','wrong_word','wrong_length','wrong_access','extra'},
            'not the independently compiled template family')
    with TemporaryDirectory(prefix='pwr5-callbacks-',dir=work) as tmp:
        a,b = Path(tmp)/'first',Path(tmp)/'repeat'; a.mkdir(); b.mkdir()
        compilation = build(a); require(build(b)==compilation and (a/'framework.dll').read_bytes()==(b/'framework.dll').read_bytes(),
                                      'framework ARM builds differ')
        m=Machine(a/'framework.dll'); config=m.configure(); da,db=DEV; good=inputs['candidate']
        first,other,moved=0x12801a000,0x2633450c0,0x37f000ffc
        m.prepare('A_start',da,good,first,first); m.prepare('B_start',db,good,other,other)
        m.event('A_release','release',da,(0xf0ab0000,),0,None,['context'])
        m.prepare('A_rebalanced',da,good,moved,moved)
        for k in ('wrong_word','wrong_length','wrong_access','extra'):
            m.prepare('compiled_'+k,da,inputs[k],first,None,rt.BAD)
            m.prepare('A_recover_'+k,da,good,moved,moved)
        for label,opts,status in [('raw_null_list',{'raw_mode':'null_list'},rt.INVALID),
                ('translated_null_list',{'tr_mode':'null_list'},rt.INVALID),('same_list',{'tr_mode':'same_list'},rt.INVALID),
                ('raw_count_zero',{'raw_mode':'empty'},rt.BAD),('translated_count_zero',{'tr_mode':'empty'},rt.BAD),
                ('raw_null_descriptor',{'raw_mode':'null_descriptor'},rt.BAD),
                ('translated_null_descriptor',{'tr_mode':'null_descriptor'},rt.BAD),('translated_writable',{'bad_flags':True},rt.BAD)]:
            m.prepare(label,da,good,moved,None,status,**opts)
            m.prepare('A_restore_'+label,da,good,moved,moved)
        m.prepare('unknown_FDO',0x7f001000,good,first,None,BAD_STATE)
        m.prepare('missing_FDO',0,good,first,None,BAD_STATE)
        m.event('B_release','release',db,(0xf0ab1230,),0,None,['context'])
        m.event('B_release_again','release',db,(0,),0,None,['context'])
        m.event('A_release_final','release',da,(0,),0,None,['context'])
        m.event('release_no_context','release',0x7f002000,(0,),BAD_STATE,None,['context'])
    return dict(build=compilation,identical_builds=2,configuration=config,events=m.events,
                callback_invocations=len(m.events),framework_calls=dict(m.totals),guarded_contexts=2,
                evidence='Synthetic raw and translated lists, paired by the replay. The real PnP manager, FDO binding, '
                         'OS arbitration and hardware are not present. No memory mapping or register IO.')
