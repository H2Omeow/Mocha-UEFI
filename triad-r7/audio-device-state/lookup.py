#!/usr/bin/python3 -B
"""Continue the frozen ARMNT 15035 GetDevice proof on its live guest stack.

load_images() reads image 1 of the pinned local WIM. lookup(m,c,mode="singleton")
returns (runner, actual IMMDevice pointer, JSON-serializable evidence). Both
"singleton" and "registered" start from the frozen held-enumerator fixture.
Read the returned pointer's table in runner.u. runner.enter(absolute_method,
registers) accepts up to four register arguments, restores the normal return
stack, and leaves the result in R0. runner.m/c
are the images. runner.install_import(name, iat_rva) binds an ordinary import
to runner.fixture(name), via runner.stubs[even_guest_stub_address]. The caller
can temporarily replace fixture on the returned instance. The guest range
[DATA+0x4000, DATA+0x10000) is free for caller buffers. One native reference
belongs to the caller.

The endpoint ID, session 0, heap and registry results are fixture inputs.
Critical sections model a single thread. Native instructions in private guest
memory construct both devices, select both interfaces and transfer references.
Each run starts at the frozen enumerator constructor and held-object QI boundary.
Actual speaker presence and playback require hardware evidence. Run with
--verify for the two routes, failure controls and final Release.
"""
import argparse
import hashlib
import json
import runpy
import struct
from pathlib import Path
from uuid import UUID

from unicorn.arm_const import (UC_ARM_REG_LR as LR, UC_ARM_REG_PC as PC,
                               UC_ARM_REG_R0 as R0, UC_ARM_REG_R1 as R1,
                               UC_ARM_REG_R2 as R2, UC_ARM_REG_SP as SP)

TRIAD = Path(__file__).resolve().parents[1]
PROOF_PATH = TRIAD / 'audio-enumerator-lookup/proof.py'
RECEIPT_PATH = PROOF_PATH.with_name('evidence.json')
PROOF_SHA = 'ebd46cc28e121c9b1976c76c503b1d82b6665dae8af0393e1dfff2880e867cb1'
RECEIPT_SHA = '394626c5a9f49f606900632c20d3d0e09d693c8fcb41144aae1e1d0759d30435'


def pinned_bytes(path, digest):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise AssertionError(f'Unexpected SHA256 for {path.name}')
    return raw


pinned_bytes(PROOF_PATH, PROOF_SHA)
F = runpy.run_path(str(PROOF_PATH))
BASELINE = json.loads(pinned_bytes(RECEIPT_PATH, RECEIPT_SHA))
A, eq, put, words, wide = (F[n] for n in ('A', 'eq', 'put', 'words', 'wide'))
D, STOP, TOP, OBJ, BACK, IFACE, OUT, GUARD = (
    F[n] for n in ('D', 'STOP', 'TOP', 'OBJ', 'BACK', 'IFACE', 'OUT', 'GUARD'))
INNER, WRAPPER = D + 0x1600, D + 0x1800
BLOCKS = {OBJ: 0x108, BACK: 0x48, INNER: 0x88, WRAPPER: 0x30}
BLOCK_NAMES = {OBJ: 'held_enumerator', BACK: 'secondary_enumerator',
               INNER: 'local_device', WRAPPER: 'public_wrapper'}
CUT = 0x1cc54
LOCK = 0x48c48
DEVICE_IID = UUID('d666063f-1587-4e43-81f1-b948e807363f')
IMAGES = (
    ('MMDevAPI.dll', 0x10000000, 0x55000, '591bc3742896c9cbd8e1349a246cd05f0de91277c61394df5727d75c5736967c'),
    ('msvcrt.dll', 0x10100000, 0x7c000, '80ddf3ea896100e7c3733ba8b13913396f838611c3fb51b07cd68a492902b9f9'),
)
# case -> (results of the ordinary key opens, denied allocation size, HRESULT)
CASES = {
    'present': ([0], None, 0), 'missing': ([2, 2], None, 0x80070490),
    'access_denied': ([5], None, 0x80070005),
    'inner_out_of_memory': ([0], 0x88, 0x8007000e),
    'wrapper_out_of_memory': ([0], 0x30, 0x8007000e),
}
MODES = {'singleton': '0x1058', 'registered': '0x1cf4'}
# Native module reference stores around device construction, QI, AddRef,
# Release and the caller's normal GetState. Everything else in the images
# remains subject to the frozen image write check.
LOCK_DELTA = {0x1cccc: 1, 0x1bd88: 1, 0x1ba9c: -1, 0x18586: 1,
              0x25552: 1, 0x1b378: 1, 0x185dc: -1, 0x1b2ac: -1, 0x1ada6: -1}


