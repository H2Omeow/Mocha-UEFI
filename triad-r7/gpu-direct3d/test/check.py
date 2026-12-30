#!/usr/bin/python3 -B
"""Runs the real mochad3d.exe and mochaum.dll on this computer, with Windows, its graphics kernel and the chip played by
Python. No virtual machine, no part of Windows. It shows that the driver starts, makes everything, gives the chip only words
that it knows and addresses that are mapped, waits for its fences, and gives everything back. What the chip draws can only be
seen on the tablet; what it copies and clears is played here, so the scenes that need no more than that must pass."""
import argparse
import json
import hashlib
import struct
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import build                                                        # noqa: E402
import layouts                                                      # noqa: E402
from arm import Arm, Fault, UC_PROT_READ, UC_PROT_WRITE             # noqa: E402
from gpu import Gpu, Wrong                                          # noqa: E402

GPU_MEMORY, GPU_BYTES = 0x30000000, 0x40000000
PENDING, BAD, GONE = 0x103, 0xc000000d, 0xc00002b6


class World(Arm):
    def __init__(self, layout, arguments='', environment=None, ini=None, windows='C:\\Windows', program='C:\\Test\\mochad3d.exe',
                 features=1, old=b''):
        super().__init__()
        self.layout = layout
        self.gpu = Gpu(self, build.MESA / 'src/nouveau/headers/nvidia/classes')
        self.uc.mem_map(0x7d000000, 0x10000)                        # what the graphics kernel shows to programs
        self.shared, self.next_shared = 0x7d000000, 0x7d000000
        self.gpu_top = GPU_MEMORY
        self.free_memory = {}
        self.handle, self.objects = 0x40000040, {}
        self.va = 1 << 20
        self.environment = {'MOCHA_FEW': '1', **(environment or {})}
        self.program, self.windows, self.arguments, self.ini = program, windows, arguments, ini
        self.old = self.before = old                                          # a log that is there already
        self.files, self.next_file = {}, 0x100
        self.text_out = ''
        self.last_error = 0
        self.started = time.time()
        self.paths = {}
        self.slots = {}
        self.command_line = None
        self.modules = {}
        self.over = None
        self.kernel_calls = {}
        self.slow = 0                                               # fences that are asked for this often before they pass
        self.fail = {}                                              # name of a call: which one of them fails
        self.waiting = []
        self.stops, self.quiet = (), 0                              # the GPU stops in these submissions; so many fences pass all the same
        self.gone = None                                            # the device that Windows took away
        self.features = features                                    # of the kernel driver: 1 copies to windows by itself, version 1 has none
        self.pictures = []                                          # private data of all that others may open
        self.primaries, self.seen = {}, []                       # for the screen: where the GPU finds them; the draws that have to do with them

    # ---------------------------------------------------------------- structures
    def field(self, kind, at, name, size=4):
        f, _ = self.layout[kind]
        key = next(k for k in f if k == name or k.endswith('.' + name))
        return int.from_bytes(self.read(at + f[key], size), 'little')

    def put(self, kind, at, name, value, size=4):
        f, _ = self.layout[kind]
        key = next(k for k in f if k == name or k.endswith('.' + name))
        self.write(at + f[key], (value & (1 << 8 * size) - 1).to_bytes(size, 'little'))

    def new(self, kind, **what):
        self.handle += 0x40
        self.objects[self.handle] = dict(kind=kind, **what)
        return self.handle

    def object(self, handle, kind):
        o = self.objects.get(handle)
        if not o or o['kind'] != kind:
            raise Fault(f'{handle:#x} is no {kind} but {o and o["kind"]}')
        return o

    def counted(self, name):
        n = self.kernel_calls[name] = self.kernel_calls.get(name, 0) + 1
        return self.fail.get(name) == n

    # ---------------------------------------------------------------- the graphics kernel
    def w_D3DKMTEnumAdapters2(self):
        p = self.arg(0)
        a = self.field('D3DKMT_ENUMADAPTERS2', p, 'pAdapters')
        self.adapter = self.new('adapter')
        self.put('D3DKMT_ADAPTERINFO', a, 'hAdapter', self.adapter)
        self.put('D3DKMT_ENUMADAPTERS2', p, 'NumAdapters', 1)

    def w_D3DKMTQueryAdapterInfo(self):
        p = self.arg(0)
        self.object(self.field('D3DKMT_QUERYADAPTERINFO', p, 'hAdapter'), 'adapter')
        if self.field('D3DKMT_QUERYADAPTERINFO', p, 'Type') != 0 or self.field('D3DKMT_QUERYADAPTERINFO', p, 'PrivateDriverDataSize') != 72:
            return BAD
        a = self.field('D3DKMT_QUERYADAPTERINFO', p, 'pPrivateDriverData')
        self.write(a, bytes(72))
        for name, v in dict(magic=0x4147504d, abi=1, bytes=72, boot0=0x0ea000a1, chipset=0xea, engine=2, clock_khz=252000, gpcs=1, tpcs=1,
                            class_3d=0xa297, class_compute=0xa0c0, class_copy=0xa0b5, class_2d=0x902d, class_m2mf=0xa040, graphics_ready=1, features=self.features).items():
            self.put('MOCHA_GPU_ADAPTER', a, name, v)

    def w_D3DKMTCreateDevice(self):
        self.object(self.field('D3DKMT_CREATEDEVICE', self.arg(0), 'hAdapter'), 'adapter')
        self.put('D3DKMT_CREATEDEVICE', self.arg(0), 'hDevice', self.new('device'))

    def w_D3DKMTDestroyDevice(self):
        self.object(self.u32(self.arg(0)), 'device')
        self.gone = None
        del self.objects[self.u32(self.arg(0))]

    def show(self, bytes_=8):
        self.next_shared += 64
        self.write(self.next_shared, bytes(bytes_))
        return self.next_shared

    def w_D3DKMTCreatePagingQueue(self):
        p, k = self.arg(0), 'D3DKMT_CREATEPAGINGQUEUE'
        if self.counted('CreatePagingQueue'):
            return BAD
        self.object(self.field(k, p, 'hDevice'), 'device')
        at = self.show()
        self.put(k, p, 'hPagingQueue', self.new('queue', at=at, value=0))
        self.put(k, p, 'hSyncObject', self.new('sync', at=at))
        self.put(k, p, 'FenceValueCPUVirtualAddress', at)

    def w_D3DKMTDestroyPagingQueue(self):
        self.object(self.u32(self.arg(0)), 'queue')
        at = self.objects.pop(self.u32(self.arg(0)))['at']
        for h in [h for h, o in self.objects.items() if o['kind'] == 'sync' and o.get('at') == at]:
            del self.objects[h]                                     # it goes with its queue

    def w_D3DKMTGetDeviceState(self):
        p, k = self.arg(0), 'D3DKMT_GETDEVICESTATE'
        self.object(self.field(k, p, 'hDevice'), 'device')
        if self.field(k, p, 'StateType') != 1:
            return BAD
        self.write(p + 8, struct.pack('<I', 3 if self.gone else 1))          # hung, active

    def w_D3DKMTEscape(self):
        p, k = self.arg(0), 'D3DKMT_ESCAPE'
        self.object(self.field(k, p, 'hAdapter'), 'adapter')
        a, size = self.field(k, p, 'pPrivateDriverData'), self.field(k, p, 'PrivateDriverDataSize')
        if self.field(k, p, 'Type') or size != self.layout['MOCHA_GPU_STATE'][1] or self.field('MOCHA_GPU_STATE', a, 'magic') != 0x5347504d:
            return BAD
        self.put('MOCHA_GPU_STATE', a, 'fault_in', 4)
        self.put('MOCHA_GPU_STATE', a, 'stops', self.kernel_calls.get('SubmitCommand', 0))
        self.write(a + self.layout['MOCHA_GPU_STATE'][0]['fault'], struct.pack('<8I', 0x200000, 0xa2971614, 0, 16, 0, 0, 0, 0))

    def w_D3DKMTCreateAllocation2(self):
        p, k, one = self.arg(0), 'D3DKMT_CREATEALLOCATION', 'D3DDDI_ALLOCATIONINFO2'
        if self.counted('CreateAllocation2'):
            return 0xc0000017
        self.object(self.field(k, p, 'hDevice'), 'device')
        if self.field(k, p, 'NumAllocations') != 1:
            raise Fault('allocations are made one by one')
        a = self.field(k, p, 'pAllocationInfo2')
        d, n = self.field(one, a, 'pPrivateDriverData'), self.field(one, a, 'PrivateDriverDataSize')
        size = self.field('MOCHA_GPU_ALLOCATION', d, 'bytes', 8)
        if n < 40 or self.field('MOCHA_GPU_ALLOCATION', d, 'magic') != 0x4c47504d or self.field('MOCHA_GPU_ALLOCATION', d, 'abi') != 1 \
                or not size or size > 1 << 30 or size & 4095:
            raise Fault(f'the kernel driver refuses this allocation: {self.read(d, min(n, 60)).hex()}')
        primary, flags = self.field(one, a, 'Flags'), self.field('MOCHA_GPU_ALLOCATION', d, 'flags')
        if primary not in (0, 1) or primary and (self.field(one, a, 'VidPnSourceId') or not self.features & 2) or primary != flags >> 1:
            raise Fault(f'a picture for the screen: {primary}, flags {flags}')
        if n > 40:
            self.pictures.append(self.read(d, n))
        if self.free_memory.get(size):
            host = self.free_memory[size].pop()
        else:
            host, self.gpu_top = self.gpu_top, self.gpu_top + size
            if self.gpu_top > GPU_MEMORY + GPU_BYTES:
                raise Fault('no more memory for the GPU')
            self.uc.mem_map(host, size, UC_PROT_READ | UC_PROT_WRITE)
        self.write(host, b'\xa5' * min(size, 1 << 20))              # what was there before is no zero
        self.put(one, a, 'hAllocation', self.new('allocation', size=size, host=host, private=self.read(d, n), resident=0, va=0, locked=0, flags=flags))

    def w_D3DKMTDestroyAllocation2(self):
        p, k = self.arg(0), 'D3DKMT_DESTROYALLOCATION2'
        for i in range(self.field(k, p, 'AllocationCount')):
            h = self.u32(self.field(k, p, 'phAllocationList') + 4 * i)
            o = self.object(h, 'allocation')
            if o['locked'] or o['va']:
                raise Fault(f'allocation {h:#x} goes while it is locked {o["locked"]} or mapped at {o["va"]:#x}')
            self.free_memory.setdefault(o['size'], []).append(o['host'])
            del self.objects[h]

    def paging(self, queue):
        q = self.object(queue, 'queue')
        q['value'] += 1
        self.waiting.append((q['at'], q['value']))
        self.settle()
        return q['value']

    def settle(self):
        for at, v in self.waiting:
            self.write(at, struct.pack('<Q', v))
        self.waiting = []

    def w_D3DKMTMakeResident(self):
        p, k = self.arg(0), 'D3DDDI_MAKERESIDENT'
        if self.counted('MakeResident'):
            return 0xc0000017
        for i in range(self.field(k, p, 'NumAllocations')):
            self.object(self.u32(self.field(k, p, 'AllocationList') + 4 * i), 'allocation')['resident'] += 1
        self.put(k, p, 'PagingFenceValue', self.paging(self.field(k, p, 'hPagingQueue')), 8)
        return PENDING

    def w_D3DKMTMapGpuVirtualAddress(self):
        p, k = self.arg(0), 'D3DDDI_MAPGPUVIRTUALADDRESS'
        if self.counted('MapGpuVirtualAddress'):
            return 0xc0000017
        h = self.field(k, p, 'hAllocation')
        o = self.object(h, 'allocation')
        size = self.field(k, p, 'SizeInPages', 8) << 12
        low, high = self.field(k, p, 'MinimumAddress', 8), self.field(k, p, 'MaximumAddress', 8)
        if not o['resident'] or size != o['size'] or self.field(k, p, 'Protection', 8) & 1 != 1:
            raise Fault(f'allocation of {o["size"]:#x} mapped with {size:#x}, resident {o["resident"]}')
        va = self.va = max(self.va, low)
        self.va += size + 0x10000 & ~0xffff                         # a gap behind each, to notice who goes too far
        if va + size > high:
            raise Fault('the addresses are used up')
        kind = self.field(k, p, 'DriverProtection', 8) >> 32
        self.gpu.map(va, size, o['host'], kind, h)
        o['va'] = va
        if o['flags'] & 2:
            self.primaries[h] = va
        self.put(k, p, 'VirtualAddress', va, 8)
        self.put(k, p, 'PagingFenceValue', self.paging(self.field(k, p, 'hPagingQueue')), 8)
        return PENDING

    def w_D3DKMTFreeGpuVirtualAddress(self):
        p, k = self.arg(0), 'D3DKMT_FREEGPUVIRTUALADDRESS'
        va, size = self.field(k, p, 'BaseAddress', 8), self.field(k, p, 'Size', 8)
        for o in self.objects.values():
            if o['kind'] == 'allocation' and o['va'] == va:
                if o['size'] != size:
                    raise Fault('a part of an address range is given back')
                o['va'] = 0
                self.gpu.unmap(va)
                return 0
        raise Fault(f'{va:#x} was not mapped')

    def w_D3DKMTLock2(self):
        p, k = self.arg(0), 'D3DKMT_LOCK2'
        if self.counted('Lock2'):
            return 0xc0000017
        o = self.object(self.field(k, p, 'hAllocation'), 'allocation')
        if not o['flags'] & 1:
            raise Fault('the processor cannot read this memory')
        o['locked'] += 1
        self.put(k, p, 'pData', o['host'])

    def w_D3DKMTUnlock2(self):
        o = self.object(self.field('D3DKMT_UNLOCK2', self.arg(0), 'hAllocation'), 'allocation')
        if not o['locked']:
            raise Fault('unlocked too often')
        o['locked'] -= 1
        return GONE if self.gone else 0

    def w_D3DKMTCreateContextVirtual(self):
        p, k = self.arg(0), 'D3DKMT_CREATECONTEXTVIRTUAL'
        if self.counted('CreateContextVirtual') or self.field(k, p, 'NodeOrdinal') or self.field(k, p, 'EngineAffinity') != 1:
            return BAD
        self.put(k, p, 'hContext', self.new('context'))

    def w_D3DKMTDestroyContext(self):
        self.object(self.u32(self.arg(0)), 'context')
        del self.objects[self.u32(self.arg(0))]

    def w_D3DKMTCreateSynchronizationObject2(self):
        p, k = self.arg(0), 'D3DKMT_CREATESYNCHRONIZATIONOBJECT2'
        if self.counted('CreateSynchronizationObject2') or self.field(k, p, 'Info.Type') != 5:
            return BAD
        at = self.show()
        self.put(k, p, 'FenceValueCPUVirtualAddress', at)
        self.put(k, p, 'hSyncObject', self.new('sync', at=at))

    def w_D3DKMTDestroySynchronizationObject(self):
        self.object(self.u32(self.arg(0)), 'sync')
        del self.objects[self.u32(self.arg(0))]

    def w_D3DKMTSubmitCommand(self):
        p, k = self.arg(0), 'D3DKMT_SUBMITCOMMAND'
        if self.counted('SubmitCommand'):
            return 0xc01e0200
        if self.field(k, p, 'BroadcastContextCount') != 1:
            return BAD
        self.object(self.field(k, p, 'BroadcastContext'), 'context')
        if self.kernel_calls['SubmitCommand'] in self.stops:
            self.gone, self.passing = True, self.quiet
            return 0
        self.gpu.run(self.field(k, p, 'Commands', 8), self.field(k, p, 'CommandLength'))

    def drawn(self, r):
        """At every draw: is it into a picture for the screen, and does the pixel shader read one? By their addresses."""
        if not self.primaries:
            return
        names = {va: i for i, va in enumerate(self.primaries.values())}
        table, limit = r[0x1574] << 32 | r[0x1578], r[0x157c]
        a = self.gpu.handle_at                                      # where the first picture of the pixel shader is named
        i = self.u32(self.gpu.at(a, 4, 'the name of a picture')) & 0xfffff if a else limit + 1
        read = None
        if i <= limit:
            low, high = struct.unpack('<2I', self.read(self.gpu.at(table + 32 * i + 4, 8, 'the table of pictures'), 8))
            read = names.get((high & 0xff) << 32 | low)
        into = names.get(r[0x800] << 32 | r[0x804])
        if (into, read) != (None, None):
            self.seen.append((into, read))

    def w_D3DKMTSignalSynchronizationObjectFromGpu(self):
        p, k = self.arg(0), 'D3DKMT_SIGNALSYNCHRONIZATIONOBJECTFROMGPU'
        self.object(self.field(k, p, 'hContext'), 'context')
        o = self.object(self.u32(self.field(k, p, 'ObjectHandleArray')), 'sync')
        value = int.from_bytes(self.read(self.field(k, p, 'MonitoredFenceValueArray'), 8), 'little')
        if value != int.from_bytes(self.read(o['at'], 8), 'little') + 1:
            raise Fault(f'the fence jumps to {value}')
        if self.gone:
            if not self.passing:                                    # as seen on the tablet: a moment of peace, then the end of all fences
                value = (1 << 64) - 1
            self.passing = max(0, self.passing - 1)
        self.write(o['at'], struct.pack('<Q', value))

    def w_D3DKMTWaitForSynchronizationObjectFromCpu(self):
        p, k = self.arg(0), 'D3DKMT_WAITFORSYNCHRONIZATIONOBJECTFROMCPU'
        o = self.object(self.u32(self.field(k, p, 'ObjectHandleArray')), 'sync')
        value = int.from_bytes(self.read(self.field(k, p, 'FenceValueArray'), 8), 'little')
        if value > int.from_bytes(self.read(o['at'], 8), 'little'):
            raise Fault(f'a wait for {value}, which nobody will signal')

    # ---------------------------------------------------------------- the rest of Windows
    def w_LoadLibraryW(self):
        name = self.wide(self.arg(0)).lower().rsplit('\\', 1)[-1]
        if name not in self.paths:
            self.last_error = 126
            return 0
        if name not in self.images:
            entry, _ = self.load(self.paths[name])
            base = self.images[name][0]
            if not self.call(entry, base, 1, 0):
                raise Fault(f'{name} does not start')
        return self.images[name][0]

    def w_GetProcAddress(self):
        for name, (base, size, pe, exports) in self.images.items():
            if base == self.arg(0):
                return exports.get(self.text(self.arg(1)), 0)
        return 0

    def w_FreeLibrary(self):
        for name, (base, size, pe, exports) in self.images.items():
            if base == self.arg(0):
                self.call(base + pe.OPTIONAL_HEADER.AddressOfEntryPoint, base, 0, 0)
                return 1
        raise Fault('not a library')

    def w_GetModuleFileNameW(self):
        s = self.program[:self.arg(2) - 1]
        self.write(self.arg(1), (s + '\0').encode('utf-16le'))
        return len(s)

    def w_GetModuleFileNameA(self):
        s = self.program[:self.arg(2) - 1]
        self.write(self.arg(1), s.encode() + b'\0')
        return len(s)

    def w_GetWindowsDirectoryW(self):
        self.write(self.arg(0), (self.windows + '\0').encode('utf-16le'))
        return len(self.windows)

    def w_GetTempPathW(self):
        s = 'C:\\Temp\\'
        self.write(self.arg(1), (s + '\0').encode('utf-16le'))
        return len(s)

    def w_CreateFileW(self):
        name = self.wide(self.arg(0))
        if name.lower().endswith('mochaum.ini') and self.ini is None:
            self.last_error = 2
            return 0xffffffff
        self.next_file += 4
        kept = self.old if name.lower().endswith('.log') and self.arg(4) == 4 else b''             # opened always, or made anew
        if self.arg(4) == 2 and name.lower().endswith('.log'):
            self.old = b''
            self.files = {h: f for h, f in self.files.items() if f[0] != name}
        self.files[self.next_file] = [name, self.ini if name.lower().endswith('mochaum.ini') else kept, 0]
        return self.next_file

    def w_ReadFile(self):
        h, at, n, got, _ = self.args(5)
        f = self.files[h]
        part = f[1][f[2]:f[2] + n]
        f[2] += len(part)
        self.write(at, part)
        self.put32(got, len(part))
        return 1

    def w_WriteFile(self):
        h, at, n, got, _ = self.args(5)
        data = self.read(at, n)
        if h in self.files:
            self.files[h][1] += data
        else:
            self.text_out += data.decode('latin-1')
        if got:
            self.put32(got, n)
        return 1

    def w_CloseHandle(self): return 1
    def w_GetFileSize(self): return len(self.files[self.arg(0)][1])
    def w_FlushFileBuffers(self): return 1
    def w_GetStdHandle(self): return 7
    def w_GetLastError(self): return self.last_error
    def w_GetProcessHeap(self): return 0x10

    def w_HeapAlloc(self):
        a = self.malloc(self.arg(2))
        if self.arg(1) & 8:
            self.write(a, bytes(self.arg(2)))
        return a

    def w_HeapFree(self):
        self.free(self.arg(2))
        return 1

    def w_GetCommandLineW(self):
        if self.command_line is None:
            s = (f'"{self.program}" {self.arguments}\0').encode('utf-16le')
            self.command_line = self.malloc(len(s))
            self.write(self.command_line, s)
        return self.command_line

    def w_GetEnvironmentVariableA(self):
        v = self.environment.get(self.text(self.arg(0)))
        if v is None:
            self.last_error = 203
            return 0
        if self.arg(2) > len(v):
            self.write(self.arg(1), v.encode() + b'\0')
            return len(v)
        return len(v) + 1

    def w_getenv(self):
        v = self.environment.get(self.text(self.arg(0)))
        if v is None:
            return 0
        a = self.malloc(len(v) + 1)
        self.write(a, v.encode() + b'\0')
        return a

    def w_ExitProcess(self):
        self.over = self.arg(0)
        self.uc.emu_stop()

    def w_GlobalMemoryStatusEx(self):
        self.write(self.arg(0) + 8, struct.pack('<2Q', 2 << 30, 1 << 30))
        return 1

    def now(self): return time.time() - self.started

    def w_QueryPerformanceFrequency(self):
        self.write(self.arg(0), struct.pack('<Q', 10 ** 7))
        return 1

    def w_QueryPerformanceCounter(self):
        self.write(self.arg(0), struct.pack('<Q', int(self.now() * 1e7)))
        return 1

    def w_GetTickCount(self): return int(self.now() * 1000)
    def w_GetTickCount64(self): return (int(self.now() * 1000),)
    def w_GetSystemTimeAsFileTime(self): self.write(self.arg(0), struct.pack('<Q', 132539328000000000 + int(self.now() * 1e7)))
    def w_Sleep(self): return 0
    def w_SwitchToThread(self): return 0
    def w_SetThreadExecutionState(self): return 1
    def w_GetCurrentThreadId(self): return 1234
    def w_GetCurrentProcessId(self): return 4711
    def w_GetCurrentThread(self): return 0xfffffffe
    def w_GetCurrentProcess(self): return 0xffffffff
    def w_GetCurrentProcessorNumber(self): return 0
    def w_OutputDebugStringA(self): self.output.append(self.text(self.arg(0)))
    def w_IsDebuggerPresent(self): return 0
    def w_GetConsoleWindow(self): return 1

    def w_GetSystemInfo(self):
        self.write(self.arg(0), struct.pack('<9I', 5, 4096, 0x10000, 0x7ffeffff, 15, 4, 0, 0x10000, 0))

    # one thread: a lock is free, or the program would hang for ever
    def lock(self, held):
        a = self.arg(0)
        if self.u32(a) not in (0, 0xcdcdcdcd) and held:
            raise Fault(f'lock {a:#x} is taken a second time')
        self.put32(a, int(held))

    def w_InitializeSRWLock(self): self.put32(self.arg(0), 0)
    def w_AcquireSRWLockExclusive(self): self.lock(True)
    def w_ReleaseSRWLockExclusive(self): self.lock(False)
    def w_AcquireSRWLockShared(self): self.lock(True)
    def w_ReleaseSRWLockShared(self): self.lock(False)
    def w_InitializeConditionVariable(self): self.put32(self.arg(0), 0)
    def w_WakeAllConditionVariable(self): return 0
    def w_WakeConditionVariable(self): return 0

    def w_InitializeCriticalSection(self): self.write(self.arg(0), bytes(24))

    def w_EnterCriticalSection(self): self.put32(self.arg(0) + 8, self.u32(self.arg(0) + 8) + 1)
    def w_TryEnterCriticalSection(self):
        self.w_EnterCriticalSection()
        return 1

    def w_LeaveCriticalSection(self):
        n = self.u32(self.arg(0) + 8)
        if not n:
            raise Fault('a lock is given back that nobody has')
        self.put32(self.arg(0) + 8, n - 1)

    def w_DeleteCriticalSection(self): return 0

    def w_InitOnceExecuteOnce(self):
        once, f, p, context = self.args(4)
        if not self.u32(once):
            self.put32(once, 2)
            if not self.call(f, once, p, context):
                raise Fault('something to be done once failed')
        return 1

    def w_TlsAlloc(self):
        self.slots[len(self.slots)] = 0
        return len(self.slots) - 1

    def w_TlsGetValue(self): return self.slots.get(self.arg(0), 0)
    def w_TlsSetValue(self):
        self.slots[self.arg(0)] = self.arg(1)
        return 1

    def w_TlsFree(self): return 1

    # ---------------------------------------------------------------- the end
    def left(self):
        kinds = {}
        for o in self.objects.values():
            if o['kind'] != 'adapter':
                kinds[o['kind']] = kinds.get(o['kind'], 0) + 1
        return kinds


