#!/usr/bin/python3
"""Build and execute the ordinary-memory GK20A entry stager; never opens a device."""
import argparse
from collections import Counter
import ctypes as ct
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

import reference as linux

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'gpu-r6/firmware-format'))
from verify import ARGS, CC, DATA, END, LD, OUT, STACK, STOP, Thumb, rg

NAME = 'mocha_gp_stage'
ADMIT = 'mocha_gp_admit'
OK, ARG, LAYOUT, SPACE, RANGE = range(5)
PAGE = bytes((0x97 + 37*i) & 255 for i in range(4096))
SHADOW, PLAN = 19, 4080  # Unaligned byte shadow; naturally aligned plan.
SP = STACK + 0x7fe0
SAVED = [getattr(rg, 'UC_ARM_REG_R'+str(i)) for i in range(4, 12)]
PINS = [(0x44000000 | (i*0x10101)) for i in range(len(SAVED))]

def need(ok, message):
    if not ok:
        raise ValueError(message)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def pack(*words):
    return struct.pack('<' + 'I'*len(words), *words)

def build(work):
    work.mkdir()
    flags = ['-std=c11', '-Wall', '-Wextra', '-Werror', '-Wpedantic']
    src = HERE / 'gpfifo.c'
    subprocess.run(['gcc', *flags, '-O2', '-fPIC', '-shared', '-fsanitize=undefined',
                    '-fno-sanitize-recover=all', src, '-o', 'host.so'], cwd=work, check=True)
    subprocess.run([CC, '--target=thumbv7-pc-windows-msvc', '-mcpu=cortex-a15', '-mfpu=none',
                    '-mno-unaligned-access', '-mno-incremental-linker-compatible', '-ffreestanding',
                    '-isystem', ROOT/'.deps/wdk-rs5/VC/14.15.26726/include', *flags, '-Os',
                    '-c', src, '-o', 'gpfifo.obj'], cwd=work, check=True)
    subprocess.run([LD, '/dll', '/noentry', '/machine:arm', '/nodefaultlib', '/timestamp:0',
                    '/subsystem:console,10.0', '/base:0x10000000', '/out:stage.dll',
                    '/export:'+NAME, '/export:'+ADMIT, 'gpfifo.obj'], cwd=work, check=True)
    products = [(work/n).read_bytes() for n in ('gpfifo.obj', 'stage.dll')]
    machine, _, stamp = struct.unpack_from('<HHI', products[0])
    need((machine, stamp) == (0x1c4, 0), 'expected timestamp-zero ARMNT COFF')
    return products

class Native:
    def __init__(self, work):
        lib = ct.CDLL(str(work/'host.so'))
        self.fn = getattr(lib, NAME)
        self.admission = getattr(lib, ADMIT)
        self.admission.argtypes = [ct.c_void_p, ct.c_uint32]
        self.admission.restype = ct.c_int
        self.fn.argtypes = [ct.c_void_p,ct.c_uint32,ct.c_void_p,ct.c_void_p,ct.c_uint32,ct.c_void_p]
        self.fn.restype = ct.c_int

    def admit(self, ring, users):
        b = ct.create_string_buffer(pack(*ring)) if ring else None
        status = self.admission(b, users)
        need(not ring or b.raw[:-1] == pack(*ring), 'admission modified captured ring')
        return status

    def run(self, size, r, b, count, null):
        page = ct.create_string_buffer(PAGE, len(PAGE))
        ring = ct.create_string_buffer(r, len(r))
        batch = ct.create_string_buffer(b, len(b))
        pointers = [ct.addressof(page)+SHADOW, ct.addressof(ring), ct.addressof(batch), ct.addressof(page)+PLAN]
        if null is not None:
            pointers[null] = 0
        d, ri, ba, pl = pointers
        status = self.fn(d, size, ri, ba, count, pl)
        need(ring.raw == r and batch.raw == b, 'native modified an input')
        return status, page.raw

