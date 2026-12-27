#!/usr/bin/python3
"""Run the host-built C and its Windows ARMNT instructions on disjoint ordinary arrays."""
import argparse
import ctypes as ct
import json
from pathlib import Path
import struct
import tempfile

import unicorn as uc
from unicorn import arm_const as rg

from get_inputs import CACHE, HERE, collect, digest, require
from verify import ARGS, DATA, END, STACK, STOP, Thumb, build, changed

NAME = 'mocha_ctx_surface'
CAP = 28160
CANARY = 19
FEC, GPC, DST = 0x6100000, 0x6200000, 0x6300000
# Stock ROM source spans and destinations, independent of the C implementation.
ROWS = [('FECS boot',1,16,136,0), ('FECS code',0,260,15255,256),
        ('FECS data',0,15515,1916,15616), ('GPCCS boot',2,16,136,17664),
        ('GPCCS code',0,17431,8058,17920), ('GPCCS data',0,25489,1796,26112)]

def expected(files):
    b = bytearray(CAP)
    for _, source, start, size, dest in ROWS:
        span = files[source][start:start+size]
        require(len(span) == size, 'bad reference span')
        b[dest:dest+size] = span
    return bytes(b)

class Input(ct.Structure):
    _fields_ = [('net',ct.c_void_p), ('fecs',ct.c_void_p), ('gpccs',ct.c_void_p),
                ('net_bytes',ct.c_uint32), ('fecs_bytes',ct.c_uint32), ('gpccs_bytes',ct.c_uint32)]

class Host:
    def __init__(self, path):
        self.lib = ct.CDLL(str(path)); self.fn = getattr(self.lib,NAME)
        self.fn.argtypes = [ct.POINTER(Input),ct.c_void_p,ct.c_uint32]; self.fn.restype = ct.c_uint32

    def call(self, files, capacity, sentinel, absent):
        source = [ct.create_string_buffer(raw) for raw in files]
        args = Input(*[None if absent == i else ct.addressof(b) for i,b in enumerate(source)], *map(len,files))
        dst = ct.create_string_buffer(sentinel)
        n = self.fn(None if absent == 'in' else ct.byref(args),
                    None if absent == 'out' else ct.byref(dst,CANARY), capacity)
        require(all(v.raw[:-1] == f for v,f in zip(source,files)), 'host modified input')
        return n,dst.raw[:len(sentinel)]

class Arm(Thumb):
    def __init__(self, path):
        super().__init__(path,(NAME,))
        for addr in (FEC,GPC): self.u.mem_map(addr,0x1000,uc.UC_PROT_READ)
        self.u.mem_map(DST,0x8000,uc.UC_PROT_READ | uc.UC_PROT_WRITE)

    def call(self, files, capacity, sentinel, absent):
        u = self.u; src = []
        for i,(raw,limit) in enumerate(zip(files,(END,FEC+4096,GPC+4096))):
            if raw: u.mem_write(limit-len(raw),raw)
            src.append(0 if absent == i else limit-len(raw))
        u.mem_write(DATA,struct.pack('<6I',*src,*map(len,files)))
        dest = DST+0x8000-len(sentinel); u.mem_write(dest,sentinel)
        u.reg_write(ARGS[0],0 if absent == 'in' else DATA)
        u.reg_write(ARGS[1],0 if absent == 'out' else dest+CANARY)
        u.reg_write(ARGS[2],capacity); u.reg_write(rg.UC_ARM_REG_SP,STACK+0x7ff8); u.reg_write(rg.UC_ARM_REG_LR,STOP|1)
        u.emu_start(self.sym[NAME]|1,STOP,count=1400000)
        require(u.reg_read(rg.UC_ARM_REG_PC)==STOP and u.reg_read(rg.UC_ARM_REG_SP)==STACK+0x7ff8,'did not return normally')
        return u.reg_read(ARGS[0]),bytes(u.mem_read(dest,len(sentinel)))