def refused(call):
    def w(self):
        return GONE if self.gone else call(self)
    return w


for _n in ('CreateAllocation2', 'MakeResident', 'MapGpuVirtualAddress', 'Lock2', 'CreateContextVirtual', 'CreateSynchronizationObject2', 'CreatePagingQueue',
           'WaitForSynchronizationObjectFromCpu'):
    setattr(World, 'w_D3DKMT' + _n, refused(getattr(World, 'w_D3DKMT' + _n)))


def start(folder, layout, arguments='direct', **more):
    w = World(layout, arguments, **more)
    w.paths = {'mochaum.dll': folder / 'mochaum.dll'}
    w.read_map('mochaum.dll', folder / 'mochaum.map')
    entry, _ = w.load(folder / 'mochad3d.exe')
    w.entry = entry
    return w


# What only the real GPU can show, since nothing is drawn here. programs.py works out the shaders behind most of these.
NEEDS_GPU = {'a triangle', 'colours that run over it', 'a shader with a loop, branches, division, root, power, logarithm and sine',
             'a shader with switches, an early return and tables', 'a picture asked in every way', 'a geometry shader',
             'a triangle from nothing but the numbers of its corners', 'numbers and data of the corners together',
             'which triangle it is', 'which side of it is seen', 'which triangle it is and which side of it is seen', 'four dots drawn large',
             'the same, smooth', '24000 different dots, one to one', 'the nearer one stays in front', 'without depth the later one does', 'half through',
             'one rectangle in four places', 'and how many dots it drew', 'many small ones', 'only inside the shape in the stencil', 'the stencil can be cleared',
             'only inside a frame'}