class Arm:
    def __init__(self, work):
        self.image = Thumb(work/'stage.dll', [NAME, ADMIT])

    def admit(self, ring, users):
        u = self.image.u
        if ring:
            u.mem_write(DATA, pack(*ring))
        u.reg_write(ARGS[0], DATA if ring else 0)
        u.reg_write(ARGS[1], users)
        for reg, value in zip(SAVED, PINS):
            u.reg_write(reg, value)
        u.reg_write(rg.UC_ARM_REG_SP, SP)
        u.reg_write(rg.UC_ARM_REG_LR, STOP | 1)
        u.emu_start(self.image.sym[ADMIT] | 1, STOP, count=512)
        need(u.reg_read(rg.UC_ARM_REG_PC) == STOP and u.reg_read(rg.UC_ARM_REG_SP) == SP and
             [u.reg_read(reg) for reg in SAVED] == PINS, 'ARMNT admission ABI/return mismatch')
        need(not ring or bytes(u.mem_read(DATA, 12)) == pack(*ring), 'ARMNT admission changed captured ring')
        return u.reg_read(ARGS[0])

    def run(self, size, r, b, count, null):
        m, u = self.image, self.image.u
        u.mem_write(OUT, PAGE)
        u.mem_write(DATA, r)
        ba = END-len(b)  # No mapped memory beyond the last input word.
        u.mem_write(ba, b)
        pointers = [OUT+SHADOW, DATA, ba, OUT+PLAN]
        if null is not None:
            pointers[null] = 0
        d, ri, ba, pl = pointers
        for reg, value in zip(ARGS, (d, size, ri, ba)):
            u.reg_write(reg, value)
        for reg, value in zip(SAVED, PINS):
            u.reg_write(reg, value)
        u.mem_write(SP, pack(count, pl))
        u.reg_write(rg.UC_ARM_REG_SP, SP)
        u.reg_write(rg.UC_ARM_REG_LR, STOP | 1)
        u.emu_start(m.sym[NAME] | 1, STOP, count=160000)
        need(u.reg_read(rg.UC_ARM_REG_PC) == STOP and u.reg_read(rg.UC_ARM_REG_SP) == SP and
             [u.reg_read(reg) for reg in SAVED] == PINS, 'ARMNT ABI/return mismatch')
        need(bytes(u.mem_read(DATA,len(r))) == r and bytes(u.mem_read(END-len(b),len(b))) == b,
             'ARMNT stager changed an input')
        return u.reg_read(ARGS[0]), bytes(u.mem_read(OUT, len(PAGE)))

# A walking oracle (no mask-subtraction formula): identify the physically free
# slots one by one, reserving the last slot before GET to distinguish empty/full.
def available(slots, get, put):
    free = []
    while True:
        n = (put + 1) % slots
        if n == get:
            return free
        free.append(put)
        put = n

