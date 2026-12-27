"""Functional fixtures: expected outcomes are explicit, never derived from returned bytes."""
from collections import Counter
from caller import eq, SENTINEL
from layout import SNAP

CASES=[]

def case(name,kind,setup='online'):
    def add(f): CASES.append((name,kind,setup,f)); return f
    return add

ID='MW_F2_IDENTIFY'; EN='MW_F2_ENABLE'; FIFO='MW_F2_FIFO'
INVALID='STATUS_INVALID_DEVICE_REQUEST'; CONFIG='STATUS_DEVICE_CONFIGURATION_ERROR'
OFF={'st':'STATUS_DEVICE_NOT_READY','result':'MW_OFFLINE'}


def snapshot(h,**overrides):
    k=h.k
    s=dict(size=84,version=1,function=2,cccr_revision=0x32,io_enable=0x42,io_ready=0x42,interrupt_enable=3,
           common_pointer=0x1000,common_vendor=0x02d0,common_product=0x4354,function_pointer=0x1800,
           function_vendor=0x02d0,function_product=0x4354,chip_id=0,block_length=512,irq_resources=2,
           common_status=0,function_status=0,chip_status=k['MW_EMPTY'],bus_status=0,cccr_status=0)
    return dict(s,**overrides)


@case('identify-parent-and-public-status','positive')
def identify(h):
    h.control(ID,expect_parent=True); h.query(snapshot(h),outlen=100)


@case('matching-common-empty-F2-CIS','positive','prepared')
def function_empty(h):
    h.c.cis(2,0); h.d0(); h.query(snapshot(h,function_pointer=0,function_vendor=0,function_product=0,function_status=h.k['MW_EMPTY'])); h.control(ID,expect_parent=True)


@case('queue-before-prepare','negative','added')
def before(h):
    h.query(dict.fromkeys(SNAP,0)); h.control(ID,**OFF)


for name,fail,status in [('parent-query-fails','parent_status','STATUS_UNSUCCESSFUL'),('parent-type-invalid','parent_type',CONFIG),
                         ('no-SD-interface','interface','STATUS_UNSUCCESSFUL'),('not-function-two','function',CONFIG),
                         ('initialize-interface-fails','init','STATUS_UNSUCCESSFUL'),('set-block-fails','set_block','STATUS_UNSUCCESSFUL'),
                         ('readback-block-is-not-512','block_readback',CONFIG)]:
    @case(name,'negative','added')
    def prepare_fail(h,fail=fail,status=status):
        if fail=='function': h.c.function=1
        else: h.m.fail=fail
        h.prepare(status); h.control(ID,**OFF); eq(h.m.sd_refs,0,'failed prepare releases interface'); eq(h.c.count['cmd52'],0,'no D0 commands')


for name,modify,overrides in [
    ('common-vendor-mismatch',lambda c:c.cis(0,0x1000,bytes.fromhex('200434125443ff')),{'common_vendor':0x1234}),
    ('common-CIS-absent',lambda c:c.cis(0,0),{'common_pointer':0,'common_vendor':0,'common_product':0,'common_status':'MW_EMPTY'}),
    ('F2-product-mismatch',lambda c:c.cis(2,0x1800,bytes.fromhex('2004d0023412ff')),{'function_product':0x1234}),
    ('F2-malformed-MANFID',lambda c:c.cis(2,0x1800,bytes.fromhex('2003d00254ff')),{'function_vendor':0,'function_product':0,'function_status':'MW_FORMAT'}),
    ('last-CCCR-read-fails',lambda c:setattr(c.m,'fail','cccr_read'),{'interrupt_enable':0,'cccr_status':'MW_IO','bus_status':'STATUS_UNSUCCESSFUL'})]:
    @case(name,'negative','prepared')
    def reject_cis(h,modify=modify,overrides=overrides):
        modify(h.c); h.d0(CONFIG); h.query(snapshot(h,**{k:h.k[v] if isinstance(v,str) else v for k,v in overrides.items()})); h.control(ID,**OFF)


for name,settings,st,res in [
    ('user-cannot-call-internal',dict(mode='UserMode'),INVALID,SENTINEL),('wrong-internal-IOCTL',dict(code=0x222013),INVALID,SENTINEL),
    ('truncated-input',dict(inlen=539),INVALID,SENTINEL),('oversize-input',dict(inlen=541),INVALID,SENTINEL),
    ('null-Type3-buffer',dict(null_request=True),'STATUS_INVALID_PARAMETER',SENTINEL),('bad-size-field',dict(declared=536),'STATUS_INVALID_PARAMETER',SENTINEL),
    ('cancelled-online',dict(cancel=True),'STATUS_CANCELLED','MW_OFFLINE')]:
    @case(name,'negative')
    def gate(h,settings=settings,st=st,res=res): h.control(ID,st=st,result=res,**settings)