ALL = NEEDS_GPU | {'open', 'shaders and states are made', 'a picture to draw on', 'clear it', 'a picture to draw with', 'a depth buffer', 'a shape that writes no colour',
                   'a picture for a window', 'pictures for a turned screen', 'the GPU says when it is done', 'a picture of the size of the screen', 'a cube, many times', 'the device is alive at the end'}
# Direct3D 10.1: the scenes of before without the last one, and new ones
NEWER_GPU = {'four neighbours at once', 'which size of a picture fits', 'how many samples there are and where they lie', 'the same with two', 'soft edges with two', 'edges between the samples', 'soft edges',
             'only some samples are written', 'the shader says which ones', 'the nearer one stays in front in every sample', 'the shader runs for each sample',
             'a value at the place of each sample', 'a value at a place that is covered', 'all their sides', 'two targets, one half through and one not',
             'corners with more than sixteen registers', 'and it can be drawn with'}
NEWER = ALL - {'a picture of the size of the screen', 'a cube, many times', 'many small ones'} | NEWER_GPU | {
    'this is Direct3D 10.1', 'shaders and states for it are made', 'a picture with four samples for each dot', 'a picture with two samples for each dot', 'four samples become one', 'two samples become one',
    'a depth buffer with four samples', 'four samples for the usual formats', 'two samples for the usual formats', 'two cubes in one picture', 'a compressed picture',
    'numbers become a compressed picture and numbers again'}
