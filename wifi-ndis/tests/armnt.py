"""A single cooperative NDIS caller and in-memory SDIO card for the shipped ARMNT SYS."""
from hashlib import sha256
from io import BytesIO
import json
import re
import struct
import sys
from zipfile import ZipFile

import pefile
from unicorn import Uc, UcError, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                               UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_FPEXC,
                               UC_ARM_REG_C1_C0_2)
from wdk_abi import PACKAGE, ROOT

sys.path.insert(0, str(ROOT / 'wifi'))
import model

p32 = struct.Struct('<I').pack
u32 = struct.Struct('<I').unpack_from
MODEL_MAC = bytes.fromhex('0248d1c37a90')
HANDLE = 0x8120
REGS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
HEAP, CALLSITE, STACK = 0x20000000, 0x10000000, 0x30000000
RETURN = CALLSITE + 0xf00


class Card(model.Card):
    def __init__(self):
        super().__init__()
        self.vars = []
        self.regulatory_queries = []
        self.scan_modes = []
        self.omit_assoc_fixed = False

    def control(self, data):
        cmd, length, flags, status = struct.unpack_from('<4I', data)
        payload = data[16:]
        if cmd in (1, 217):
            expected = bytes(4) if cmd == 1 else p32(64) + bytes(256)
            assert not (flags & 2) and not status and len(payload) == length and payload == expected
            self.regulatory_queries.append(cmd)
        if cmd == 49:
            assert flags & 2 and not status and length == 4 and payload in (p32(0), p32(1))
            self.scan_modes.append(('WLC_SET_PASSIVE_SCAN', u32(payload)[0]))
        if cmd == 263:
            name, value = payload.split(b'\0', 1)
            self.vars.append((name.decode(), value))
            if name == b'escan':
                # Observe a well-formed request even when an older release omitted CMD49 or the channel list.
                # Mode/scope are assertions at the NDIS caller, so the same words reproduce the old defect.
                assert flags & 2 and not status and length == len(payload)
                version, action, self.scanid = struct.unpack_from('<IHH', value)
                assert (version, action) == (1, 1) and self.scanid and value[44:50] == bytes([255]) * 6
                nch, nssid = struct.unpack_from('<HH', value, 68)
                assert nch <= 64 and nssid <= 1
                specs = struct.unpack_from('<' + 'H' * nch, value, 72)
                end = 72 + 2 * nch
                start = (end + 3) & ~3
                assert not any(value[end:start]) and len(value) == start + 36 * nssid
                name_len = u32(value, start)[0] if nssid else 0
                assert (not nssid or 0 < name_len <= 32) and not any(value[start + 4 + name_len:])
                self.scan_modes.append(('escan', value[51]))
                self.scan_requests.append(dict(sync_id=self.scanid, chanspecs=specs, ssid=value[start + 4:start + 4 + name_len], bytes=value))
                self.commands.append(('escan', 263))
                self.enqueue(0, struct.pack('<4I', cmd, 0, flags, 0))
                return
        super().control(data)

    def assoc_info(self):
        return b'' if self.omit_assoc_fixed else super().assoc_info()

    def report_bss(self, mac, channel, rssi=-57, ssid=model.SSID, spec=None, control=None, scan_id=None):
        ies = bytes([0, len(ssid)]) + ssid + model.RSN
        body = bytearray(128)
        struct.pack_into('<II6sHHB', body, 0, 109, len(body) + len(ies), mac, 100, 0x411, len(ssid))
        body[19:19 + len(ssid)] = ssid
        if spec is None:
            band = (0x1000 if channel <= 14 else 0xd000) if self.ioctl_version == 2 else (0x2b00 if channel <= 14 else 0x1b00)
            spec = band | channel
        struct.pack_into('<H', body, 72, spec)
        body[88] = channel if control is None else control
        struct.pack_into('<h', body, 78, rssi)
        struct.pack_into('<H', body, 116, len(body))
        struct.pack_into('<I', body, 120, len(ies))
        wire = body + ies
        self.notify(69, 8, body=struct.pack('<IIHH', 12 + len(wire), 1, self.scanid if scan_id is None else scan_id, 1) + wire)

    def notify(self, *args, **kwargs):
        # Deliver the event envelope to the actual address programmed by the driver.
        msg = model.event(*args, **kwargs)
        self.enqueue(1, b'\x20\0\0\0' + self.mac + msg[6:])

    def ethernet(self, frame, protected=None):
        if protected is None:
            protected = frame[12:14] != b'\x88\x8e'
        self.air_frame(frame, protected)


