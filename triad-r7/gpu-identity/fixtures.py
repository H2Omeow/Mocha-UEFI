"""Call the private inspect_display Thumb code. Only Windows/COM calls are synthetic."""
import struct
from uuid import UUID

from test_arm import Machine, check, tile
from test_display import Graphics

BS = chr(92)
HID = 'ACPI'+BS+'MOCH0016'
ID = HID+BS+'A-PRIVATE-UID'
OTHER = 'ACPI'+BS+'OTHER'+BS+'0'
LINK = 'display-interface:Opaque#A_PRIVATE_TAG'
LUID = (0x12345601,0x87654321)
DG = UUID('62f1b2d2-ed5d-4d1f-8c57-32cb8cd110aa').bytes_le  # arbitrary class, opaque to the probe
PK = UUID('a45c254e-df1c-4efd-8020-67d146a850e0').bytes_le


def wide(s): return s.encode('utf-16-le')
def multi(*strings): return wide(chr(0).join(strings)+chr(0)*2)


class Model:
    def __init__(self,m,g,case):
        self.m,self.g,self.case = m,g,case
        self.scans=0; self.set_open=False; self.last=0
        self.view=1
        self.trace=[]
        for name,argc,fn in (
                ('CM_Get_Device_ID_List_SizeW',3,self.id_size),('CM_Get_Device_ID_ListW',4,self.ids),
                ('CM_Locate_DevNodeW',3,self.locate),('CM_Get_DevNode_PropertyW',6,self.prop),
                ('CM_Get_Device_IDW',4,self.canonical),('CM_Get_DevNode_Status',4,self.status),
                ('DisplayConfigGetDeviceInfo',1,self.ccd),('SetupDiCreateDeviceInfoList',2,self.create_set),
                ('SetupDiOpenDeviceInterfaceW',4,self.open_interface),('SetupDiGetDeviceInterfaceDetailW',6,self.detail),
                ('SetupDiDestroyDeviceInfoList',1,self.destroy),('GetLastError',0,lambda:self.last),('memcpy',3,self.copy)):
            m.api(name,argc,fn)

    def copy(self,dst,src,n): self.m.write(dst,self.m.read(src,n)); return dst
    def expect(self,c,msg): check(c,self.case+': '+msg)
    @property
    def node(self): return ID+('2' if self.case=='changed-instance' and self.view==2 else '')
    @property
    def dev(self): return 72 if self.case=='changed-devinst' and self.view==2 else 71
    @property
    def path(self): return LINK+('2' if self.case=='changed-link' and self.view==2 else '')
    @property
    def nodes(self):
        if self.case=='no-board': return multi(OTHER)
        if self.case=='duplicate-board': return multi(OTHER,self.node,self.node+'2')
        if self.case=='bad-id-list': return wide(self.node)
        return multi(OTHER,self.node)

    def id_size(self,out,kind,flags):
        self.expect(self.m.string(kind,True)=='ACPI' and flags==0x101,'non-present/non-ACPI enumeration')
        self.scans+=1; self.view=2 if self.g.mapped is False and 'removed_reason' in self.g.events else 1
        self.trace.append('board'+str(self.view))
        self.m.setword(out,65537 if self.case=='id-cap' else len(self.nodes)//2)
        return 0
    def ids(self,kind,buf,n,flags):
        self.expect(self.m.string(kind,True)=='ACPI' and flags==0x101 and 2*n==len(self.nodes),'ID list scope/length')
        if self.case=='churn' or (self.case=='retry' and self.scans==1): return 26
        self.m.write(buf,self.nodes); return 0
    def locate(self,out,ptr,flags):
        self.expect(flags==0,'not NORMAL locate'); name=self.m.string(ptr,True)
        self.expect(name in (OTHER,self.node,self.node+'2'),'wrong locate identity')
        if self.case=='vanished' and name!=OTHER: return 13
        self.m.setword(out,41 if name==OTHER else self.dev if name==self.node else self.dev+2); return 0
    def prop(self,d,key,ptype,buf,cb,flags):
        self.expect(self.m.read(key,16)==PK and flags==0 and self.m.word(cb)==8192,'wrong device property request')
        pid=self.m.word(key+16)
        self.expect(pid in (3,24),'unexpected property: '+str(pid))
        if pid==3:
            entries = ['ACPI'+BS+'OTHER'] if d==41 else ['ACPI'+BS+'VEN_MOCH&DEV_0016', HID.lower()]
            if self.case=='near-hid' and d!=41: entries[-1]=HID+'0'
            if self.case=='hidden-hid' and d!=41: entries=[HID+chr(0)*2+'trailing']
            data=multi(*entries); typ=0x2012
            if self.case=='wrong-property-type' and d!=41: typ=0x12
            if self.case=='short-hid-list' and d!=41: data=bytes(2)
            if self.case=='unreadable-foreign' and d==41: return 0x33
        else:
            self.expect(d!=41,'enumerator on unrelated node')
            data=wide(('PCI' if self.case=='wrong-enumerator' else 'acpi')+chr(0));typ=0x12
        self.m.setword(ptype,typ);self.m.setword(cb,len(data));self.m.write(buf,data);return 0
    def canonical(self,d,buf,n,flags):
        self.expect(d==self.dev and n==200 and flags==0,'canonical devinst/size')
        name=OTHER if self.case=='wrong-canonical' else self.node.lower()
        self.m.write(buf,wide(name+chr(0))); return 0
    def status(self,pstat,pprob,d,flags):
        self.expect(d==self.dev and flags==0,'status on foreign node')
        bad=self.case=='code-28' or (self.case=='lost-after-readback' and self.view==2)
        self.m.setword(pstat,0x400 if bad else 0 if self.case=='stopped' else 0xa)
        self.m.setword(pprob,28 if bad else 0); return 0
    def ccd(self,p):
        self.expect(struct.unpack('<5I',self.m.read(p,20))==(4,276,*LUID,0),'wrong name request or LUID')
        self.trace.append('ccd'+str(self.view))
        if self.case=='ccd-denied': return 5
        if self.case=='ccd-headless': return 50
        if self.case=='wrong-return-luid': self.m.setword(p+12,LUID[1]^1)
        dst=p+20
        if self.case=='unterminated-ccd': self.m.write(dst,wide('Z'*128))
        elif self.case=='empty-ccd': self.m.write(dst,bytes(2))
        else: self.m.write(dst,wide(self.path+chr(0)))
        return 0
    def create_set(self,cls,parent):
        self.expect((cls,parent)==(0,0) and not self.set_open,'set must be fresh/local, no assumed class')
        if self.case=='set-failure': self.last=8;return 0xffffffff
        self.set_open=True; return 0xabcdef
    def open_interface(self,h,path,flags,data):
        self.expect(h==0xabcdef and self.set_open and self.m.string(path,True)==self.path and flags==0 and
                    self.m.word(data)==28,'interface lookup must use exact opaque CCD path/no flags')
        self.trace.append('open'+str(self.view))
        if self.case=='missing-interface': self.last=1168;return 0
        self.data=data;self.m.write(data+4,DG)
        self.m.setword(data+20,0 if self.case=='inactive' else 5 if self.case=='removed-interface' else 3)
        return 1
    def detail(self,h,data,storage,cap,needed,owner):
        self.expect(h==0xabcdef and self.set_open and data==self.data and self.m.word(owner)==28 and
                    self.m.word(storage)==6 and cap==260,'invalid detail ABI or set')
        if self.case=='detail-error': self.last=122;return 0
        path=self.path.swapcase()
        if self.case=='path-prefix': path+='_trailer'
        if self.case=='lookalike-path': path+='#'+self.node
        raw=wide(path+chr(0));self.m.write(storage+4,raw)
        size=4+len(raw)
        if self.case=='detail-truncated': size-=2
        if self.case=='detail-odd': size-=1
        if self.case=='detail-oversized': size=cap+2
        if self.case=='detail-empty': size=2
        self.m.setword(needed,size)
        foreign=self.case=='foreign-path' or (self.case=='switched-owner' and self.view==2)
        self.m.setword(owner+20,41 if foreign else self.dev); self.trace.append('owner'+str(self.view)); return 1
    def destroy(self,h):
        self.expect(h==0xabcdef and self.set_open,'invalid/double cleanup'); self.set_open=False
        if self.case=='destroy-failure': self.last=6;return 0
        return 1


def released_counterexample(binary):
    m=Machine(binary); g=Graphics(m,'foreign-path',check); model=Model(m,g,'foreign-path')
    rc=m.call('inspect_display',1)
    check(rc==0 and 'draw.verified=local_nvidia_luid_and_16_pixels' in m.lines and
          not model.trace and g.draws==1 and g.surfaces['staging']==tile(16), 'release counterexample not reproduced')
    print('Held release accepted foreign-path fixture: rc=0, 16 pixels, zero board queries.')


def run_cases(binary):
    # Run the actual released enumerator/readback code with the source-only overlay.
    # Even successful fixtures have *no* Windows loader, shader compiler, GPU or board.
    refusals={
        'foreign-path':'foreign_interface_owner','path-prefix':'interface_path_mismatch',
        'lookalike-path':'interface_path_mismatch','missing-interface':'interface_lookup',
        'inactive':'interface_inactive','removed-interface':'interface_inactive','detail-error':'interface_detail',
        'detail-truncated':'interface_path_mismatch','detail-odd':'interface_detail_size',
        'detail-oversized':'interface_detail_size','detail-empty':'interface_detail_size',
        'set-failure':'interface_set','destroy-failure':'interface_cleanup',
        'no-board':'no_present_board','near-hid':'no_present_board',
        'duplicate-board':'ambiguous_board','wrong-enumerator':'not_acpi_enumerator',
        'wrong-property-type':'node_property_shape','short-hid-list':'hardware_ids_shape',
        'hidden-hid':'hardware_ids_shape','unreadable-foreign':'node_property','bad-id-list':'acpi_list_shape',
        'vanished':'present_locate','wrong-canonical':'canonical_mismatch','stopped':'board_not_started',
        'code-28':'board_problem','ccd-denied':'ccd_adapter_name','ccd-headless':'ccd_adapter_name',
        'wrong-return-luid':'ccd_header_changed','unterminated-ccd':'ccd_path_shape','empty-ccd':'ccd_path_shape',
        'id-cap':'list_capacity','churn':'list_churn'}
    late={'changed-instance':'binding_changed','changed-devinst':'binding_changed',
          'changed-link':'binding_changed','lost-after-readback':'board_problem','switched-owner':'foreign_interface_owner'}
    other={'two-local-nvidia':(2,'draw.skipped=ambiguous_nvidia_adapters'),
           'no-adapters':(2,'draw.skipped=no_local_nvidia'),'remote-software-only':(2,'draw.skipped=no_local_nvidia'),
           'mismatched-luid':(4,'draw.failure=adapter_mismatch'),
           'mismatched-vendor':(4,'draw.failure=adapter_mismatch'),
           'mismatched-device':(4,'draw.failure=adapter_mismatch'),
           'clear-only-readback':(4,'draw.failure=pixel_mismatch'),
           'corrupt-last-alpha':(4,'draw.failure=pixel_mismatch'),'device-removed':(4,'draw.failure=device_removed'),
           'inventory':(0,'dxgi.count=3 local_nvidia_count=1')}
    cases=['bound','retry',*refusals,*late,*other]
    for case in cases:
        m=Machine(binary); g=Graphics(m,case,check); model=Model(m,g,case)
        rc=m.call('inspect_display',int(case!='inventory'))
        success=case in ('bound','retry'); observed='draw.verified=board_luid_and_16_pixels' in m.lines
        model.expect(observed==success and not any('local_nvidia_luid_and_16_pixels' in l for l in m.lines),'false acceptance')
        model.expect(not model.set_open and not g.loaded and not g.mapped and not any(g.refs.values()),'unreleased resources')
        model.expect(not any('private' in l.lower() for l in m.lines),'private fixture path/ID logged')
        if success or case in late:
            model.expect(model.scans==(3 if case=='retry' else 2) and g.draws==1 and g.surfaces['staging']==tile(16),'wrong render or guard sequence')
            model.expect('board1' in model.trace and 'board2' in model.trace,'missing bracket around draw')
        if success:
            model.expect(rc==0 and model.trace[-1]=='owner2','post-readback full join absent')
        elif case in refusals or case in late:
            reason=(refusals|late)[case]
            model.expect(rc==(4 if case in late else 2) and any(l.startswith('draw.board_refusal='+reason+' ') for l in m.lines),
                         f'wrong refusal, rc={rc}, lines={m.lines}')
            if case in refusals: model.expect(g.loads==['dxgi.dll'] and not g.draws,'graphics work before join')
            if case=='churn': model.expect(model.scans==3,'retry was not bounded')
            if case=='code-28': model.expect('draw.board_refusal=board_problem code=0x0000001c' in m.lines,'lost problem code')
        else:
            want,marker=other[case]; model.expect(rc==want and any(l.startswith(marker) for l in m.lines),'lost original display guard')
            expected_scans=0 if case=='inventory' or marker.startswith('draw.skipped') else 1
            model.expect(model.scans==expected_scans,'wrong use of board guard')
    print(f'{len(cases)} ARM draw/identity cases passed ({len(refusals)} early gate refusals, {len(late)} post-readback refusals, {len(other)} existing display paths, 2 synthetic passes)')