# the draws with several samples: samples of a dot, how often the shader runs for a dot, smooth edges, which samples may be written
FOUR = {(2, 1, 1, 0xffff): 1, (4, 1, 1, 0xffff): 5, (4, 1, 1, 5): 1, (4, 4, 1, 0xffff): 2}
OTHER, DWM, OF_WINDOWS = 'C:\\Test\\other.exe', 'C:\\Windows\\System32\\dwm.exe', 'C:\\Windows\\System32\\notepad.exe'
# who gets 10.1: every program outside the Windows folder, if mochaum.ini does not take it away
NEWER_NOT, NEWER_ALL_THE_SAME = (b'=mochad3d.exe', b'=Other.exe', b'=*'), (b'+Other.exe', b'+notepad.exe')
# name, how it is started, which call of the kernel fails, what must come out: all: every test, open: no more than the first one, end: whatever the
# tests say, it comes to its end, says that something is wrong and leaves nothing behind; stop: the same, and the tests behind it are done, too;
# screen: as all, with the pictures for the screen; again: those are right once there is a new device
SCENES = [
    ('as usual', {}, {}, 'all'),
    ('as usual, with a log', {'ini': b'log\r\n'}, {}, 'all'),
    ('with version 1 of the kernel driver, which copies nothing', {'features': 0}, {}, 'all'),
    ('a program that is on the list', {'program': OTHER, 'ini': b'first.exe\r\nOther.EXE\r\n'}, {}, 'all'),
    ('a program that is not on the list', {'program': OTHER}, {}, 'open'),
    ('the program that draws the desktop', {'program': DWM, 'ini': b'*\r\ndwm.exe\r\n'}, {}, 'open'),
    ('the same, when the screen belongs to the GPU', {'program': DWM, 'features': 3, 'arguments': 'direct screen desktop', 'ini': b'log\r\n', 'old': b'from the time before\r\n'}, {}, 'screen'),
    ('and with a log that is too long already', {'program': DWM, 'features': 3, 'arguments': 'direct screen desktop alone', 'ini': b'log\r\n', 'old': b'x' * (4 << 20) + b'y'}, {}, 'screen'),
    ('another program then, without a list', {'program': OTHER, 'features': 3, 'arguments': 'direct screen alone'}, {}, 'screen'),
    ('a program of Windows then', {'program': 'C:\\Windows\\System32\\notepad.exe', 'features': 3, 'ini': b'other.exe\r\n'}, {}, 'all'),
    ('one that is kept away from it', {'program': DWM, 'features': 3, 'ini': b'log\r\n-notepad.exe\r\n-DWM.exe\r\n'}, {}, 'open'),
    ('pictures for the screen, which does not belong to the GPU', {'arguments': 'direct screen alone'}, {}, 'screen'),
    ('the GPU stops while the desktop is drawn', {'program': DWM, 'features': 3, 'arguments': 'direct screen desktop alone'}, {'stops': (12,)}, 'again'),
    ('* does not mean the programs of Windows', {'program': 'C:\\Windows\\System32\\notepad.exe', 'ini': b'*\r\n'}, {}, 'open'),
    ('Direct3D 10.1', {'arguments': 'newer'}, {}, 'newer'),
    ('10.1 for a program that is on the list', {'program': OTHER, 'ini': b'other.exe\r\n', 'arguments': 'newer'}, {}, 'newer'),
    ('10.1 for any program, when the screen belongs to the GPU', {'program': OTHER, 'features': 3, 'arguments': 'newer'}, {}, 'newer'),
    ('10.1 for a program of Windows', {'program': OF_WINDOWS, 'features': 3, 'arguments': 'newer'}, {}, 'open'),
    ('10.1 for a program of Windows that mochaum.ini names', {'program': OF_WINDOWS, 'features': 3, 'ini': b'=*\r\n+notepad.exe\r\n', 'arguments': 'newer'}, {}, 'newer'),
    ('10.1 for the desktop, without a list', {'program': DWM, 'features': 3, 'arguments': 'newer'}, {}, 'open'),
    ('10.1 for one that lies in a folder which begins like that of Windows', {'program': 'C:\\Windows.old\\other.exe', 'features': 3, 'arguments': 'newer'}, {}, 'newer'),
    ('10.1 for one that mochaum.ini names, when the screen belongs to the GPU', {'program': OTHER, 'features': 3, 'ini': b'+Other.exe\r\n', 'arguments': 'newer'}, {}, 'newer'),
    ('10.1 for the desktop, which +* does not mean', {'program': DWM, 'features': 3, 'ini': b'log\r\n+*\r\n', 'arguments': 'newer'}, {}, 'open'),
    ('10.1 for one that has lost it', {'ini': b'=mochad3d.exe\r\n', 'arguments': 'newer'}, {}, 'open'),
    ('10.1 when all have lost it', {'program': OTHER, 'features': 3, 'ini': b'log\r\n=*\r\n', 'arguments': 'newer'}, {}, 'open'),
    ('all have lost it, and 10.0 is as before', {'program': OTHER, 'features': 3, 'ini': b'=*\r\n'}, {}, 'all'),
    ('all have lost it but one', {'program': OTHER, 'features': 3, 'ini': b'=*\r\n+Other.exe\r\n', 'arguments': 'newer'}, {}, 'newer'),
    ('the GPU stops in 10.1', {'arguments': 'newer'}, {'stops': (30,)}, 'newer stop'),
    *((f'{call} fails the {n}. time', {}, {call: n}, 'end') for call, n in (
        ('CreatePagingQueue', 1), ('CreateContextVirtual', 1), ('CreateSynchronizationObject2', 1), ('CreateAllocation2', 1), ('CreateAllocation2', 3),
        ('CreateAllocation2', 9), ('CreateAllocation2', 20), ('CreateAllocation2', 40), ('MakeResident', 2), ('MakeResident', 12), ('MapGpuVirtualAddress', 2), ('MapGpuVirtualAddress', 15), ('Lock2', 1), ('Lock2', 8),
        ('SubmitCommand', 1), ('SubmitCommand', 7))),
    # as on the tablet on 2026-12-27: the GPU stops in the middle of its work
    ('the GPU stops in the 9. submission', {}, {'stops': (9,)}, 'stop'),
    ('the same, noticed later', {}, {'stops': (12,), 'quiet': 2}, 'stop'),
    ('it stops again and again', {}, {'stops': tuple(range(9, 200, 5))}, 'end'),
]