def load_images():
    """Use the frozen read-only extractor and validate its WIM and raw PE pins."""
    with A['WIM'].open('rb') as image:
        digest = hashlib.sha256()
        for chunk in iter(lambda: image.read(4 << 20), b''):
            digest.update(chunk)
    eq(digest.hexdigest(), F['WIM_SHA'], '15035 WIM identity')
    return tuple(A['dll'](name) for name, *_ in IMAGES)


def check_images(m, c):
    for image, (name, base, size, digest) in zip((m, c), IMAGES):
        eq((image.base, image.size, hashlib.sha256(image.image).hexdigest()),
           (base, size, digest), name + ' mapped image identity')
    eq(F['class_evidence'](m), BASELINE['identity'], 'stock enumerator class and interface maps')
    owners = F['import_owners'](m)
    eq({s: [owner, hex(F['IATS'][s])] for s, owner in owners.items()},
       BASELINE['imports'], 'frozen normal import descriptors')
    eq(m.image[0x311c:0x312c], DEVICE_IID.bytes_le, 'stock IID_IMMDevice')
    eq(m.words(0x138c, 7), tuple(m.base + r for r in
       (0x1b321, 0x25541, 0x1b271, 0x1b121, 0x1b0f1, 0x1aea1, 0x1acb1)), 'wrapper table')
    eq(m.words(0x14a4, 7), tuple(m.base + r for r in
       (0x28591, 0x28541, 0x285e1, 0x1a7e1, 0x1a071, 0x19e11, 0x19ea1)), 'local device table')
    # The second named import of the normal registry descriptor is RegCloseKey.
    table, _, _, name, iat = m.words(0x4d404, 5)
    eq((m.image[name:m.image.index(0, name)].decode('ascii'), iat + 4),
       ('api-ms-win-core-registry-l1-1-0.dll', 0x4d154), 'registry import descriptor')
    symbol, = m.words(table + 4)
    eq(m.image[symbol+2:m.image.index(0, symbol+2)], b'RegCloseKey', 'registry import name')