def run(cache):
    info = collect(cache); stock = tuple((cache/'stock'/n).read_bytes() for n in ('NETB_img.bin','fecs.bin','gpccs.bin'))
    net,f,g = stock; labels = {}; reference = expected(stock)
    with tempfile.TemporaryDirectory(prefix='mocha-ctx-ram-') as tmp:
        work = Path(tmp); other = work/'again'; other.mkdir()
        for path in (work,other): build(path,('mocha_fw.c','surface.c'),(NAME,))
        binary = (work/'layout.dll').read_bytes()
        require(binary == (other/'layout.dll').read_bytes(),'different ARMNT clean rebuild')
        machines = [Host(work/'host.so'),Arm(work/'layout.dll')]
        def check(label, files, ok, cap=CAP, absent=None):
            require(label not in labels and cap <= CAP+32,'bad test case'); labels[label] = ok
            sentinel = bytes([0xa5]) * (CANARY + cap + CANARY)
            want = sentinel[:CANARY] + expected(files) + sentinel[CANARY+CAP:] if ok else sentinel
            for m in machines:
                result, blob = m.call(files,cap,sentinel,absent)
                require(result == (CAP if ok else 0) and blob == want,type(m).__name__+' failed '+label)
        check('stock.exact_capacity',stock,True)
        check('stock.large_capacity_tail_preserved',stock,True,CAP+23)
        check('stock.reordered_region_descriptors',(net[:8]+net[20:32]+net[8:20]+net[32:],f,g),True)
        rb = bytearray(f); rb[149:152] = b'ABC'; rb[152:] = bytes([0xf3])*(len(rb)-152)
        check('synthetic.boot_copies_three_extra_file_bytes_not_remaining_padding',(net,bytes(rb),g),True)
        rn = bytearray(net)
        for last in (15514,25488): rn[last-1:last+2] = b'XYZ'
        check('synthetic.code_tails_do_not_consume_next_segment',(bytes(rn),f,g),True)
        for label,cap in [('capacity.zero',0),('capacity.first_only',256),('capacity.one_short',CAP-1)]:
            check(label,stock,False,cap)
        for i,role in enumerate(('net','fecs','gpccs')): check('missing.'+role,stock,False,absent=i)
        for key in ('in','out'): check('missing.'+key,stock,False,absent=key)
        for label,files in {
            'stock.roles_swapped':(net,g,f), 'stock.gpccs_as_fecs':(net,g,g),
            'stock.net_short':(net[:-1],f,g),'stock.fecs_short':(net,f[:148],g),
            'stock.gpccs_short':(net,f,g[:148]),'net.wrong_number':(changed(net,54909,16),f,g),
            'net.overlap':(changed(net,28,260),f,g),'fecs.nonstock_entry':(net,changed(f,12,0x4f01),g),
            'gpccs.nonstock_entry':(net,f,changed(g,12,0x2701)),
        }.items(): check(label,files,False)
        report = dict(commit=info['commit'], stock_files=info['stock'],
                      armnt=dict(sha256=digest(binary),identical_rebuild=True,exports=[NAME],entry=0,imports=0),
                      source_sha256={n:digest((HERE/n).read_bytes()) for n in ('surface.h','surface.c','mocha_fw.h','mocha_fw.c')},
                      surface_bytes=CAP,surface_sha256=digest(reference),
                      rows=[dict(role=role,source=('NETB_img.bin','fecs.bin','gpccs.bin')[src],file_offset=start,
                                 file_bytes=size,copy_after_word_padding=(size+3)&~3,surface_offset=dest,
                                 slot_bytes=([row[4] for row in ROWS]+[CAP])[i+1]-dest)
                            for i,(role,src,start,size,dest) in enumerate(ROWS)],
                      cases_per_architecture=len(labels), positive=sum(labels.values()),negative=len(labels)-sum(labels.values()),
                      scenarios=labels, tested=['host C','ARMNT Thumb emulated instructions'],
                      scope='Ordinary scratch memory; no loading/executing firmware, GPU access, DMA, Windows, files containing the assembled data, or images for the tablet.')
    return report

if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__); ap.add_argument('--cache',type=Path,default=CACHE)
    ap.add_argument('--record',type=Path,help='create new JSON receipt; default compares against shipped JSON')
    args = ap.parse_args(); result = run(args.cache); text = json.dumps(result,indent=2) + chr(10)
    if args.record:
        with args.record.open('x') as out: out.write(text)
    else: require((HERE/'surface.json').read_text() == text,'receipt mismatch')
    print(result['cases_per_architecture'],'cases per architecture;',result['surface_bytes'],'B;',result['surface_sha256'])