def picture(data):
    """What the kernel driver reads out of a picture that goes to a window, and what is wrong with it"""
    size, flags, name, width, height, pitch, layout, magic, _, bind, kind, tile_mode = struct.unpack_from('<Q11I', data, 8)
    if magic != 0x5047504d or not kind or not width or not height:
        return f'not a picture of ours in blocks: {data.hex()}'
    if name != 21 or layout != 0x80000000 | tile_mode or pitch:                 # D3DDDIFMT_A8R8G8B8
        return f'the kernel driver is told format {name}, layout {layout:#x}, pitch {pitch}; it is stored in blocks {tile_mode:#x}'
    lines = 8 << (tile_mode >> 4 & 15)
    if size < (width * 4 + 63 & ~63) * ((height + lines - 1) // lines * lines):
        return f'{size} bytes are too few for {width}x{height} in blocks of {lines} lines'


def judge(w, want):
    """What is wrong with this run; an empty list if nothing"""
    g, bad = w.gpu, []
    tests = {l[4:].split(': ', 1)[1]: l[:3] for l in w.text_out.splitlines() if l[:4] in ('OK  ', 'NOT ') and ': ' in l}
    not_ok = {n for n, r in tests.items() if r == 'NOT'}
    if w.over is None:
        bad.append('it does not come to its end')
    if g.unknown:
        bad.append(f'words that the chip does not know: {({f"{c:x}:{m:x}": n for (c, m), n in g.unknown.items()})}')
    if w.left():
        bad.append(f'left behind: {w.left()}')
    # Direct3D 10.1 is for programs outside the Windows folder and for whom mochaum.ini names: least of all for the desktop
    ini = w.ini or b''
    newer = any(x in ini for x in NEWER_ALL_THE_SAME) or not w.program.startswith('C:\\Windows\\') and not any(x in ini for x in NEWER_NOT)
    said = {l.strip() for l in w.text_out.splitlines() if l.startswith('  it offers')}
    if said - {OFFERS[newer]} or (not said and tests.get('open') == 'OK '):
        bad.append(f'the versions that Windows is told: {said}')
    if want in ('all', 'screen', 'newer'):
        alone = 'alone' in w.arguments
        names = NEWER if want == 'newer' else ({'open', 'shaders and states are made', 'the device is alive at the end'} if alone else ALL) | \
            ({'pictures for the screen'} if 'screen' in w.arguments else set())
        if set(tests) != names:
            bad.append(f'tests missing or new: {sorted(set(tests) ^ names)}')
        if not_ok - NEEDS_GPU - NEWER_GPU:
            bad.append(f'wrong: {sorted(not_ok - NEEDS_GPU - NEWER_GPU)}')
        four = {k: n for k, n in g.samples.items() if k[:3] != (1, 1, 0) or k[3] != 0xffff}
        if four != (FOUR if want == 'newer' else {}):
            bad.append(f'draws with several samples: {four}')
        if not g.draws and w.features & 2 or not g.submissions:
            bad.append('nothing was drawn')
        shown = [p for p in w.pictures if struct.unpack_from('<I', p, 16)[0] == 2]
        wrong = [picture(p) for p in w.pictures if struct.unpack_from('<2I', p, 20)[0] != 113]          # one is in a format for no screen
        pictures = 4 + ('desktop' in w.arguments) if want == 'screen' and w.features & 2 else 0
        if len(shown) != pictures or any(wrong) or len(w.pictures) < 1 + len(shown):
            bad.append(f'{len(w.pictures)} pictures for others, {len(shown)} for the screen; ' + '; '.join(filter(None, wrong)))
        if pictures:                                                # see screen() in direct.c; one that lies as a turned screen does comes before, and one more of the desktop
            wanted = [(None, 0), (None, 1), (1, None), (2, None), (None, 2), (None, 0), (0, None), (1, None), (None, 1), (None, 2), (2, None), (0, None)]
            seen = [tuple(None if x is None else x - (pictures - 3) for x in p) for p in w.seen]
            if seen != wanted:
                bad.append(f'pictures for the screen (drawn into, read): {seen}')
        logs = [n for n, *_ in w.files.values() if n.endswith('.log')]
        if w.ini and b'log' in w.ini and logs != [f'C:\\Temp\\\\mochaum-{w.program.split(chr(92))[-1]}{"-4711" if w.program == DWM else ""}.log']:
            bad.append(f'the log is {logs}')
        if w.program == DWM and w.ini and b'log' in w.ini:       # what was there before stays, unless it is too much
            log = next(d for n, d, _ in w.files.values() if n.endswith('.log'))
            before = w.before if len(w.before) <= 4 << 20 else b''
            if not log.startswith(before) or b'===== the driver is loaded' not in log[len(before):len(before) + 80] or log.count(b'=====') != 1:
                bad.append(f'the log begins with {log[:80]}')
    elif want in ('stop', 'newer stop'):
        ends = {'the device is alive at the end', 'open again'} | ({'numbers become a compressed picture and numbers again'} if 'newer' in want else {'many small ones', 'a cube, many times'})
        if 'the GPU stopped here' not in w.text_out or 'in 4: 00200000 a2971614 00000000 00000010' not in w.text_out:
            bad.append('nobody says that the GPU stopped')
        if not ends <= set(tests) or tests['the device is alive at the end'] != 'OK ' or tests['open again'] != 'OK ':
            bad.append(f'the rest was not tried: {tests}')
    elif want == 'again':
        if 'the GPU stopped here' not in w.text_out or 'NOT driver alone: pictures for the screen' not in w.text_out:
            bad.append('nobody says that the GPU stopped')
        if not {'open again', 'pictures for the screen'} <= set(tests) or not_ok:
            bad.append(f'a new device does not work: {tests}')
    elif want == 'open':
        if tests != {'open': 'NOT'} or g.submissions:
            bad.append(f'it was let in: {tests}, {g.submissions} submissions')
    elif not not_ok or not w.over:
        bad.append(f'nobody notices it; exit {w.over}')
    return bad


OFFERS = 'it offers 3 versions, the highest 000a0009, levels 1', 'it offers 6 versions, the highest 000a000a, levels 3'
PROGRAMS = 'the shaders, worked out dot by dot', 'the same for Direct3D 10.1, with the new ones'


def play(job):
    folder, layout, number, log = job
    name, more, fail, want = SCENES[number]
    w = start(folder, layout, **more)
    w.fail = {k: v for k, v in fail.items() if k not in ('stops', 'quiet')}
    w.stops, w.quiet = fail.get('stops', ()), fail.get('quiet', 0)
    t = time.time()
    try:
        w.call(w.entry)
        bad = judge(w, want)
    except (Fault, Wrong) as e:
        bad = [f'stopped: {e}', f'way: {w.way()}']
    g = w.gpu
    note = f'{time.time() - t:.1f} s; {g.submissions} submissions, {g.words} words, {g.draws} draws, {g.clears} clears, {g.copies} copies, {g.uploads} uploads, ' \
           f'{g.reports} reports; calls {w.kernel_calls}'
    text = w.text_out + ''.join(f'{n}:\n{d.decode("latin-1")}' for n, d, _ in w.files.values() if n.endswith('.log')) + ''.join(w.output)
    return name, bad, note, text if log else ''


def shaders(job):
    import programs
    import shaders as ours
    *where, newer = job
    have = programs.collect(*where, newer)
    wrong = programs.look(have) + (programs.look_newer(have) if newer else [])
    wrong.append(('shaders.h', None if ours.text() == (HERE / 'shaders.h').read_text() else 'is not what shaders.py makes'))
    return PROGRAMS[newer], [f'{n}: {what}' for n, what in wrong if what], '', ''


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('folder', type=Path)
    p.add_argument('--only', type=int, action='append', help='number of a scene; with its text')
    p.add_argument('--workers', type=int, default=6)
    p.add_argument('--write', action='store_true', help='if everything is as it must be: checks.json, which names the files of FOLDER')
    a = p.parse_args()
    if a.write and a.only:
        p.error('--write is for all scenes')
    folder, wrong, begin = a.folder.resolve(), 0, time.time()
    with tempfile.TemporaryDirectory(dir='/var/tmp') as t:
        layout = layouts.read(Path(t))
    with ProcessPoolExecutor(a.workers) as pool:
        jobs = [pool.submit(play, (folder, layout, i, bool(a.only))) for i in a.only or range(len(SCENES))]
        jobs += [] if a.only else [pool.submit(shaders, (folder, layout, newer)) for newer in (False, True)]
        for i, job in enumerate(jobs):
            name, bad, note, text = job.result()
            wrong += bool(bad)
            print('OK ' if not bad else 'NOT', a.only[i] if a.only else i, name, *(f'\n      {x}' for x in bad))
            if text or i == 0:
                print(text + '      ' + note)
    print(f'{len(jobs)} parts, {wrong} wrong, {time.time() - begin:.0f} s')
    if a.write and not wrong:
        sha = lambda f: hashlib.sha256(f.read_bytes()).hexdigest()
        built = json.loads((HERE.parent / 'receipt.json').read_text())
        files = {n: sha(folder / n) for n in ('mochaum.dll', 'mochad3d.exe')}
        if any(built['files'][n]['sha256'] != h for n, h in files.items()):
            print('the receipt is about other files; checks.json is not written')
            return 1
        (HERE.parent / 'checks.json').write_text(json.dumps(dict(
            label='离线', files=files, parts=[n for n, *_ in SCENES] + list(PROGRAMS), wrong=0, needs_the_real_gpu=sorted(NEEDS_GPU | NEWER_GPU),
            not_shown='no picture is drawn here: whether the chip does what the commands say, and the way through Windows\' own Direct3D, only the tablet can show',
            scripts_sha256={f.name: sha(f) for f in sorted(HERE.glob('*.py'))}), indent=1, ensure_ascii=False) + '\n')
        print('checks.json written')
    return bool(wrong)


if __name__ == '__main__':
    raise SystemExit(main())