class Suite:
    def __init__(self, machines, reference):
        self.machines, self.reference = machines, reference
        self.stats = Counter()
        self.results = Counter()
        self.oracle = Counter()
        self.details = {}
        self.stream = hashlib.sha256()

    def check(self, group, ring, batch, expected, *, capacity=None, count=None, null=None, label=None):
        slots, get, put = ring
        size = (8*slots+5 if capacity is None else capacity)
        count = len(batch) if count is None else count
        response = bytearray(PAGE)
        encoded_slots = []
        if expected == OK:
            indices = available(slots, get, put)
            need(0 < count <= len(indices) and count == len(batch), 'bad successful fixture')
            for i, (lo, hi, words) in zip(indices, batch):
                # Build the little-endian 64-bit entry, not the target's pair of stores.
                raw = ((words << 42) | (hi << 32) | lo).to_bytes(8, 'little')
                pair = (ct.c_uint32 * 2)()
                self.reference.ref_entry(lo, hi, words, pair)
                need(pack(*pair) == raw, 'Linux entry oracle differs')
                self.oracle['encoded_entries'] += 1
                response[SHADOW+8*i:SHADOW+8*(i+1)] = raw
                encoded_slots.append(i)
            cursor = (indices[count-1] + 1) % slots
            response[PLAN:PLAN+8] = pack(cursor, len(indices)-count)
        if expected in (OK, SPACE):
            oracle = self.reference
            total = len(available(slots, get, put))
            need(oracle.ref_free(slots, get, put) == total, 'Linux free count differs')
            self.oracle['free_counts'] += 1
            if expected == OK:
                walk = put
                for i in encoded_slots:
                    need(i == walk, 'Linux cursor disagrees before entry')
                    walk = oracle.ref_next(slots, walk)
                    self.oracle['cursor_steps'] += 1
                need(walk == cursor and oracle.ref_free(slots,get,walk) == total-count, 'Linux cursor/free after batch differs')
        r = pack(*ring)
        b = b''.join(pack(*span) for span in batch) or pack(0,0,0)
        for machine in self.machines:
            status, after = machine.run(size, r, b, count, null)
            ident = f'{type(machine).__name__} {group} {ring} {label or ""} count={count}'
            need(status == expected, ident + f': status {status} != {expected}')
            need(after == response, ident + ': unexpected bytes in output page/guards')
        self.stats[group] += 1
        self.results[['ok','argument','layout','space','range'][expected]] += 1
        self.stream.update(pack(size, count, expected, 4 if null is None else null) + r + pack(len(b)) + b + response)
        if label:
            row = dict(status=['ok','argument','layout','space','range'][expected], ring=list(ring), span_count=count)
            if expected == OK:
                row.update(slots_written=encoded_slots, entries_hex=[response[SHADOW+8*i:SHADOW+8*i+8].hex() for i in encoded_slots],
                           next_put=cursor, free_after=len(indices)-count)
            self.details[label] = row
        return after  # The linked ARMNT output; both complete pages already matched.

def exercise(s):
    def spans(n, seed=0):
        return [(0x34004000+4*(11*i+seed), (i+seed)%4, 1+(i+seed)%127) for i in range(n)]
    for slots in (2,4,8,16):
        for get in range(slots):
            for put in range(slots):
                free = len(available(slots, get, put))
                for n in range(1, free+2):
                    s.check('all_small_cursors', (slots,get,put), spans(n, get*slots+put), OK if n <= free else SPACE)
    standard = (8,4,6)
    s.check('examples', standard, [(0x42345000,1,1),(0xfffffff8,1,4),(0,2,0x125)], OK,
            label='three_entries_across_end')
    s.check('examples', (4,1,0), spans(1), SPACE, label='one_spare_slot_is_full')
    s.check('examples', (4,0,0), spans(3), OK, capacity=32, label='fill_to_spare')
    s.check('examples', (4,0,0), spans(4), SPACE, label='empty_is_not_four_free')
    bounds = [(0x08000000,0,1), (0xfffffffc,3,1), (0xfffffff8,3,2), (0xfffffff8,2,3),
              (4,2,0xffff), (0xfffc0004,3,0xffff), (0x30004000,0,6)]
    for span in bounds:
        s.check('private_carrier_boundaries',standard,[span],OK)
    for bad in [(0,4,1),(0,8,1),(0,0xff,1),(0,0x100,1),(0,0xffffffff,1),
                (0,0,1),(0x07fffffc,0,2),(0x08000001,0,1),(2,1,1),(3,1,1),
                (4,1,0),(4,1,0x10000),(4,1,0x1fffff),(4,1,0x200000),(4,1,0xffffffff),
                (0xfffffffc,3,2),(0xfffc0008,3,0xffff)]:
        for at in (0,1,2):
            batch = spans(3); batch[at] = bad
            s.check('batch_atomicity',standard,batch,RANGE,
                    label='late_bad_address_is_atomic' if bad==(0xfffffffc,3,2) and at==2 else None)
    for shape, size in [((0,0,0),0),((1,0,0),8),((3,1,2),24),((6,2,1),64),
                        ((8,0,0),63),((8,0,0),0),((8,8,0),64),((8,0,8),64),
                        ((8,0xffffffff,0),64),((0x20000000,0,0),64)]:
        s.check('invalid_ring',shape,spans(1),LAYOUT,capacity=size)
    for index in range(4):
        s.check('arguments',standard,spans(1),ARG,null=index)
    s.check('arguments',standard,[],ARG)
    s.check('fail_precedence',(4,1,0),[(1,0x100,0)],SPACE)
    s.check('fail_precedence',(4,4,0),[(1,0x100,0)],LAYOUT)

