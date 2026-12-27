"""Run held ARM32 MMDevAPI jack interface creation and its cached count/getters offline.

JackHost(port.query).get(1) returns JackResult(hresult, data, trace). data is the
unaltered 28-/8-byte record or None; availability is never inferred from zeros.
activate(id) creates a fresh interface (and releases the previous one for that id).
get/count use its retained list, creating an interface only if none is retained.

Entry 0x21a48 is the local factory *after* outer IPart::Activate's interface
lookup. Earlier part enumeration/probing (including 0x1f6b0/0x1f6fc) is not
run. We supply the selected part, its public identity and topology, opaque file
handle, process/COM allocations, single-threaded locking, and the synchronous
DeviceIoControl boundary. The provider supplies the normal NTSTATUS/byte-count/
bytes at that boundary, not a COM result. The held ntdll translates failures.
No activation of a Windows service, kernel path, hardware or media access.
"""
from dataclasses import dataclass
from functools import lru_cache
import importlib.util
from pathlib import Path
import struct
from uuid import UUID

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_R0 as R0, UC_ARM_REG_R1 as R1, UC_ARM_REG_R2 as R2,
                               UC_ARM_REG_R3 as R3, UC_ARM_REG_SP as SP, UC_ARM_REG_LR as LR)

# Private import: coexist with the other triad fixtures' similarly named modules.
_spec = importlib.util.spec_from_file_location('_jack_inputs', Path(__file__).resolve().parents[1] /
                                               'audio-host-decision/inputs.py')
_in = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_in)
DATA, STACK, STOP, TOP = _in.DATA, _in.STACK, _in.STOP, _in.TOP
eq, put, words, execute = _in.eq, _in.put, _in.words, _in.execute

# Mapped-image checks allow sharing an already verified inputs.Image without
# a second extraction. Raw bytes always go through inputs.Image's file SHA.
_MAPPED = {
    'MMDevAPI.dll': (0x10000000, 0x55000, '591bc3742896c9cbd8e1349a246cd05f0de91277c61394df5727d75c5736967c'),
    'msvcrt.dll': (0x10100000, 0x7c000, '80ddf3ea896100e7c3733ba8b13913396f838611c3fb51b07cd68a492902b9f9'),
    'ntdll.dll': (0x6a200000, 0x16d000, '4651beb6fb062ad1294a9307f84c9470f7fa935437c0a66c6eab5f4de5333728'),
}


@lru_cache(maxsize=3)
def _stock(name):
    return _in.dll(name)


def _image(name, value):
    image = (_stock(name) if value is None else _in.Image(name, bytes(value))
             if isinstance(value, (bytes, bytearray, memoryview)) else value)
    eq((image.base, image.size, _in.digest(image.image)), _MAPPED[name], name + ' held mapped image')
    return image


# id -> (IID, IID RVA, primary vtable, interface vtable, init, QI, count, getter, stride).
_SPEC = {
    1: ('4509f757-2d46-4637-8e62-ce7db944f57b', 0x3314, 0x1218, 0x1204,
        0xf1e0, 0xf280, 0xf1b0, 0xf170, 28),
    2: ('478f3a9b-e0c9-4827-9228-6f5505ffe76a', 0x34e8, 0x1190, 0x117c,
        0xe6a0, 0xe720, 0x40840, 0xe660, 8),
}
JACK = UUID(_SPEC[1][0]).bytes_le  # KSPROPSETID_Jack has the first interface's GUID.
FACTORY = 0x21a48
HANDLE, PROC_HEAP = 0x1234, 0x5678
PART, PART_VT, KS, KS_VT = (DATA + x for x in (0x100, 0x180, 0x300, 0x400))
OUT = DATA + 0x600
OBJ = {1: DATA + 0x800, 2: DATA + 0x900}
STRING = {1: DATA + 0xb00, 2: DATA + 0xc00}
LIST = {1: DATA + 0x2000, 2: DATA + 0x9000}
MAX_LIST = 0x6000  # bounded fixture for canonical KSMULTIPLE_ITEM lists
GUARD = bytes.fromhex('5a6996a5')
# In this file the spelling is deliberately the *import* name, not a mock of a DLL routine.
_IMPORTS = {'GetProcessHeap': 0x4d0bc, 'HeapAlloc': 0x4d0b8, 'HeapFree': 0x4d0b0,
            'EnterCriticalSection': 0x4d1cc, 'LeaveCriticalSection': 0x4d1e8,
            'CoTaskMemAlloc': 0x4f038, 'CoTaskMemFree': 0x4f040,
            'DeviceIoControl': 0x4d0cc, 'GetLastError': 0x4d090}