class Miniport:
    def __init__(self, abi, release=None, linked=PACKAGE):
        self.k = abi
        sys_bytes = (linked / 'MochaWlan.sys').read_bytes()
        map_bytes = (linked / 'MochaWlan.map').read_bytes()
        self.digest = sha256(sys_bytes).hexdigest()
        self.map_digest = sha256(map_bytes).hexdigest()
        receipt = json.loads((linked / 'build.json').read_text())
        assert self.digest == receipt['sha256']
        if 'map_sha256' in receipt:
            assert self.map_digest == receipt['map_sha256']
        self.backend_digest = receipt['backend_sha256']
        self.sym = {k: int(v, 16) for k, v in re.findall(r'^\s*[\da-f]+:[\da-f]+\s+(\S+)\s+([\da-fA-F]{8,16})\s', map_bytes.decode().split('Static symbols')[0], re.M)}
        pe = pefile.PE(data=sys_bytes)
        self.release = None
        if release:
            archive_bytes = release.read_bytes()
            with ZipFile(BytesIO(archive_bytes)) as archive:
                member, = [s for s in archive.namelist() if s.lower().endswith('/mochawlan.sys')]
                signed = archive.read(member)
            package_pe = pefile.PE(data=signed)
            def sections(image):
                return [(s.Name, s.VirtualAddress, s.Misc_VirtualSize, s.Characteristics, s.get_data()) for s in image.sections]
            assert sections(pe) == sections(package_pe), 'release sections differ from MAP companion SYS'
            assert pe.OPTIONAL_HEADER.ImageBase == package_pe.OPTIONAL_HEADER.ImageBase
            assert pe.OPTIONAL_HEADER.AddressOfEntryPoint == package_pe.OPTIONAL_HEADER.AddressOfEntryPoint
            assert package_pe.OPTIONAL_HEADER.DATA_DIRECTORY[4].Size > 0, 'missing embedded signature'
            self.release = dict(zip_sha256=sha256(archive_bytes).hexdigest(), zip_member=member,
                                signed_sys_sha256=sha256(signed).hexdigest(), all_mapped_sections_equal=True,
                                certificate_directory_bytes=package_pe.OPTIONAL_HEADER.DATA_DIRECTORY[4].Size)
            pe = package_pe
        assert pe.FILE_HEADER.Machine == 0x1c4 and pe.OPTIONAL_HEADER.Magic == 0x10b
        self.entry = pe.OPTIONAL_HEADER.ImageBase + pe.OPTIONAL_HEADER.AddressOfEntryPoint
        assert self.entry == self.sym['GsDriverEntry'] | 1
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        self.card = Card()
        self.nextp = HEAP
        self.stubs, self.calls = {}, {}
        self.mdls, self.nbs, self.released = {}, {}, set()
        self.fragmented_copies = 0
        self.events, self.rx, self.tx, self.completed, self.timeline = [], [], [], [], []
        self.attributes, self.signaled, self.handlers = {}, {}, {}
        self.worker = None
        u.mem_map(pe.OPTIONAL_HEADER.ImageBase, (pe.OPTIONAL_HEADER.SizeOfImage + 4095) & ~4095)
        u.mem_write(pe.OPTIONAL_HEADER.ImageBase, pe.get_memory_mapped_image())
        u.mem_map(HEAP, 16 << 20)
        u.mem_map(STACK, 0x20000)
        u.mem_map(CALLSITE, 4096)
        u.reg_write(UC_ARM_REG_C1_C0_2, u.reg_read(UC_ARM_REG_C1_C0_2) | 0xf00000)
        u.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
        self.put32(self.sym['__security_cookie'], 0x372e0a91)
        for dll in pe.DIRECTORY_ENTRY_IMPORT:
            for imp in dll.imports:
                self.put32(imp.address, self.stub(imp.name.decode()))
        for name in ('direct', 'extended', 'enable', 'delay', 'now'):
            self.stub(name)
        u.hook_add(UC_HOOK_CODE, self.dispatch, begin=CALLSITE, end=RETURN - 1)
        # The single internal boundary is where the WDM SD bus supplies CMD52/53.
        # No firmware, station, OID, frame-conversion or indication function is hooked.
        bus = self.sym['mw_win_open']
        self.stubs[bus] = 'open_model_bus'
        u.hook_add(UC_HOOK_CODE, self.dispatch, begin=bus, end=bus)

    def stub(self, name):
        addr = CALLSITE + len(self.stubs) * 4
        self.stubs[addr] = name
        self.u.mem_write(addr, b'\x70\x47')  # bx lr
        self.calls[name] = addr | 1
        return addr | 1

    def alloc(self, n, data=b''):
        assert n >= len(data)
        p = self.nextp
        self.nextp += (max(1, n) + 15) & ~15
        assert self.nextp < HEAP + (16 << 20)
        if data:
            self.u.mem_write(p, bytes(data))
        return p

    def read(self, p, n):
        return bytes(self.u.mem_read(p, n)) if n else b''

    def word(self, p):
        return u32(self.read(p, 4))[0]

    def put32(self, p, v):
        self.u.mem_write(p, p32(v & 0xffffffff))

    def field(self, p, t, f):
        return self.word(p + self.k[t + '.' + f])

    def arg(self, i):
        return self.u.reg_read(REGS[i]) if i < 4 else self.word(self.u.reg_read(UC_ARM_REG_SP) + (i - 4) * 4)

    def start(self, pc, args, worker=False):
        sp = STACK + (0x1ffe0 if worker else 0xffe0)
        self.u.reg_write(UC_ARM_REG_SP, sp)
        self.u.reg_write(UC_ARM_REG_LR, RETURN | 1)
        for i, val in enumerate(args):
            if i < 4:
                self.u.reg_write(REGS[i], val)
            else:
                self.put32(sp + 4 * (i - 4), val)
        return self.run(pc)

    def run(self, pc=None):
        self.wait = None
        u = self.u
        try:
            u.emu_start((pc or u.reg_read(UC_ARM_REG_PC)) | 1, RETURN, count=50_000_000)
        except UcError as exc:
            raise RuntimeError(f'ARMNT PC {u.reg_read(UC_ARM_REG_PC):#x}, LR {u.reg_read(UC_ARM_REG_LR):#x}') from exc
        if not self.wait and u.reg_read(UC_ARM_REG_PC) != RETURN:
            raise RuntimeError('ARMNT instruction limit reached')
        return u.reg_read(UC_ARM_REG_R0)

    def initialize(self):
        assert self.start(self.entry, [self.alloc(256), self.alloc(16)]) == 0
        status = self.start(self.handlers['InitializeHandlerEx'], [HANDLE, 0, self.alloc(256)])
        if self.wait:
            # Some builds wait for the worker's init event in InitializeHandlerEx.
            pending, init = self.u.context_save(), self.wait
            self.launch_worker()
            assert self.signaled[init]
            self.u.context_restore(pending)
            status = self.run()
        else:
            # The miniport can finish initialization before its F2 sibling appears.
            self.launch_worker()
        assert status == 0 and self.worker is not None
        assert self.start(self.handlers['RestartHandler'], [self.adapter, self.alloc(64)]) == 0
        self.pump()
        return self

    def launch_worker(self):
        self.start(self.thread_entry, [self.thread_arg], worker=True)
        assert self.wait
        self.worker = self.u.context_save()

    def pump(self):
        self.u.context_restore(self.worker)
        self.run()
        assert self.wait
        self.worker = self.u.context_save()

    def string(self, p):
        count, _, buf = struct.unpack('<HHI', self.read(p, 8))
        return self.read(buf, count).decode('utf-16le')

    def mdi(self, p, n):
        mdl = self.alloc(self.k['MDL'])
        self.mdls[mdl] = (p, n)
        self.put32(mdl + self.k['MDL.MappedSystemVa'], p)
        self.put32(mdl + self.k['MDL.ByteCount'], n)
        return mdl

    def nbl(self, mdl, offset, n):
        buf, size = self.mdls[mdl]
        assert offset < size and n <= sum(length for _, length in self.mdl_chunks(mdl, offset))
        nb = self.alloc(self.k['NET_BUFFER'])
        for field, val in [('CurrentMdl', mdl), ('MdlChain', mdl), ('DataLength', n), ('CurrentMdlOffset', offset), ('DataOffset', offset)]:
            self.put32(nb + self.k['NET_BUFFER.' + field], val)
        self.nbs[nb] = buf + offset
        nbl = self.alloc(self.k['NET_BUFFER_LIST'])
        self.put32(nbl + self.k['NET_BUFFER_LIST.FirstNetBuffer'], nb)
        return nbl

    def mdl_chunks(self, mdl, offset):
        while mdl:
            buf, size = self.mdls[mdl]
            yield buf + offset, size - offset
            mdl = self.field(mdl, 'MDL', 'Next')
            offset = 0

    def dispatch(self, u, pc, size, unused):
        a, b, c, d = (self.arg(i) for i in range(4))
        name = self.stubs[pc]
        status = 0
        if name == 'NdisMRegisterMiniportDriver':
            assert self.read(d + self.k['NDIS_MINIPORT_DRIVER_CHARACTERISTICS.MajorNdisVersion'], 2) == bytes([6, 30])
            for key in ('InitializeHandlerEx', 'RestartHandler', 'HaltHandlerEx', 'OidRequestHandler', 'CancelOidRequestHandler', 'SendNetBufferListsHandler'):
                self.handlers[key] = self.field(d, 'NDIS_MINIPORT_DRIVER_CHARACTERISTICS', key)
            self.put32(self.arg(4), HANDLE)
        elif name == 'NdisMSetMiniportAttributes':
            assert a == HANDLE
            size = struct.unpack('<H', self.read(b + 2, 2))[0]
            kind = self.read(b, 1)[0]
            self.attributes[kind] = self.read(b, size)
            if kind == self.k['NDIS_OBJECT_TYPE_MINIPORT_ADAPTER_REGISTRATION_ATTRIBUTES']:
                self.adapter = self.field(b, 'NDIS_MINIPORT_ADAPTER_REGISTRATION_ATTRIBUTES', 'MiniportAdapterContext')
        elif name == 'NdisOpenConfigurationEx':
            self.put32(b, HANDLE)
        elif name == 'NdisReadConfiguration':
            assert self.string(d) == 'MochaFactoryMac' and self.arg(4) == self.k['NdisParameterString']
            value = MODEL_MAC.hex(':').encode('utf-16le')
            text = self.alloc(len(value) + 2, value)
            param = self.alloc(self.k['NDIS_CONFIGURATION_PARAMETER'])
            self.put32(param, self.k['NdisParameterString'])
            self.u.mem_write(param + self.k['NDIS_CONFIGURATION_PARAMETER.ParameterData.StringData'], struct.pack('<HHI', len(value), len(value) + 2, text))
            self.put32(a, 0)
            self.put32(b, param)
        elif name == 'NdisMGetDeviceProperty':
            self.put32(b, self.alloc(64))
            self.put32(d, self.alloc(64))
        elif name == 'PsCreateSystemThread':
            self.thread_entry, self.thread_arg = self.arg(5), self.arg(6)
            self.put32(a, 0xa501)
        elif name == 'KeInitializeEvent':
            self.signaled[a] = bool(c)
        elif name == 'KeSetEvent':
            self.signaled[a] = True
        elif name == 'KeClearEvent':
            self.signaled[a] = False
        elif name == 'KeWaitForSingleObject':
            self.wait = a
        elif name == 'ExAllocatePoolWithTag':
            status = self.alloc(b)
        elif name in ('ExFreePoolWithTag', 'NdisFreeNetBufferList', 'IoFreeMdl'):
            assert a not in self.released
            self.released.add(a)
        elif name == 'RtlCompareMemory':
            left, right = self.read(a, c), self.read(b, c)
            status = c if left == right else next(i for i in range(c) if left[i] != right[i])
        elif name == 'KeQueryInterruptTime':
            ticks = (1000 + self.card.ms) * 10000
            u.reg_write(UC_ARM_REG_R1, ticks >> 32)
            status = ticks & 0xffffffff
        elif name == 'KeQuerySystemTime':
            u.mem_write(a, struct.pack('<Q', 134246820000000000 + self.card.ms * 10000))
        elif name == 'KeDelayExecutionThread':
            self.card.ms += max(1, -struct.unpack('<q', self.read(c, 8))[0] // 10000)
        elif name == 'NdisAllocateNetBufferListPool':
            status = 0x5aba
        elif name == 'IoAllocateMdl':
            status = self.mdi(a, b)
        elif name == 'NdisAllocateNetBufferAndNetBufferList':
            assert a == 0x5aba
            status = self.nbl(d, self.arg(4), self.arg(5))
        elif name == 'NdisGetDataBuffer':
            assert b <= self.field(a, 'NET_BUFFER', 'DataLength') and d == 1 and self.arg(4) == 0
            mdl = self.field(a, 'NET_BUFFER', 'CurrentMdl')
            offset = self.field(a, 'NET_BUFFER', 'CurrentMdlOffset')
            buf, size = self.mdls[mdl]
            if b <= size - offset:
                status = buf + offset
            elif c:
                data = b''.join(self.read(ptr, n) for ptr, n in self.mdl_chunks(mdl, offset))
                assert len(data) >= b
                u.mem_write(c, data[:b])
                status = c
                self.fragmented_copies += 1
        elif name == 'NdisMIndicateStatusEx':
            assert a == HANDLE and self.field(b, 'NDIS_STATUS_INDICATION', 'SourceHandle') == HANDLE
            typ = 'NDIS_STATUS_INDICATION'
            event = (self.field(b, typ, 'StatusCode'), self.field(b, typ, 'RequestId'),
                     self.read(self.field(b, typ, 'StatusBuffer'), self.field(b, typ, 'StatusBufferSize')))
            self.events.append(event)
            self.timeline.append(('status', event[0]))
        elif name == 'NdisMOidRequestComplete':
            assert a == HANDLE
            self.completed.append((b, c))
            self.timeline.append(('oid', c))
        elif name == 'NdisMSendNetBufferListsComplete':
            assert a == HANDLE
            self.tx.append((b, self.field(b, 'NET_BUFFER_LIST', 'Status')))
        elif name == 'NdisMIndicateReceiveNetBufferLists':
            assert (a, c, d, self.arg(4)) == (HANDLE, 0, 1, self.k['NDIS_RECEIVE_FLAGS_RESOURCES'])
            assert self.field(b, 'NET_BUFFER_LIST', 'SourceHandle') == HANDLE
            nb = self.field(b, 'NET_BUFFER_LIST', 'FirstNetBuffer')
            assert not self.field(nb, 'NET_BUFFER', 'Next') and b not in self.released
            context = self.word(b + self.k['NET_BUFFER_LIST.NetBufferListInfo'] + 4 * self.k['MediaSpecificInformation'])
            frame = self.read(self.nbs[nb], self.field(nb, 'NET_BUFFER', 'DataLength'))
            self.rx.append((frame, self.read(context, self.k['DOT11_EXTSTA_RECV_CONTEXT'])))
            self.timeline.append(('rx', len(frame)))
        elif name == 'open_model_bus':
            assert b and c
            u.mem_write(d, struct.pack('<6I', 0, *[self.calls[n] for n in ('direct', 'extended', 'enable', 'delay', 'now')]))
        elif name == 'direct':
            ptr = self.arg(4)
            data = model.array(self.read(ptr, 1))
            status = self.card.direct(None, b, c, d, data)
            if not c:
                u.mem_write(ptr, bytes(data))
        elif name == 'extended':
            addr, ptr, n = (self.arg(i) for i in (4, 5, 6))
            data = model.array(self.read(ptr, n))
            status = self.card.extended(None, b, c, d, addr, data, n)
            if not c:
                u.mem_write(ptr, bytes(data))
        elif name == 'enable':
            status = self.card.enable(None, b, c)
        elif name == 'delay':
            self.card.ms += max(1, (b + 999) // 1000)
        elif name == 'now':
            status = self.card.ms
        elif name not in ('NdisCloseConfiguration', 'KeInitializeSpinLock', 'KeAcquireSpinLockRaiseToDpc',
                          'KeReleaseSpinLock', 'MmBuildMdlForNonPagedPool'):
            raise AssertionError(f'unmodeled OS call {name}')
        u.reg_write(UC_ARM_REG_R0, status & 0xffffffff)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        if self.wait:
            u.emu_stop()