def admission_suite(machines, recovery):
    outcomes = Counter(); direct = 0
    def expect(ring, count, status):
        for machine in machines:
            need(machine.admit(ring,count) == status, f'{type(machine).__name__}: admission {ring} {count}')
        outcomes[['ok','argument','layout','space','range'][status]] += 1
    for n in (2,4,8,16):
        for get in range(n):
            for put in range(n):
                room = len(available(n,get,put))
                for users in range(1,n+1):
                    fits = room >= users+2
                    expect((n,get,put),users,OK if fits else SPACE)
                    need(recovery.admission(n,get,put,users,room)==fits, 'compiled recovery admission differs')
                    direct += 1
    for r,n,status in [(None,1,ARG),((8,0,0),0,ARG),((7,0,0),1,LAYOUT),((8,8,0),1,LAYOUT),
                       ((8,0,8),1,LAYOUT),((0x20000000,0,0),1,LAYOUT),((8,0,0),0xffffffff,SPACE),
                       ((8,0,0),0xfffffffe,SPACE),((0x10000000,0,0),0x10000000-3,OK),
                       ((0x10000000,0,0),0x10000000-2,SPACE)]:
        expect(r,n,status)
    return dict(calls_per_arch=sum(outcomes.values()),outcomes=dict(outcomes),recovery_comparisons=direct)


def measure(sources=None):
    with tempfile.TemporaryDirectory(prefix='mocha-gpfifo-') as td:
        w=Path(td)
        a = build(w/'a'); b = build(w/'b')
        need(a == b, 'ARMNT object or image changed on second clean link')
        from recovery import Recovery
        rec = Recovery(Path.home()/'下载/BootBlobs-MIUI-mocha-TOS.zip')
        ref, provenance = linux.build(w/'linux-reference', sources)
        ref_checks = linux.selftest(ref)
        s = Suite([Native(w/'a'), Arm(w/'a')], ref)
        exercise(s)
        for put in range(8):
            for span in [(0x30004000,0,6),(0xfffffff8,1,4),(0x100,2,0x125),(0xfffc0004,3,0xffff)]:
                page = s.check('recovery_overlap', (8,put,put), [span], OK)
                entry = page[SHADOW+8*put:SHADOW+8*put+8]
                for phase in ('pre','post'):
                    rec.private_entry(phase,8,put,*span,entry)
        admit = admission_suite(s.machines,rec)
        result = dict(machine='ARMNT PE32 Thumb for Cortex-A15; no entry point, static imports, delay imports or TLS',
                    object_sha256=sha(a[0]), image_sha256=sha(a[1]), identical_clean_builds=2,
                    stage_calls_per_arch=sum(s.stats.values()), cases=dict(s.stats), outcomes=dict(s.results),
                    admission=admit, recovery=rec.report(),
                    source_reference=dict(repository=provenance['repository'], commit=provenance['commit'],
                        tree_sha256=provenance['tree_sha256'], host_fixture_sha256=provenance['host_fixture_sha256'],
                        pinned_files=len(provenance['files']), literal_ranges=len(provenance['compiled_range_sha256']),
                        selftests=ref_checks),
                    source_crosschecks=dict(s.oracle), vectors_sha256=s.stream.hexdigest(), examples=s.details)
        return result, dict(provenance=provenance, checks=ref_checks)

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true', help='require equality with checked-in receipt')
    parser.add_argument('--sources', type=Path, help='also match all eight complete pinned Linux source blobs')
    args=parser.parse_args()
    result, source_run=measure(args.sources)
    if args.verify:
        need(result == json.loads((HERE/'receipt.json').read_text()), 'behavioral receipt differs')
        if args.sources is not None:
            need(source_run == json.loads((HERE/'source-proof.json').read_text()), 'full-source receipt differs')
    print('Source verification: ' + source_run['provenance']['source_validation'], file=sys.stderr)
    print(json.dumps(result, indent=2))
