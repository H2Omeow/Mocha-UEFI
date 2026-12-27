"""Synthetic DMEM only: exact downstream oracle on valid inputs; local policy on rejects."""
import collections
import struct


def exercise(c, host, arm, ref, version):
    OK, EMPTY, SPACE, ARG, CAP, FRAME, VER = range(7)
    u32, swap, round4 = c.words, c.changed, c.rounded
    counts = collections.Counter(); rejects = []; pointer_cases = []
    statuses = collections.Counter()
    def test(op,d,s,l=None,arg=0,expect=None,oracle=False,label=None,rewind_at=None):
        got = host.call(op,d,s,l,arg); thumb = arm.call(op,d,s,l,arg)
        if got != thumb: raise ValueError('host/Thumb disagree: '+str((op,label)))
        result, mem, out = got
        if expect is not None: c.require(result==expect, str((label,op,result,expect)))
        if result != OK:
            c.require(mem==d and out==b'\xc7'*c.LENGTHS[op], 'partial output: '+str((op,label)))
        if op != 'tx': c.require(mem==d, 'input modified: '+op)
        if oracle:
            r,m,o = ref.call(op,d,s,l,arg)
            if rewind_at is not None:
                # Stock sets only the first two bytes. The native path clears
                # the other two; ignore only those two in the reference.
                c.require(result==OK and mem[rewind_at:rewind_at+4]==bytes((0,4,0,0)), 'rewind encoding')
                m=swap(m,rewind_at+2,bytes(2))
            c.require(got==(r,m,o), 'Linux differs: '+str((op,label,r,result,s.hex(),out.hex(),o.hex())))
            counts['linux_'+op]+=1
        if label: rejects.append(label)
        counts['paired_'+op]+=1; statuses[(op,result)]+=1
        return result, mem, out

    # Intentionally synthesized local byte offsets, not physical observations.
    D=2048; base=0x300; cap=128; lp=0x138
    rows=((0xa0,64,2),(lp,64,1),(0x200,32,0),(0x240,32,3),(base,cap,0))
    def init(dlen,desc,at,n=42,heap=(0x500,160)):
        d=bytes(((i*17+0x5b)&255) for i in range(dlen))
        f=bytes((7,n,0,0,0,0xe4))+struct.pack('<H',0xb765)
        for off,sz,ix in desc: f+=struct.pack('<HHBB',sz,off,ix,0xce)
        f+=struct.pack('<HH',*heap); c.require(len(f)==42,'fixture fields')
        if n==44: f+=b'\x99\x77'
        return swap(d,at,f)
    def sample(h,t,n=D): return u32(n,h,t)
    for n in (42,44):
        for at,head in ((base,base+44),(base+20,base+100),(base+72,base+12)):
            d=init(D,rows,at,n); _,_,l=test('init',d,sample(head,at),arg=version,expect=OK,oracle=True)
            c.require(l==u32(version,D,at+44,0xb765,0x500,160,*(i for row in rows for i in row)), 'INIT layout')
    sparse=(*rows[:2],(0,0,0),(0,0,0),rows[4]); d=init(D,sparse,base)
    test('init',d,sample(base+44,base),arg=version,expect=OK,oracle=True)
    high=(*rows[:4],(0xff80,128,0)); d=init(65536,high,0xffc8,heap=(0xfe00,128))
    test('init',d,sample(0xff88,0xffc8,65536),arg=version,expect=OK,oracle=True)
    d=init(D,rows,base); s=sample(base+44,base)
    _,_,layout=test('init',d,s,arg=version,expect=OK,oracle=True)
    # INIT local hardening. The upstream reader trusts its firmware; do not
    # run it on hostile sizes. Replay both compiled versions of our code.
    test('init',d,s,arg=16856675,expect=VER,label='v0 excluded')
    test('init',d,sample(base,base),arg=version,expect=EMPTY,label='INIT not published')
    test('init',d,sample(base+40,base),arg=version,expect=FRAME,label='short INIT publication')
    test('init',d,sample(base+44,base+1),arg=version,expect=CAP,label='unaligned cursor')
    test('init',d,sample(base+44,D),arg=version,expect=CAP,label='tail outside DMEM')
    test('init',d,sample(base+44,base,0x10004),arg=version,expect=CAP,label='capture exceeds v1 envelope')
    test('init',d,sample(base+44,base,0),arg=version,expect=CAP,label='empty envelope')
    for off,blob,st,why in (
        (0,b'\x03',FRAME,'wrong INIT unit'),(1,b'\x00',FRAME,'zero INIT length'),
        (1,b'\x24',FRAME,'v0-sized INIT'),(1,b'\x29',FRAME,'short v1'),(1,b'\xff',FRAME,'oversized v1'),
        (4,b'\x01',FRAME,'wrong INIT type'),(8,u32(0),CAP,'missing HPQ'),
        (10,b'\xa1\x00',CAP,'unaligned descriptor'),(16,b'\xb0\x00',CAP,'LPQ overlaps HPQ'),
        (18,b'\x02',CAP,'aliased command indices'),(32,b'\x20\x00',CAP,'INIT cannot fit MSG'),
        (34,b'\xc0\x07',CAP,'MSG extends beyond capture'),(38,b'\x40\x01',CAP,'heap intersects LPQ'),
        (38,b'\xa0\x07',CAP,'heap extends beyond capture')):
        test('init',swap(d,base+off,blob),s,arg=version,expect=st,label=why)
    near=D-24; dshort=swap(d,near,d[base:base+24]);test('init',dshort,sample(base,near),arg=version,expect=FRAME,label='truncated DMEM high leg')
    outside=init(D,rows,base-4);test('init',outside,sample(base+44,base-4),arg=version,expect=CAP,label='INIT outside its advertised MSG')
    # All message sizes accepted from real-unit range, including non-word sizes.
    def frame(n,seed=7): return bytes((1+(seed%34),n,0xb2,seed&255))+bytes((i*7+seed)&255 for i in range(n-4))
    blank=bytes(((i*13+17)&255) for i in range(D)); end=base+cap
    for n in range(4,45):
        wire=frame(n,n); step=round4(n)
        for at,head in ((base,base+step),(base+64,base+8)):
            mem=swap(blank,at,wire)
            _,_,o=test('rx',mem,sample(head,at),layout,expect=OK,oracle=True)
            c.require(o==u32(at+step,n)+wire+bytes(44-n),'raw frame bytes')
        at=end-4; mem=swap(swap(blank,base,wire),at,bytes((0,4,0xb5,0xa9)))
        _,_,o=test('rx',mem,sample(base+step,at),layout,expect=OK,oracle=True)
        c.require(o==u32(base+step,n)+wire+bytes(44-n),'rewound frame bytes')
    # One consistent snapshot, threaded tail: consume two frames, then empty.
    one,two=frame(7),frame(11); mem=swap(swap(blank,base,one),base+8,two);tail=base;head=base+20
    for expected in (OK,OK,EMPTY):
        _,_,o=test('rx',mem,sample(head,tail),layout,expect=expected,oracle=True)
        if expected==OK: tail=c.value(o)
    good=swap(blank,base,frame(8)); rs=sample(base+8,base)
    for at,head,wire,why in ((base,base+4,frame(8),'short published payload'),
        (base,base+4,bytes((3,0,0,1)),'zero response size'),(base,base+4,bytes((3,3,0,1)),'short response header'),
        (base,base+64,frame(45),'over-large response struct'),(base,base+8,bytes((0xfe,4,0,1)),'simulator unit'),
        (base,base+8,bytes((0x23,4,0,1)),'reserved unit'),(end-8,base+4,frame(8),'payload consumes rewind reservation'),
        (base,base+8,bytes((0,4,1,2)),'rewind in low leg'),(end-4,base,bytes((0,4,1,2)),'rewind without next record'),
        (end-4,base+8,bytes((0,8,1,2)),'rewind wrong size')):
        test('rx',swap(good,at,wire),sample(head,at),layout,expect=FRAME,label=why)
    double=swap(swap(good,end-4,bytes((0,4,1,2))),base,bytes((0,4,0,0)))
    test('rx',double,sample(base+8,end-4),layout,expect=FRAME,label='second rewind instead of frame')
    test('rx',good,sample(end,base),layout,expect=CAP,label='head at exclusive ring end')
    test('rx',good,rs,swap(layout,4,u32(D-4)),expect=CAP,label='layout from different DMEM extent')
    test('rx',good,rs,swap(layout,0,u32(0)),expect=CAP,label='unrecognized layout')
    test('rx',good,rs,swap(layout,24+12+8,u32(256)),expect=CAP,label='invalid stored physical index')
    # Exhaust all cursor pairs in each LPQ. A second expected write checks
    # every byte, including deterministic padding and no writes off the ring.
    for sz in (8,12,16,20,28,32,64,88):
        q=(*rows[:1],(lp,sz,1),*rows[2:]); initbuf=init(D,q,base)
        _,_,l=test('init',initbuf,s,arg=version,expect=OK,oracle=True)
        for h in range(lp,lp+sz,4):
            for t in range(lp,lp+sz,4):
                seq=(h*3+t*7)&255; a=h; wr=None
                if h>=t and h+8>lp+sz-4: a=lp;wr=h
                can=(5<=sz//2 and ((h<t and h+8<t) or (h>=t and ((wr is None) or lp+8<t))))
                status,mem,o=test('tx',blank,sample(h,t),l,seq,OK if can else SPACE,True,rewind_at=wr if can else None)
                if status==OK:
                    expected=blank if wr is None else swap(blank,wr,bytes((0,4,0,0)))
                    expected=swap(expected,a,bytes((0x12,5,3,seq,1,0,0,0)))
                    c.require(o==u32(a+8) and mem==expected, 'command changed wrong bytes')
                    counts['tx_wrapped' if wr is not None else 'tx_linear']+=1
                else: counts['tx_full_or_too_small']+=1
    ts=sample(lp,lp)
    for seq in (0,1,127,255): test('tx',blank,ts,layout,seq,OK,True)
    test('tx',blank,ts,layout,256,ARG,label='sequence wider than wire')
    test('tx',blank,ts,layout,0xffffffff,ARG,label='sequence overflow')
    test('tx',blank,sample(lp-4,lp),layout,0,CAP,label='LPQ head below start')
    test('tx',blank,sample(lp,lp+64),layout,0,CAP,label='LPQ tail at exclusive end')
    test('tx',blank,sample(lp+1,lp),layout,0,CAP,label='unaligned LPQ head')
    # Capacity, capture and cursor are caller-owned; the ARM ABI receives a
    # fifth parameter on the stack. Check null, alignment, wrap and aliasing.
    for op,img,sm,l,arg,idx,key in (
        ('init',d,s,None,version,0,'null'),('init',d,s,None,version,1,'null'),('init',d,s,None,version,3,'null'),
        ('init',d,s,None,version,0,'near32'),('init',d,s,None,version,3,'near32'),('init',d,s,None,version,3,'data'),
        ('init',d,s,None,version,3,'sample'),('rx',good,rs,layout,0,3,'layout'),('rx',good,rs,layout,0,3,'out+1'),
        ('rx',good,rs,layout,0,2,'null'),('rx',good,rs,layout,0,3,'data'),('rx',good,rs,layout,0,1,'data+1'),
        ('tx',blank,ts,layout,0,0,'null'),('tx',blank,ts,layout,0,1,'null'),('tx',blank,ts,layout,0,2,'null'),
        ('tx',blank,ts,layout,0,4,'null'),('tx',blank,ts,layout,0,4,'data'),('tx',blank,ts,layout,0,4,'sample'),
        ('tx',blank,ts,layout,0,4,'layout'),('tx',blank,ts,layout,0,0,'sample'),('tx',blank,ts,layout,0,0,'layout')):
        result,mem,o=arm.call(op,img,sm,l,arg,override=(idx,key))
        c.require(result==ARG and mem==img and o==b'\xc7'*c.LENGTHS[op],str((op,idx,key)))
        pointer_cases.append(f'{op}:{idx}:{key}')
    return dict(paired_cases=sum(counts['paired_'+op] for op in c.NAMES),
                linux_reference_cases=sum(counts['linux_'+op] for op in c.NAMES), counts=dict(counts),
                arm_pointer_cases=pointer_cases, local_negative_cases=rejects,
                statuses={f'{op}:{st}':n for (op,st),n in sorted(statuses.items())})