@case('public-status-short','negative')
def query_short(h): h.query(st='STATUS_BUFFER_TOO_SMALL',outlen=83)


@case('internal-code-on-public-queue','negative')
def query_other(h): h.query(st=INVALID,code=h.k['MW_F2_CALL'])


@case('unknown-operation','negative')
def unknown(h): h.control(99,st=INVALID,result='MW_OFFLINE')


for name,settings in [('FIFO-zero',dict(n=0)),('FIFO-unaligned',dict(n=3)),('FIFO-too-large',dict(n=32772)),('FIFO-null-data',dict(n=4,null_data=True)),
                      ('FIFO-TX-fixed',dict(n=4,write=1,inc=0)),('FIFO-RX-increment',dict(n=4,inc=1))]:
    @case(name,'negative')
    def invalid_fifo(h,settings=settings): h.control(FIFO,st=INVALID,result='MW_OFFLINE',**settings)


@case('FIFO-block-remainder','negative','enabled')
def block_remainder(h): h.control(FIFO,n=516,result='MW_RANGE')


for n in (4,64,512,1024,32768):
    for direction in ('tx','rx'):
        @case(f'FIFO-{direction}-{n}','positive','enabled')
        def transfer(h,n=n,direction=direction):
            tx=int(direction=='tx'); h.control(FIFO,n=n,write=tx,inc=tx,seed=79 if tx else 133,expect_bus=1,frames=1,rx_success=not tx)


for fail,direction,result,commands in [('pool','rx','MW_IO',0),('mdl','tx','MW_IO',0),('sd_io','tx','MW_IO',1),('sd_io','rx','MW_IO',1),
                                       ('removed','rx','MW_OFFLINE',1),('r5','rx','MW_IO',1),('r5_short','rx','MW_IO',1),
                                       ('short','rx','MW_IO',1),('short','tx','MW_IO',1)]:
    @case(f'FIFO-{direction}-{fail}','negative','enabled')
    def fail_fifo(h,fail=fail,direction=direction,result=result,commands=commands):
        h.m.fail=fail; tx=int(direction=='tx'); h.control(FIFO,n=1024,write=tx,inc=tx,result=result,expect_bus=commands,frames=commands)


@case('enable-delay-and-disable','positive')
def enable_disable(h):
    c=h.c; c.ready_delay=3; h.control(EN,write=1,expect_bus=6); eq(h.m.ms,3,'enable virtual ms'); eq(c.ioex_writes,[0x46],'preserve F1 and sibling bits')
    h.control(EN,write=1,expect_bus=2); c.ready_delay=0; h.control(EN,write=0,expect_bus=3); eq(c.ioex_writes,[0x46,0x42],'disable F2 only')


@case('enable-F2-without-F1-ready-timeout','negative')
def timeout(h):
    c=h.c; c.ready_mask=0xfd; c.sibling_on_ready=True; start=c.ready_reads
    h.control(EN,write=1,result='MW_TIMEOUT',expect_bus=3004); eq(c.ready_reads-start,3000,'3s F2 ready polls'); eq(h.m.ms,3000,'3s bounded virtual wait'); eq(c.ioex_writes,[0x46,0xc2],'rollback preserves sibling bits')


@case('enable-write-error-rollback','negative')
def enable_error(h):
    h.m.fail='enable_write_io'; h.control(EN,write=1,result='MW_IO',expect_bus=4); eq(h.c.ioex_writes,[0x46,0x42],'uncertain write rollback')


@case('enable-removal-no-rollback-IO','negative')
def enable_removed(h):
    h.m.fail='ready_removed'; start=len(h.c.direct_trace); h.control(EN,write=1,result='MW_OFFLINE',expect_bus=3)
    eq(h.c.direct_trace[start:],[(False,2),(True,2),(False,3)],'no further register IO after known removal')


@case('D0-exit-reentry-release','positive')
def power(h):
    h.exit(); h.control(FIFO,n=64,**OFF); h.d0(); h.control(ID,expect_parent=True); h.exit(final=True); h.release()
    h.control(EN,write=1,**OFF); h.control(FIFO,n=64,cancel=True,**OFF); eq(h.m.calls['SD.InterfaceDereference'],1,'single interface release')
    h.query(snapshot(h))  # Probe retains the last D0 snapshot, not an online flag.


@case('same-device-enable-TX-RX-disable-release','positive')
def bidirectional(h):
    h.control(EN,write=1,expect_bus=3)
    h.control(FIFO,n=1024,write=1,inc=1,seed=31,expect_bus=1,frames=1)
    h.control(FIFO,n=512,seed=87,expect_bus=1,frames=1,rx_success=True)
    h.control(EN,write=0,expect_bus=3); h.exit(final=True); h.release()
    h.control(FIFO,n=64,**OFF); eq(h.c.ioex_writes,[0x46,0x42],'lifecycle IOEx writes')