class Runner(F['Run']):
    def __init__(self, m, c, mode, case):
        statuses, self.failed_size, self.expected_hr = CASES[case]
        super().__init__(m, c, mode, statuses)
        self.phase = 'prefix'
        self.inner_cs = False
        self.closed = 0
        self.new_allocations = []
        self.continuation = hashlib.sha256()
        self.watched = {OUT: 'public_out', INNER + 12: 'inner_refs', WRAPPER + 12: 'wrapper_refs',
                        BACK + 8: 'backend_refs', m.base + LOCK: 'module_refs'}
        self.stores = {key: [] for key in self.watched.values()}
        self.stores['secondary_out'] = []
        self.inner_out = None
        for addr, size in BLOCKS.items():
            put(self.u, addr - 4, GUARD)
            put(self.u, addr + size, GUARD)
        self.install_import('RegCloseKey', 0x4d154)

    def install_import(self, name, iat_rva):
        """Bind a validated named import once. Return its even guest stub address."""
        eq(self.m.imports[name.encode()] - self.m.base, iat_rva, name + ' import slot')
        for addr, bound in self.stubs.items():
            if bound == name:
                eq(words(self.u, self.m.base + iat_rva), (addr | 1,), name + ' existing fixture')
                return addr
        if name in F['NATIVE_CRT']:
            raise ValueError(name + ' is bound to its stock CRT export')
        addr = max(self.stubs) + 4
        eq(addr < STOP + 0x1000, True, 'fixture code page capacity')
        self.u.mem_write(addr, bytes.fromhex('70 47'))  # Thumb bx lr
        self.stubs[addr] = name
        put(self.u, self.m.base + iat_rva, addr | 1)
        return addr

    def fixture(self, name):
        u = self.u
        a, b, c = (u.reg_read(reg) for reg in (R0, R1, R2))
        site = (u.reg_read(LR) & ~1) - self.m.base
        if name == 'HeapAlloc' and c in (0x88, 0x30):
            addr, ret_site = (INNER, 0x1cc70) if c == 0x88 else (WRAPPER, 0x18532)
            eq((a, b, site, addr in self.alloc), (F['HEAP'], 0, ret_site, False), 'device HeapAlloc')
            self.calls.append(name)
            ok = self.failed_size != c
            self.new_allocations.append({'size': c, 'return_site_rva': hex(site), 'result': addr if ok else 0})
            if not ok:
                return 0
            self.alloc.append(addr)
            # Nonzero virgin heap bytes: only native constructors can install tables and references.
            u.mem_write(addr, bytes([0xa5]) * c)
            return addr
        if name == 'InitializeCriticalSection' and a == INNER + 0x70:
            eq((site, self.inner_cs), (0x1e3ea, False), 'local device critical section init')
            self.calls.append(name)
            self.inner_cs = True
            return 0
        if name == 'DeleteCriticalSection' and a == INNER + 0x70:
            eq((site, self.inner_cs), (0x1bad2, True), 'local device critical section cleanup')
            self.calls.append(name)
            self.inner_cs = False
            return 0
        if name == 'HeapFree' and c in (INNER, WRAPPER):
            ret_site = 0x1bb02 if c == INNER else 0x1b314
            eq((a, b, site, words(u, c + 12), self.inner_cs),
               (F['HEAP'], 0, ret_site, (0,), False), 'native final device Release before free')
            self.calls.append(name)
            self.alloc.remove(c)
            return 1
        if name == 'HeapFree' and c == BACK:
            eq(words(u, BACK + 8), (0,), 'last secondary enumerator Release before free')
        if name == 'RegCloseKey':
            eq((site, a, self.statuses, self.closed), (0x1cd6e, F['HKEY'], [0], 0), 'close exact render key')
            self.calls.append(name)
            self.closed += 1
            return 0
        return super().fixture(name)

    def image_write(self, u, access, address, size, value, data):
        pc = u.reg_read(PC) - self.m.base
        if address == self.m.base + LOCK:
            eq((size, value), (4, words(u, address)[0] + LOCK_DELTA[pc]), 'native module refcount')
        else:
            super().image_write(u, access, address, size, value, data)
        if self.phase == 'caller':
            return
        # STRD may report a single doubleword or two individual words.
        for addr, name in self.watched.items():
            if address <= addr and addr + 4 <= address + size:
                written = (value >> ((addr - address) * 8)) & 0xffffffff
                self.stores[name].append([hex(pc), written])

    def code(self, u, pc, size, data):
        b = self.m.base
        rv = pc - b
        if self.phase == 'prefix' and rv == 0x1cb20:
            self.inner_out = u.reg_read(R2)
            self.watched[self.inner_out] = 'secondary_out'
        if rv == 0x184f2 and self.phase in ('prefix', 'resume'):
            # Only watch this stack local during the inner GetDevice call.
            del self.watched[self.inner_out]
            inner_ok = self.statuses == [0] and self.failed_size != 0x88
            eq((u.reg_read(R0), words(u, self.inner_out)),
               (0 if inner_ok else self.expected_hr, (INNER + 4 if inner_ok else 0,)),
               'inner GetDevice returned to public caller')
        if self.phase == 'resume' and pc not in self.stubs:
            mod = self.m if 0 <= rv < self.m.size else self.c
            token = struct.pack('<BI', int(mod is self.c), pc - mod.base) + bytes(u.mem_read(pc, size))
            self.continuation.update(token)
            # The frozen callbacks at precisely these two PCs stop before allocation.
            # During the resumed call both instructions execute in Unicorn.
            if rv in (CUT, 0x1cc5e):
                self.trace.update(token)
                self.count += 1
                return
            if rv == 0x1cd40:
                eq((u.reg_read(R0), u.reg_read(R1), u.reg_read(R2)),
                   (INNER + 4, b + 0x311c, self.inner_out), 'native local-device QI call')
            elif rv == 0x185b6:
                eq((u.reg_read(R0), u.reg_read(R1), u.reg_read(R2), words(u, WRAPPER + 0x10)),
                   (WRAPPER, b + 0x311c, OUT, (INNER + 4,)), 'wrapper QI on behalf of public caller')
        super().code(u, pc, size, data)

    def check_guards(self, endpoint):
        eq(words(self.u, IFACE - 4, 3), (GUARD, OBJ, GUARD), 'guarded enumerator QI result')
        eq(words(self.u, OUT - 4, 3), (GUARD, endpoint, GUARD), 'guarded GetDevice result')
        for addr, size in BLOCKS.items():
            eq((words(self.u, addr-4), words(self.u, addr+size)), ((GUARD,), (GUARD,)),
               BLOCK_NAMES[addr] + ' heap guards')
        eq(bytes(self.u.mem_read(F['IDS'], len(F['utf'](F['ID'])))), F['utf'](F['ID']), 'untouched endpoint ID')

    def finish_lookup(self, case):
        # This runs the original constructor/QI/slot-5, DLL parser, registry open,
        # old canaries and landmark checks, including its exact success cutpoint.
        prefix = super().measure()
        matches = [row for row in BASELINE['controls'] if row['primary_table'] == prefix['primary_table']
                   and [op['lstatus'] for op in row['reg_open']] == self.statuses]
        eq(prefix['primary_table'], MODES[self.mode], 'selected public enumerator route')
        if matches:
            eq(prefix, matches[0], 'identical original receipt row')
        if self.registry_stop:
            eq(self.u.reg_read(PC), self.m.base + CUT, 'original suspended success PC')
            self.registry_stop = False
            self.phase = 'resume'
            # enter() would reset SP/LR. Keep the outstanding native call frames intact.
            self.u.emu_start(self.u.reg_read(PC) | 1, STOP, count=30000)
        u, b = self.u, self.m.base
        eq((u.reg_read(PC), u.reg_read(SP), u.reg_read(R0)),
           (STOP, TOP, self.expected_hr), 'balanced return of actual public GetDevice')
        endpoint, = words(u, OUT)
        success = case == 'present'
        self.check_guards(WRAPPER if success else 0)
        eq((self.alloc, self.inner_cs, self.closed),
           ([OBJ, INNER, WRAPPER] if success else [OBJ], success, int(self.statuses == [0])),
           'live allocations, native CS and closed registry handles')
        expected_blocks = [addr for addr in (INNER, WRAPPER)
                           if self.statuses == [0] and (addr == INNER or self.failed_size != 0x88)]
        eq([(req['size'], req['result']) for req in self.new_allocations],
           [(BLOCKS[addr], 0 if BLOCKS[addr] == self.failed_size else addr) for addr in expected_blocks],
           'exact requested allocations and supplied results')
        eq(words(u, OBJ + 0x10), (3,), 'held enumerator after GetDevice')
        self.check_stores(case)
        eq(words(u, b + LOCK), (2 if success else 0,), 'live module count')
        identity = None
        if success:
            table, = words(u, endpoint)
            inner, = words(u, endpoint + 0x10)
            inner_table, = words(u, inner)
            eq((table, inner, inner_table), (b + 0x138c, INNER + 4, b + 0x14a4), 'two native device tables')
            eq((wide(u, inner + 0xc), words(u, inner + 0x5c), words(u, endpoint + 0x14, 2)),
               (F['SUFFIX'], (0,), (0, 0)), 'stored render suffix, flow and wrapper fields')
            eq((words(u, endpoint+12), words(u, inner+8)), ((1,), (1,)), 'caller and wrapper owned references')
            identity = {'iid': str(DEVICE_IID), 'wrapper': endpoint, 'vtable_rva': hex(table-b),
                        'slot6_thumb_rva': hex(words(u, table+24)[0]-b), 'inner': inner,
                        'inner_interface_offset': inner-INNER, 'inner_vtable_rva': hex(inner_table-b),
                        'inner_slot6_thumb_rva': hex(words(u, inner_table+24)[0]-b),
                        'render_suffix': wide(u, inner+0xc), 'session': words(u, endpoint+0x14)[0],
                        'wrapper_refs': words(u, endpoint+12)[0], 'inner_refs': words(u, inner+8)[0],
                        'module_refs': words(u, b+LOCK)[0]}
        self.phase = 'caller'
        return endpoint, {
            'route': self.mode, 'case': case, 'enumerator_vtable_rva': prefix['primary_table'],
            'enumerator_qi_rva': prefix['qi'], 'get_device_rva': prefix['get_device'],
            'frozen_proof_sha256': PROOF_SHA, 'prefix_matches_frozen_receipt_row': bool(matches),
            'prefix_instructions': prefix['stock_instruction_count'],
            'prefix_sha256': prefix['executed_module_rva_bytes_sha256'],
            'resume_rva': hex(CUT) if self.statuses == [0] else None,
            'continued_instructions': self.count - prefix['stock_instruction_count'],
            'continued_sha256': self.continuation.hexdigest() if self.statuses == [0] else None,
            'full_trace_sha256': self.trace.hexdigest(), 'parser': self.parser,
            'registry_opens': self.opens, 'registry_closes': self.closed, 'fixture_calls': self.calls.copy(),
            'device_allocations': self.new_allocations, 'native_stores': self.stores,
            'live_allocations': [BLOCK_NAMES[a] for a in self.alloc], 'public_hresult': u.reg_read(R0),
            'public_out': endpoint, 'identity': identity, 'guards_intact': True,
        }

    def check_stores(self, case):
        inner, wrapper, module = [], [], []
        public = [(0x18214, 0)]
        secondary = [(0x1cb4e, 0)]
        if case in ('present', 'wrapper_out_of_memory'):
            inner = [(0x1cc98, 1), (0x1bd9e, 2), (0x1ba82, 1)]
            module = [(0x1cccc, 1), (0x1bd88, 2), (0x1ba9c, 1)]
            secondary += [(0x1bd24, 0), (0x1bd72, INNER + 4)]
            if case == 'present':
                inner += [(0x25568, 2), (0x1ba82, 1)]
                wrapper = [(0x18554, 1), (0x1b38e, 2), (0x185ca, 1)]
                module += [(0x18586, 2), (0x25552, 3), (0x1b378, 4), (0x185dc, 3), (0x1ba9c, 2)]
                public += [(0x1b344, 0), (0x1b362, WRAPPER)]
            else:
                inner.append((0x1ba82, 0))
                module.append((0x1ba9c, 0))
        for name, seq in [('inner_refs', inner), ('wrapper_refs', wrapper), ('module_refs', module),
                          ('secondary_out', secondary), ('public_out', public)]:
            eq(self.stores[name], [[hex(pc), val] for pc, val in seq], 'native ' + name + ' writes')
        eq([v for _, v in self.stores['backend_refs']], [1, 2, 1, 0], 'secondary enumerator reference lifetime')