_MARKERS = {FACTORY, 0x21d36, 0x21d68, 0x21ea2, 0x21ea4, 0x21ed8, 0x21eda, 0x21ef4, 0x21ef6,
            0x21f6c, 0x107f0, 0x20534, 0x207f8, 0x20870, 0x208f0, 0x20908, 0x2090c, 0x20978,
            0x2fec2, 0x2feda, 0x2055e, 0x21fa6} | {x for spec in _SPEC.values() for x in spec[4:8]}


def _uint(value, bits=32):
    if type(value) is not int or not 0 <= value < 1 << bits:
        raise ValueError(f'expected unsigned {bits}-bit integer, got {value!r}')
    return value


@dataclass(frozen=True)
class JackResult:
    hresult: int                     # unsigned; no synthetic getter HRESULT on failed initialization
    data: bytes | None               # only a successful slot-4 getter has data
    trace: dict
    count: int | None = None         # only a successful slot-3 count has a count


class JackHost:
    """One offline part and up to two currently held, independent interface objects.

    provider(pin, property_id, capacity, *, verb=1) -> object with unsigned
    .status, .returned, and .data bytes. Only complete, canonical success lists
    are in scope. Invalid fixtures raise rather than become fictional Windows
    HRESULTs. Discard the host after a provider raises or violates its contract.
    pin is the low 16-bit topology pin; by default local_id is 0x10000 | pin.
    The optional DLL parameters accept raw PE bytes or inputs.Image instances.
    """

    def __init__(self, provider, *, pin=1, local_id=None, mm=None, ntdll=None, crt=None):
        if not callable(provider):
            raise TypeError('provider must be port.query or another callable')
        self.provider, self.pin = provider, _uint(pin, 16)
        self.local_id = 0x10000 | pin if local_id is None else _uint(local_id)
        if self.local_id & 0xffff != pin:
            raise ValueError('pin must agree with the low word of the part local_id')
        self.mm = m = _image('MMDevAPI.dll', mm)
        crt, nt = _image('msvcrt.dll', crt), _image('ntdll.dll', ntdll)
        eq(m.words(0x48000), (m.base + 0x48000,), 'held inactive tracing sentinel')
        eq(m.words(0x4d39c), (m.base + 0xd401,), 'held indirect-call check thunk')
        self.u = u = _in.machine(m, crt)
        eq((m.imports[b'memcmp'] - m.base, crt.exports[b'memcmp'] - crt.base),
           (0x4d308, 0xcd31), 'held memcmp linkage')
        put(u, m.imports[b'memcmp'], crt.exports[b'memcmp'])
        self.ntcpu = _in.machine(nt)
        self.map_status = nt.exports[b'RtlNtStatusToDosError']
        eq(self.map_status - nt.base, 0x247b1, 'held status translator')
        self.teb = DATA + 0x4000
        self.ntcpu.cpr_write(15, 0, 13, 0, 2, 0, False, self.teb)
        self.ifaces, self.allocs, self.stubs = {}, {}, {}
        self.refs, self.locked, self.pending_error = 1, False, None
        for name, offset in _IMPORTS.items():
            eq(m.imports[name.encode()] - m.base, offset, name + ' IAT')
            put(u, m.base + offset, self._stub(name))
        put(u, PART, PART_VT)
        put(u, KS, KS_VT)
        put(u, KS + 0x6c, HANDLE)
        for slot, name in ((4, 'GetLocalId'), (5, 'GetGlobalId'), (12, 'GetTopologyObject')):
            put(u, PART_VT + slot * 4, self._stub(name))
        for slot, name in ((1, 'Topology.AddRef'), (2, 'Topology.Release')):
            put(u, KS_VT + slot * 4, self._stub(name))
        for iid, rva, primary, iface, init, qi, cnt, get, _ in _SPEC.values():
            eq(m.image[rva:rva+16], UUID(iid).bytes_le, 'held requested IID')
            eq(m.words(primary)[0], m.base + qi + 1, 'factory QI slot')
            eq(m.words(primary+16)[0], m.base + init + 1, 'factory initializer slot')
            eq(m.words(iface+12, 2), (m.base + cnt + 1, m.base + get + 1), 'held count/getter slots')
        u.hook_add(UC_HOOK_CODE, self._trace)

    def _stub(self, name):
        addr = STOP + 8 * (len(self.stubs) + 1)
        self.stubs[addr] = name
        self.u.mem_write(addr, bytes.fromhex('7047'))  # Thumb BX LR
        return addr | 1

    def _begin(self, prop, op):
        if type(prop) is not int or prop not in _SPEC:
            raise ValueError('property_id must be 1 or 2')
        self.prop = prop
        self.t = dict(operation=op, property_id=prop, iid=_SPEC[prop][0], pin=self.pin,
                      local_id=self.local_id, cache='retained-object' if prop in self.ifaces else 'no-interface',
                      activation_entered=False, getter_entered=False, count_entered=False,
                      io=[], rvas=[], part_calls=[])

    def _trace(self, u, addr, size, unused):
        if addr in self.stubs:
            self._boundary(self.stubs[addr])
            return
        rva = addr - self.mm.base
        if rva not in _MARKERS:
            return
        self.t['rvas'].append(hex(rva))
        if rva == FACTORY:
            self.t['activation_entered'] = True
        elif rva == 0x21ea4:
            eq(u.reg_read(R3), self.pin, 'actual factory UXTH of local ID')
        elif rva == _SPEC[self.prop][7]:
            self.t['getter_entered'] = True
        elif rva == _SPEC[self.prop][6]:
            self.t['count_entered'] = True
        elif rva in (0x2055e, 0x21eda, 0x21ef6, 0x2090c):
            key = {0x2055e:'list_hresult', 0x21eda:'initializer_hresult',
                   0x21ef6:'qi_hresult', 0x2090c:'data_ioctl_hresult'}[rva]
            self.t[key] = u.reg_read(R0)

    def _call(self, entry, *args):
        u = self.u
        u.reg_write(SP, TOP)
        u.reg_write(LR, STOP | 1)
        for reg, value in zip((R0, R1, R2, R3), args):
            u.reg_write(reg, value)
        for i, value in enumerate(args[4:]):
            put(u, TOP + i * 4, value)
        execute(u, entry)
        eq((u.reg_read(SP), self.locked, self.pending_error), (TOP, False, None), 'ABI/lock/error pairing')
        return u.reg_read(R0)

    def _alloc(self, addr, size):
        if addr in self.allocs or not 0 < size <= MAX_LIST:
            raise ValueError(f'fixture allocation out of bounds: {size}')
        self.allocs[addr] = size
        self.u.mem_write(addr-4, GUARD + bytes([0xcc]) * size + GUARD)
        return addr

    def _guards(self, addr):
        n = self.allocs[addr]
        eq((bytes(self.u.mem_read(addr-4, 4)), bytes(self.u.mem_read(addr+n, 4))),
           (GUARD, GUARD), 'held allocation guards')

    def _free(self, addr):
        self._guards(addr)
        del self.allocs[addr]

    def _boundary(self, name):
        u, p = self.u, self.prop
        arg, a1, a2 = (u.reg_read(r) for r in (R0, R1, R2))
        ret = 0
        if name in ('GetLocalId', 'GetGlobalId', 'GetTopologyObject'):
            eq(arg, PART, 'selected adapter part')
            self.t['part_calls'].append(name)
            if name == 'GetLocalId':
                put(u, a1, self.local_id)
            elif name == 'GetGlobalId':
                raw = 'fixture:topology/speaker'.encode('utf-16-le') + bytes(2)
                put(u, a1, self._alloc(STRING[p], len(raw)))
                u.mem_write(STRING[p], raw)
            else:
                put(u, a1, KS)
                self.refs += 1   # owned temporary interface, balanced by base initialization
        elif name.startswith('Topology.'):
            eq(arg, KS, 'modeled topology interface')
            self.refs += 1 if name == 'Topology.AddRef' else -1
            if self.refs < 1:
                raise AssertionError('unpaired topology release')
            ret = self.refs
        elif name == 'GetProcessHeap':
            ret = PROC_HEAP
        elif name == 'HeapAlloc':
            eq((arg, a1, a2), (PROC_HEAP, 0, 32), 'real factory object allocation')
            ret = self._alloc(OBJ[p], a2)
        elif name == 'HeapFree':
            eq((arg, a1, a2), (PROC_HEAP, 0, OBJ[p]), 'stock destructor object release')
            self._free(a2)
            ret = 1
        elif name == 'CoTaskMemAlloc':
            eq((self.locked, arg), (True, self.t['io'][-1]['bytes_returned']), 'cache allocation from size probe')
            ret = self._alloc(LIST[p], arg)
        elif name == 'CoTaskMemFree':
            if arg not in (LIST[p], STRING[p]):
                raise AssertionError('unexpected COM free')
            self._free(arg)
        elif name in ('EnterCriticalSection', 'LeaveCriticalSection'):
            entering = name == 'EnterCriticalSection'
            eq((arg, self.locked), (KS + 0x7c, not entering), 'single-threaded topology lock')
            self.locked = entering
        elif name == 'DeviceIoControl':
            ret = self._io()
        elif name == 'GetLastError':
            if self.pending_error is None:
                raise AssertionError('GetLastError without failed I/O')
            ret, self.pending_error = self.pending_error, None
        else:
            raise AssertionError(name)
        u.reg_write(R0, ret)

    def _dos(self, status):
        u = self.ntcpu
        put(u, self.teb+0xbf4, 0x55555555)
        u.reg_write(SP, TOP)
        u.reg_write(LR, STOP | 1)
        u.reg_write(R0, status)
        execute(u, self.map_status)
        eq((u.reg_read(SP), words(u, self.teb+0xbf4)[0]), (TOP, status), 'held NTSTATUS translation')
        return u.reg_read(R0)

    def _io(self):
        u, p = self.u, self.prop
        handle, code, req, n = (u.reg_read(r) for r in (R0, R1, R2, R3))
        buf, cap, count_ptr, overlapped = words(u, u.reg_read(SP), 4)
        eq((handle, code, n, overlapped, self.locked, self.pending_error),
           (HANDLE, 0x2f0003, 32, 0, True, None), 'synchronous locked IOCTL_KS_PROPERTY')
        eq(bytes(u.mem_read(req, 16)), JACK, 'KSPROPSETID_Jack')
        actual, verb, pin, reserved = words(u, req+16, 4)
        eq((actual, verb, pin, reserved), (p, 1, self.pin, 0), 'actual KSP_PIN: property, GET, pin, reserved')
        eq(STACK <= count_ptr <= TOP-4, True, 'caller byte-count pointer')
        phase = 'data' if buf else 'size'
        eq([i['phase'] for i in self.t['io']], ['size'] if buf else [], 'size followed by data only')
        eq((buf, cap), (LIST[p], self.allocs[LIST[p]]) if buf else (0, 0), 'allocation/capacity')
        response = self.provider(pin, actual, cap, verb=verb)
        status, returned = _uint(response.status), _uint(response.returned)
        if not isinstance(response.data, bytes) or status == 0x103:
            raise ValueError('expected completed synchronous provider reply with bytes data')
        payload = response.data
        ok = status < 0x80000000
        if payload and (not buf or not ok):
            raise ValueError('unexpected payload for a size request or failed data request')
        if ok and buf:
            # Deliberate input limit, not a claim that MMDevAPI validates the list.
            if len(payload) != returned or not 8 <= returned <= cap:
                raise ValueError('provider returned an incomplete or oversized successful jack list')
            total, count = struct.unpack_from('<II', payload)
            if total != returned or total != 8 + count * _SPEC[p][8]:
                raise ValueError('provider returned a noncanonical KSMULTIPLE_ITEM list')
            u.mem_write(buf, payload)
        # Held KernelBase synchronous projection: success/warning copies IOSB.Information;
        # error-severity 11 leaves the caller's zero-initialized count unchanged (0xe1b9c).
        if status >> 30 != 3:
            put(u, count_ptr, returned)
        if not ok:
            self.pending_error = self._dos(status)
        self.t['io'].append(dict(phase=phase, ioctl=code, request_hex=bytes(u.mem_read(req,n)).hex(),
                                 property_id=actual, verb=verb, pin=pin, capacity=cap, ntstatus=status,
                                 provider_returned=returned, bytes_returned=words(u, count_ptr)[0],
                                 win32_error=self.pending_error, data_hex=payload.hex()))
        return int(ok)

    def _activate(self):
        p, u, m = self.prop, self.u, self.mm
        put(u, OUT, 0)
        # The two opaque factory arguments used by other interface branches are not
        # consulted for either jack IID. A null value does not pretend to implement them.
        hr = self._call(m.base + FACTORY, PART, 0, m.base + _SPEC[p][1], 0, OUT)
        ptr, = words(u, OUT)
        if hr & 0x80000000:
            eq((ptr, any(a in self.allocs for a in (OBJ[p], STRING[p], LIST[p]))),
               (0, False), 'failed initialization returns no interface or allocation')
            self.t['cache'] = 'no-interface'
        else:
            primary, iface = _SPEC[p][2:4]
            eq((ptr, words(u, OBJ[p])[0], words(u, ptr)[0], words(u, ptr+4, 2)),
               (OBJ[p]+0x14, m.base+primary, m.base+iface, (1, LIST[p])),
               'factory returned adjusted interface, held reference and initialized list')
            self.ifaces[p] = ptr
            self.t['cache'] = 'fresh-object'
            self.t['list_bytes'] = self.allocs[LIST[p]]
            self._guards(LIST[p])
        eq(self.refs, 1 + len(self.ifaces), 'topology references after factory')
        return hr

    def _release(self, prop):
        ptr = self.ifaces.pop(prop)
        table, = words(self.u, ptr)
        hr = self._call(words(self.u, table+8)[0], ptr)
        eq((hr, self.refs, any(a in self.allocs for a in (OBJ[prop], STRING[prop], LIST[prop]))),
           (0, 1 + len(self.ifaces), False), 'real final release disposed interface/cache')
        return hr

    def release(self, property_id):
        """Drop this interface's one retained reference; return the real ULONG."""
        self._begin(property_id, 'Release')
        if property_id not in self.ifaces:
            raise ValueError('interface is not retained')
        return self._release(property_id)

    def activate(self, property_id):
        """Run the local factory, initializer and QI for a new interface lifetime."""
        self._begin(property_id, 'activate')
        if property_id in self.ifaces:
            self._release(property_id)
        hr = self._activate()
        return JackResult(hr, None, self.t)

    def _read(self, prop, index):
        count_call = index is None
        self._begin(prop, 'GetJackCount' if count_call else ('GetJackDescription' if prop == 1 else 'GetJackDescription2'))
        if prop not in self.ifaces:
            hr = self._activate()
            if hr & 0x80000000:
                return JackResult(hr, None, self.t)
        ptr = self.ifaces[prop]
        table, = words(self.u, ptr)
        entry, = words(self.u, table+(12 if count_call else 16))
        size = 4 if count_call else _SPEC[prop][8]
        poison = bytes([0xa5]) * size
        self.u.mem_write(OUT-4, GUARD + poison + GUARD)
        hr = self._call(entry, ptr, OUT) if count_call else self._call(entry, ptr, index, OUT)
        eq((bytes(self.u.mem_read(OUT-4,4)), bytes(self.u.mem_read(OUT+size,4))),
           (GUARD, GUARD), 'caller response guards')
        self._guards(LIST[prop])
        data = bytes(self.u.mem_read(OUT, size))
        if hr & 0x80000000:
            eq(data, poison, 'failed getter left caller storage unchanged')
            return JackResult(hr, None, self.t)
        if count_call:
            return JackResult(hr, None, self.t, struct.unpack('<I', data)[0])
        return JackResult(hr, data, self.t)

    def get(self, property_id, index=0):
        """Run real vtable slot 4; a cold initializer failure never enters this slot."""
        return self._read(property_id, _uint(index))

    def count(self, property_id):
        """Run real vtable slot 3 on the same retained list."""
        return self._read(property_id, None)

    def close(self):
        for prop in list(self.ifaces):
            self._begin(prop, 'Release')
            self._release(prop)
        eq((self.allocs, self.refs), ({}, 1), 'all retained interface references released')