def run_case(m, c, mode, case):
    if mode not in MODES:
        raise ValueError('mode must be singleton or registered')
    runner = Runner(m, c, mode, case)
    endpoint, evidence = runner.finish_lookup(case)
    return runner, endpoint, evidence


def lookup(m, c, mode="singleton"):
    """Return (live Runner, actual public IMMDevice pointer, JSON evidence dict)."""
    check_images(m, c)
    return run_case(m, c, mode, 'present')


def compare_routes(m, c):
    """Test both public routes and normal controls; consume each test-owned reference."""
    check_images(m, c)
    results = []
    for case in CASES:
        rows = []
        for mode in MODES:
            run, endpoint, row = run_case(m, c, mode, case)
            rows.append(row)
            if endpoint:
                table, = words(run.u, endpoint)
                addref, release = words(run.u, table+4, 2)
                eq((addref, release), (m.base + 0x25541, m.base + 0x1b271), 'public reference methods')
                for method, count in ((addref, 2), (release, 1)):
                    run.enter(method, (endpoint,))
                    eq((run.u.reg_read(R0), words(run.u, endpoint+12), words(run.u, m.base+LOCK)),
                       (count, (count,), (count+1,)), 'public AddRef/Release pair on actual result')
                run.enter(release, (endpoint,))
                eq((run.u.reg_read(R0), run.alloc, run.inner_cs, words(run.u, m.base + LOCK)),
                   (0, [OBJ], False, (0,)), 'final native Release frees the wrapper and local device')
                run.check_guards(endpoint)
                row['separate_final_release'] = {'addref_release_pair': [2, 1], 'return_count': 0,
                                                 'wrapper_and_local_freed': True,
                                                 'module_count': 0, 'live_allocations': ['held_enumerator']}
        for field in ('public_hresult', 'public_out', 'identity', 'registry_opens', 'native_stores',
                      'continued_instructions', 'continued_sha256', 'live_allocations'):
            eq(rows[0][field], rows[1][field], 'both public routes agree for ' + case + ' / ' + field)
        results.extend(rows)
    return {'wim_image': 1, 'wim_sha256': F['WIM_SHA'], 'frozen_proof_sha256': PROOF_SHA,
            'frozen_receipt_sha256': RECEIPT_SHA, 'frozen_inputs_sha256': F['PINS'],
            'dll_sha256': {name: A['SHA'][name] for name, *_ in IMAGES},
            'mapped_dll_sha256': {name: digest for name, _, _, digest in IMAGES},
            'endpoint_id': F['ID'], 'registry_close_iat_rva': '0x4d154', 'cases': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true', help='run checks and print a short result')
    args = parser.parse_args()
    result = compare_routes(*load_images())
    if args.verify:
        print(f'PASS  {len(result["cases"])} route/case runs, native IMMDevice return and final Release')
    else:
        print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
