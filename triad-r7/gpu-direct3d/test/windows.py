#!/usr/bin/python3 -B
"""Does the tablet's own Windows take our driver? Here the real d3d11.dll and dxgi.dll of 15035 run instruction by instruction on this
computer, with mochaum.dll below them and mochad3d.exe above. What lies below (kernel, registry, window manager) is played as in check.py.

  windows.py WINDOWS FOLDER [--before FOLDER] [--write]     WINDOWS: folder with Microsoft's two files, private copies from the owner's own
                                                            card; they are no part of this project. FOLDER: what build.py has made.
                                                            --before: an older version that Windows has refused; it has to be refused here, too
  windows.py WINDOWS FOLDER --look [--log]                  one run with all it says

On 2026-12-29 Windows made no device for Direct3D 10.1 on the tablet: some formats of one family did not say the same about pictures with
several samples. check.py cannot see that, since it asks only what the test program asks. Three things are looked at here:
  the families   every answer of the driver about formats against the tables in d3d11.dll and the rules that it applies when it makes a device
  10.1           the third part of the test program from its beginning to its end
  10.0           the same for a program that gets 10.0 only, and for one that could have 10.1 and asks for 10.0
No picture is drawn, as in check.py: what only the real GPU can show is wrong here and has to be."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import time

import pefile
from unicorn import UC_HOOK_CODE

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check                                                        # noqa: E402
import layouts                                                      # noqa: E402
from arm import Fault, MASK, TEB                                     # noqa: E402
from check import BAD                                               # noqa: E402
from gpu import Wrong                                               # noqa: E402

FILES = {'d3d11.dll': 'ad2bcdf3a4db870fae79e2a7d892f9b54c6715786a92d6bba8c112e84b2ef16f',
         'dxgi.dll': '69d2a303c6554d5395f631b1faae36b570dc76f8b07b4731f61a4498c63271b7'}
PLACES = {'d3d11.dll': 0x12000000, 'dxgi.dll': 0x13000000, 'mochad3d.exe': 0x400000}
SYSTEM = ('gdi32.dll', 'kernel32.dll', 'user32.dll', 'ntdll.dll', 'kernelbase.dll', 'win32u.dll', 'dwmapi.dll', 'dcomp.dll', 'advapi32.dll')


def moved(pe, base):
    """The image as Windows' loader lays it at another address"""
    image, by = bytearray(pe.get_memory_mapped_image()), base - pe.OPTIONAL_HEADER.ImageBase
    pe.parse_data_directories([pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_BASERELOC']])
    for block in pe.DIRECTORY_ENTRY_BASERELOC:
        for e in block.entries:
            if e.type == 3:
                struct.pack_into('<I', image, e.rva, struct.unpack_from('<I', image, e.rva)[0] + by & MASK)
            elif e.type == 7:                                       # movw and movt
                h = struct.unpack_from('<4H', image, e.rva)
                part = [(a & 15) << 12 | (a >> 10 & 1) << 11 | (b >> 12 & 7) << 8 | b & 255 for a, b in (h[:2], h[2:])]
                v = (part[1] << 16 | part[0]) + by & MASK
                out = []
                for (a, b), x in zip((h[:2], h[2:]), (v & 0xffff, v >> 16)):
                    out += [a & ~0x40f | x >> 12 | (x >> 11 & 1) << 10, b & ~0x70ff | (x >> 8 & 7) << 12 | x & 255]
                struct.pack_into('<4H', image, e.rva, *out)
            elif e.type:
                raise Fault(f'a relocation of kind {e.type}')
    return bytes(image)


class Real(check.World):
    def __init__(self, layout, windows, *args, **more):
        super().__init__(layout, *args, **more)
        self.real = windows
        self.log = []
        self.stub_modules = {n: 0x7e100000 + 0x10000 * i for i, n in enumerate(SYSTEM)}
        peb = TEB + 0x2000
        self.put32(TEB + 0x18, TEB)
        self.put32(TEB + 0x20, 4711, 1234)
        self.put32(TEB + 0x30, peb)
        self.put32(peb + 0xa0, peb + 0x800, 10, 0, 15035)

    # ---------------------------------------------------------------- the loader
    def load(self, path):
        name = path.name.lower()
        if name not in PLACES or name.endswith('.exe'):
            return super().load(path)
        pe = pefile.PE(str(path))
        base, size = PLACES[name], (pe.OPTIONAL_HEADER.SizeOfImage + 0xfff) & ~0xfff
        self.uc.mem_map(base, size)
        self.write(base, moved(pe, base)[:size])
        exports = {}
        for e in pe.DIRECTORY_ENTRY_EXPORT.symbols:
            for key in (e.name and e.name.decode(), e.ordinal):
                if key is not None:
                    exports[key] = base + e.address
        self.images[name] = (base, size, pe, exports)
        for entry in getattr(pe, 'DIRECTORY_ENTRY_IMPORT', []):
            for i in entry.imports:
                self.put32(i.address - pe.OPTIONAL_HEADER.ImageBase + base, self.outside(entry.dll.decode().lower(), i.name.decode() if i.name else i.ordinal))
        self._tls(base, pe)
        config = pe.OPTIONAL_HEADER.DATA_DIRECTORY[10].VirtualAddress
        self.put32(self.u32(base + config + 60), 0x5c0a11e5)        # the loader puts a chance number there
        return base + pe.OPTIONAL_HEADER.AddressOfEntryPoint, exports

    def outside(self, dll, name):
        if dll in PLACES:
            self.library(dll)
            return self.images[dll][3][name]
        if isinstance(name, int):
            name = f'{dll.rsplit(".", 1)[0].replace("-", "_")}_{name}'
        return self.trap(name, getattr(self, 'w_' + name, None))

    def library(self, name):
        name = name.lower().rsplit('\\', 1)[-1]
        name += '' if name.endswith(('.dll', '.exe')) else '.dll'
        if name in self.images:
            return self.images[name][0]
        path = self.real / name if name in PLACES else self.paths.get(name)
        if path:
            entry, _ = self.load(path)
            if not self.call(entry, self.images[name][0], 1, 0):
                raise Fault(f'{name} does not start')
            return self.images[name][0]
        if name in SYSTEM or name.startswith('api-ms-') or 'resourcepolicy' in name:
            return self.stub_modules.setdefault(name, 0x7e100000 + 0x10000 * len(self.stub_modules))
        self.log.append(f'no library {name}')
        self.last_error = 126
        return 0

    def w_LoadLibraryW(self): return self.library(self.wide(self.arg(0)))
    def w_LoadLibraryA(self): return self.library(self.text(self.arg(0)))
    w_LoadLibraryExW, w_LoadLibraryExA = w_LoadLibraryW, w_LoadLibraryA

    def handle_of(self, name):
        name = name.lower().rsplit('\\', 1)[-1]
        name += '' if '.' in name else '.dll'
        return self.images[name][0] if name in self.images else self.stub_modules.get(name, 0)

    def w_GetModuleHandleW(self): return self.handle_of(self.wide(self.arg(0))) if self.arg(0) else PLACES['mochad3d.exe']
    def w_GetModuleHandleA(self): return self.handle_of(self.text(self.arg(0))) if self.arg(0) else PLACES['mochad3d.exe']

    def module_of(self, flags, name, wide):
        if flags & 4:
            return next((b for b, n, _, _ in self.images.values() if b <= name < b + n), 0)
        return self.handle_of(self.wide(name) if wide else self.text(name)) if name else PLACES['mochad3d.exe']

    def w_GetModuleHandleExW(self):
        h = self.module_of(self.arg(0), self.arg(1), True)
        self.put32(self.arg(2), h)
        return h != 0

    def w_GetModuleHandleExA(self):
        h = self.module_of(self.arg(0), self.arg(1), False)
        self.put32(self.arg(2), h)
        return h != 0

    def w_GetProcAddress(self):
        module, name = self.args(2)
        name = self.text(name) if name >> 16 else name
        for base, _, _, exports in self.images.values():
            if base == module:
                return exports.get(name, 0)
        for dll, base in self.stub_modules.items():
            if base == module:
                if isinstance(name, str) and (hasattr(self, 'w_' + name) or name.startswith('D3DKMT')):
                    return self.outside(dll, name)
                self.log.append(f'no function {name} in {dll}')
                self.last_error = 127
                return 0
        if not module and name == 'D3D11CreateDeviceExternalImplementation':       # of d3d10level9.dll: levels 9.x go by way of a driver for Direct3D 9
            self.log.append(f'{name}: there is no Direct3D 9')
            return 0
        raise Fault(f'GetProcAddress of {module:#x}, {name}')

    def w_FreeLibrary(self): return 1
    def w_DisableThreadLibraryCalls(self): return 1

    def module_name(self):
        for n, (b, _, _, _) in self.images.items():
            if b == self.arg(0) and n != 'mochad3d.exe':
                return f'{self.windows}\\System32\\{n}'
        return self.program

    def w_GetModuleFileNameW(self):
        s = self.module_name()[:self.arg(2) - 1]
        self.write(self.arg(1), (s + '\0').encode('utf-16le'))
        return len(s)

    def w_GetModuleFileNameA(self):
        s = self.module_name()[:self.arg(2) - 1]
        self.write(self.arg(1), s.encode() + b'\0')
        return len(s)

    def w_GetSystemDirectoryW(self):
        s = self.windows + '\\System32'
        if self.arg(1) > len(s):
            self.write(self.arg(0), (s + '\0').encode('utf-16le'))
            return len(s)
        return len(s) + 1

    # ---------------------------------------------------------------- the C library of these two
    def w__onexit(self): return self.arg(0)
    def w___dllonexit(self): return self.arg(0)
    def w__lock(self): return 0
    def w__unlock(self): return 0
    def w__initterm(self):
        a, b = self.args(2)
        while a < b:
            if f := self.u32(a):
                self.call(f)
            a += 4

    def w__amsg_exit(self): raise Fault('_amsg_exit')
    def w__XcptFilter(self): raise Fault('_XcptFilter')
    def w_memmove(self): return self.w_memcpy()

    def w__CxxThrowException(self):
        thing, info = self.args(2)
        words = [f'{self.u32(thing + 4 * i):08x}' for i in range(2)] if thing else []
        raise Fault(f'thrown: {" ".join(words)}')

    def w_pow(self): raise Fault('pow')
    def w__finite(self): raise Fault('_finite')

    # ---------------------------------------------------------------- everything that watches: nobody does
    def w_EtwEventRegister(self):
        self.write(self.arg(3), bytes(8))
        return 0
    def zero(self): return 0
    def one(self): return 1
    w_EtwEventSetInformation = w_EtwEventUnregister = w_EtwEventWrite = w_EtwEventWriteTransfer = w_EtwEventWriteNoRegistration = w_EventWrite = zero
    w_RtlCaptureStackBackTrace = zero
    w_RtlSubscribeWnfStateChangeNotification = w_RtlUnsubscribeWnfStateChangeNotification = zero
    def w_RtlQueryWnfStateData(self): return 0xc0000034

    def w_OutputDebugStringW(self): self.output.append(self.wide(self.arg(0)))

    # ---------------------------------------------------------------- the registry: nothing of what they ask for is there
    def key(self, name):
        self.log.append(f'registry: {name}')
        return 2
    def w_RegOpenKeyExW(self): return self.key(self.wide(self.arg(1)) if self.arg(1) else '-')
    def w_RegOpenKeyExA(self): return self.key(self.text(self.arg(1)) if self.arg(1) else '-')
    def w_RegGetValueW(self): return self.key((self.wide(self.arg(1)) if self.arg(1) else '') + ' : ' + (self.wide(self.arg(2)) if self.arg(2) else ''))
    def w_RegGetValueA(self): return self.key((self.text(self.arg(1)) if self.arg(1) else '') + ' : ' + (self.text(self.arg(2)) if self.arg(2) else ''))
    def w_RegCloseKey(self): return 0
    def w_QuirkIsEnabled(self): return 0
    def w_ApiSetQueryApiSetPresence(self):
        self.write(self.arg(1), b'\0')
        return 0

    # ---------------------------------------------------------------- locks and events
    def w_InitializeCriticalSectionAndSpinCount(self):
        self.w_InitializeCriticalSection()
        return 1
    w_InitializeCriticalSectionEx = w_InitializeCriticalSectionAndSpinCount
    def event(self): return self.new('event')
    w_CreateEventW = w_CreateEventA = w_CreateEventExW = w_CreateMutexW = w_CreateMutexExW = w_CreateSemaphoreExW = event
    w_SetEvent = w_ResetEvent = w_ReleaseMutex = w_ReleaseSemaphore = one
    w_WaitForSingleObject = w_WaitForSingleObjectEx = zero
    def w_EncodePointer(self): return self.arg(0)
    def w_DecodePointer(self): return self.arg(0)
    def w_InitializeSListHead(self): self.write(self.arg(0), bytes(8))
    def w_SetUnhandledExceptionFilter(self): return 0


    def w_time(self):
        t = 1800000000
        if self.arg(0):
            self.write(self.arg(0), struct.pack('<I', t))
        return t

    def w_srand(self): return 0
    def w_rand(self): return 4
    def w_wcscmp(self):
        a, b = self.wide(self.arg(0)), self.wide(self.arg(1))
        return (a > b) - (a < b)
    w_lstrcmpW = w_wcscmp

    def w_lstrcmpiW(self):
        a, b = self.wide(self.arg(0)).lower(), self.wide(self.arg(1)).lower()
        return (a > b) - (a < b)

    def w_isspace(self): return self.arg(0) in (9, 10, 11, 12, 13, 32)
    def w_isdigit(self): return 48 <= self.arg(0) <= 57
    def w__errno(self): return self.slots.setdefault('errno', self.malloc(16))

    def w_InitOnceBeginInitialize(self):
        once, _, pending, context = self.args(4)
        done = self.u32(once) & 3 == 2
        self.put32(pending, 0 if done else 1)
        if done and context:
            self.put32(context, self.u32(once) & ~3)
        return 1

    def w_InitOnceComplete(self):
        self.put32(self.arg(0), self.arg(2) & ~3 | 2)
        return 1

    def w_AllocateLocallyUniqueId(self):
        self.luid = getattr(self, 'luid', 0x1000) + 1
        self.put32(self.arg(0), self.luid, 0)
        return 1

    def w_LocalFree(self): return 0
    def w_VirtualAlloc(self):
        at = self.malloc(self.arg(1) + 0xfff & ~0xfff, 0x1000)
        self.write(at, bytes(self.arg(1)))
        return at
    def w_VirtualFree(self): return 1
    def w_HeapReAlloc(self):
        old, n = self.arg(2), self.arg(3)
        a = self.malloc(n)
        k = min(self.sizes[old], n)
        self.write(a, self.read(old, k) + bytes(n - k if self.arg(1) & 8 else 0))
        self.free(old)
        return a

    def w_InterlockedFlushSList(self): return 0
    def w_GetTickCount(self): return int(self.now() * 1000) + 100000
    def w_CreateThreadpoolTimer(self): return self.new('timer')
    def w_CreateThreadpoolWait(self): return self.new('wait')
    w_SetThreadpoolTimer = w_CloseThreadpoolTimer = w_WaitForThreadpoolTimerCallbacks = w_SetThreadpoolWait = w_CloseThreadpoolWait = zero

    def w_CreateThread(self):
        self.log.append(f'a thread that does not run here: {self.where(self.arg(2))}')
        return self.new('thread')

    def w_GetProcessMitigationPolicy(self):
        self.write(self.arg(2), bytes(self.arg(3)))
        return 1

    def w_K32GetModuleInformation(self):
        for b, n, pe, _ in self.images.values():
            if b == self.arg(1):
                self.put32(self.arg(2), b, n, b + pe.OPTIONAL_HEADER.AddressOfEntryPoint)
                return 1
        return 0

    def w_GlobalAddAtomA(self): return 0xc001
    def w_GetSidLengthRequired(self): return 8 + 4 * self.arg(0)
    w_InitializeSid = w_InitializeSecurityDescriptor = w_AddMandatoryAce = w_SetSecurityDescriptorDacl = w_InitializeAcl = one
    w_SetSecurityDescriptorSacl = w_IsValidSid = w_SetKernelObjectSecurity = w_AddAccessAllowedAce = one
    def w_GetLengthSid(self): return 12
    def w_GetSidSubAuthority(self): return self.arg(0) + 8 + 4 * self.arg(1)
    def w_AllocateAndInitializeSid(self):
        self.put32(self.arg(10), self.malloc(64))
        return 1
    def w_FreeSid(self): return 0
    def w_CheckTokenMembership(self):
        self.put32(self.arg(2), 0)
        return 1
    def w_RtlIsMultiSessionSku(self): return 0

    # ---------------------------------------------------------------- one screen of 1536x2048
    def w_GetDesktopWindow(self): return 0x10010
    def w_GetWindowThreadProcessId(self):
        if self.arg(1):
            self.put32(self.arg(1), 4711)
        return 1234

    w_OpenSemaphoreW = w_OpenMutexW = zero
    def w_IsBadReadPtr(self): return 0
    def w_SetLastError(self): self.last_error = self.arg(0)
    w_RtlSetLastWin32Error = w_SetLastError
    def w_RaiseException(self): raise Fault(f'RaiseException {self.arg(0):#x}')
    def w_TerminateProcess(self): raise Fault('TerminateProcess')
    def w_RaiseFailFastException(self): raise Fault('RaiseFailFastException')
    def w_DebugBreak(self): raise Fault('DebugBreak')

    def w_RtlIsCriticalSectionLockedByThread(self): return 0

    def w_CreateFileA(self):
        self.log.append(f'file: {self.text(self.arg(0))}')
        self.last_error = 2
        return MASK

    def w_ResolveDelayLoadedAPI(self):
        """The address is looked up when the function is called for the first time"""
        base, d, _, _, thunk = self.args(5)
        dll = self.text(base + self.u32(d + 4)).lower()
        n = (thunk - base - self.u32(d + 12)) // 4
        name = self.u32(base + self.u32(d + 16) + 4 * n)
        name = name & 0xffff if name >> 31 else self.text(base + name + 2)
        to = self.outside(dll, name)
        self.put32(thunk, to)
        return to

    def thing(self, methods, **known):
        """An object whose methods all say no, but for the ones that are given"""
        table, at = self.malloc(4 * methods), self.malloc(16)
        self.put32(table, *(self.trap(known.get(f'm{i}', 'refuse'), getattr(self, 'w_' + known.get(f'm{i}', 'refuse'))) for i in range(methods)))
        self.put32(at, table)
        return at

    def w_refuse(self): return 0x80004005

    def w_CreateGameConfigStoreClient(self):
        self.put32(self.arg(0), self.thing(40))
        return 0

    w_FreeGameConfigStoreClient = zero

    def w_GdiEntry13(self): return 5

    def w_api_ms_win_dx_d3dkmt_l1_1_0_1004(self): return 7      # how often the list of adapters has changed

    def w_D3DKMTEnumAdapters2(self):
        p = self.arg(0)
        a = self.field('D3DKMT_ENUMADAPTERS2', p, 'pAdapters')
        if a:
            self.adapter = self.new('adapter')
            self.put32(a, self.adapter, 0x9876, 0, 0, 0)          # no screen: the window is not tried here
        self.put('D3DKMT_ENUMADAPTERS2', p, 'NumAdapters', 1)

    def w_D3DKMTCloseAdapter(self):
        self.objects.pop(self.u32(self.arg(0)))

    def w_D3DKMTQueryAdapterInfo(self):
        p = self.arg(0)
        adapter, kind, data, size = (self.u32(p + 4 * i) for i in range(4))
        self.object(adapter, 'adapter')
        if kind == 0:
            return super().w_D3DKMTQueryAdapterInfo()
        wide = lambda t, n: (t + '\0').encode('utf-16le').ljust(2 * n, b'\0')
        answers = {
            1: lambda: self.read(data, 4) + wide(self.windows + '\\System32\\mochaum.dll', 260),
            3: lambda: struct.pack('<3Q', 0, 0, 1 << 30),
            6: lambda: bytes(12),
            8: lambda: wide('Mocha Tegra K1 graphics (GK20A)', 260) + wide('', 260) + wide('', 260) + wide('GK20A', 260),
            13: lambda: struct.pack('<I', 2200),
            15: lambda: struct.pack('<I', 3),
            17: lambda: bytes(12),                                  # when it can be interrupted: between buffers
            18: lambda: struct.pack('<Q', 10 << 48 | 1),
            22: lambda: bytes(4),
            30: lambda: struct.pack('<I', 1),
            31: lambda: self.read(data, 4) + struct.pack('<6I', 0x48434f4d, 0x36313030, 0, 0, 0, 0),
        }
        if kind not in answers:
            self.log.append(f'QueryAdapterInfo {kind}, {size} bytes: no answer')
            return BAD
        self.write(data, answers[kind]()[:size])

    def w_DisplayConfigGetDeviceInfo(self):
        p = self.arg(0)
        kind, size = self.u32(p), self.u32(p + 4)
        self.log.append(f'DisplayConfigGetDeviceInfo {kind:#x}, {size} bytes')
        if kind == 4:
            self.write(p + 20, '\\\\?\\ACPI#MOCHAGPU#0#{5b45201d-f2f2-4f3b-85bb-30ff1f953599}\0'.encode('utf-16le'))
            return 0
        if kind == 0xfffffffe:                                      # all about an adapter at once; not in any header
            self.write(p + 20, bytes(size - 20))
            self.put32(p + 0x340, 2, 0x48434f4d, 0x36313030)
            self.write(p + 0x35c, 'Mocha Tegra K1 graphics (GK20A)\0'.encode('utf-16le'))
            return 0
        return 87

    def w_D3DKMTEscape(self):
        if self.u32(self.arg(0) + 8):                                # not for the driver
            return BAD
        return super().w_D3DKMTEscape()

    w_SetCriticalSectionSpinCount = zero

    def w_D3DKMTCreateAllocation(self):
        """The older form, whose description of an allocation is the first 24 bytes of the newer one"""
        p = self.arg(0)
        at = p + next(v for k, v in self.layout['D3DKMT_CREATEALLOCATION'][0].items() if k.endswith('pAllocationInfo2'))
        old, new = self.u32(at), self.malloc(256)
        self.write(new, self.read(old, 24) + bytes(232))
        self.put32(at, new)
        r = self.w_D3DKMTCreateAllocation2()
        self.put32(at, old)
        self.write(old, self.read(new, 4))
        self.free(new)
        return r

    def w_GetFileTime(self):
        for i in range(1, 4):
            if self.arg(i):
                self.write(self.arg(i), struct.pack('<Q', 132539328000000000))
        return 1
    def w_GetFileVersionInfoSizeExW(self): return 0
    def w_GetFileVersionInfoExW(self): return 0


def start(windows, folder, layout, arguments='runtime', kind=Real, **more):
    w = kind(layout, windows, arguments, **more)
    w.paths = {'mochaum.dll': folder / 'mochaum.dll'}
    w.read_map('mochaum.dll', folder / 'mochaum.map')
    w.entry, _ = w.load(folder / 'mochad3d.exe')
    return w


# ---------------------------------------------------------------- the formats
# In d3d11.dll (FILES): 32 bytes about each format, among them the list of its family; and three tables, for one version of the driver's
# interface each, of what a driver has to or may not say about each format, 12 bytes each.
ABOUT, TABLES = 0x4180, {'10.0': (0x1ebb8, 0x59), '10.1': (0x1efe8, 0x5e), 'later': (0x1e198, 0x74)}
SEVERAL, NEVER = 8, 0x3000                                          # the bit for pictures with several samples; who may not have it


def answers(folder, layout):
    """What the driver says about each format: the bits, and for each number of samples how many kinds of it there are"""
    w, got = check.start(folder, layout, 'newer'), {}
    at = lambda name: next(a for a, n in w.symbols['mochaum.dll'] if name in n)
    loaded = w.w_LoadLibraryW

    class Enough(Exception):
        pass

    def ask(*_):
        if got:
            return
        base, device, out = w.images['mochaum.dll'][0], w.arg(0), w.malloc(16)
        try:
            for f in range(120):
                w.put32(out, 0)
                w.call(base + at('?CheckFormatSupport'), device, f, out)
                bits, kinds = w.u32(out), {}
                for n in range(2, 32):
                    w.put32(out, 0)
                    w.call(base + at('?CheckMultisampleQualityLevels'), device, f, n, out)
                    kinds[n] = w.u32(out)
                got[f] = bits, kinds
            w.error = Enough()
        except Fault as e:
            w.error = e
        w.uc.emu_stop()

    def load():
        r = loaded()
        if 'mochaum.dll' in w.images:                               # the first call with a device that is ready
            begin = w.images['mochaum.dll'][0] + at('?SetBlendState')
            w.uc.hook_add(UC_HOOK_CODE, ask, begin=begin, end=begin + 1)
        return r

    for trap, name in w.names.items():
        if name == 'LoadLibraryW':
            w.traps[trap] = load
    try:
        w.call(w.entry)
    except Enough:
        pass
    return got


def families(job):
    windows, folder, layout = job
    got, bad = answers(folder, layout), []
    if len(got) != 120:
        return ['the driver was not asked']
    pe = pefile.PE(str(windows / 'd3d11.dll'))
    image, base = pe.get_memory_mapped_image(), pe.OPTIONAL_HEADER.ImageBase
    word = lambda at: struct.unpack_from('<I', image, at)[0]
    about = lambda f, i: word(ABOUT + 32 * f + 4 * i)
    checked = 0
    for version, (table, count) in TABLES.items():
        rule = lambda f: (word(table + 12 * f), word(table + 12 * f + 4)) if f < count else (0, NEVER)
        for head in range(count):
            if not rule(head)[0] & 1 or about(head, 5) & 0x1800 != 0x1000:
                continue
            bits, kinds = got[head]
            if bits & SEVERAL and rule(head)[1] & NEVER == NEVER and about(head, 5) & 0x400:
                bad.append(f'{version}: {head} says that it can have several samples, and may not')
            at, first = about(head, 2) - base, None
            while at > 0 and word(at):
                f, at = word(at), at + 4
                if f == head:
                    continue
                says, may = got[f][0] >> 3 & 1, rule(f)[1] & NEVER != NEVER
                checked += 1
                if says and not may:
                    bad.append(f'{version}: {f} of the family {head} says that it can have several samples, and may not')
                if may and first is None:
                    first = says
                if may and says != first:
                    bad.append(f'{version}: {f} of the family {head} says {says} and those before it {first}')
                if any(k != (kinds[n] if says else 0) for n, k in got[f][1].items()):
                    bad.append(f'{version}: {f} has other kinds of several samples than {head}, the head of its family')
    return bad if checked > 100 else bad + [f'only {checked} formats compared']


# ---------------------------------------------------------------- the test program
ALONE, NEW = {'a picture for a window', 'pictures for a turned screen'}, 'this is Direct3D 10.1'     # ALONE: these go to the driver alone
WAYS, ASKED = 'whichever way a program asks for a device', 'this is Direct3D 10.0, as asked for'
LEVELS = {'10.1': ({'program': check.OTHER, 'features': 3}, (check.NEWER | check.ALL | {WAYS}) - ALONE, set()),        # what is started, its tests, which of them say no
          '10.0': ({'program': check.OTHER, 'ini': b'other.exe\r\n=other.exe\r\n'}, check.ALL - ALONE | {NEW, WAYS}, {NEW}),
          '10.0 for a program that may have 10.1 and does not ask for it': ({'program': check.OTHER, 'features': 3, 'arguments': 'runtime old'}, check.ALL - ALONE | {ASKED}, set())}


def scenes(job):
    windows, folder, layout, level = job
    more, names, no = LEVELS[level]
    w, bad = start(windows, folder, layout, **more), []
    try:
        w.call(w.entry)
    except (Fault, Wrong) as e:
        return [f'it stops: {e}'], w
    tests = {l[4:].split(': ', 1)[1]: l[:3] for l in w.text_out.splitlines() if l[:4] in ('OK  ', 'NOT ') and ': ' in l}
    wrong = {n for n, r in tests.items() if r == 'NOT'}
    if set(tests) != names:
        bad.append(f'tests missing or new: {sorted(set(tests) ^ names)}')
    if wrong - check.NEEDS_GPU - check.NEWER_GPU != no:
        bad.append(f'wrong: {sorted(wrong - check.NEEDS_GPU - check.NEWER_GPU)}')
    if w.gpu.unknown:
        bad.append(f'words that the chip does not know: {w.gpu.unknown}')
    if not w.gpu.draws:
        bad.append('nothing was drawn')
    return bad, w


def look(a, layout):
    w = start(a.windows, a.folder, layout, ini=b'log\r\n' if a.log else None)
    try:
        w.call(w.entry)
    except (Fault, Wrong) as e:
        print('END:', e, '\nway:', w.way(24))
    print(w.text_out + ''.join(w.output)[-3000:], *w.log[-60:], sep='\n')
    for n, d, _ in w.files.values() if a.log else ():
        if n.endswith('.log'):
            print(d.decode('latin-1')[-5000:])


def play(job):
    kind, *rest = job
    return families(rest) if kind == 'families' else scenes(rest)[0]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('windows', type=Path)
    p.add_argument('folder', type=Path)
    p.add_argument('--before', type=Path)
    p.add_argument('--look', action='store_true')
    p.add_argument('--log', action='store_true')
    p.add_argument('--write', action='store_true', help='if everything is as it must be: ../checks-windows.json')
    a = p.parse_args()
    begin, sha = time.time(), lambda f: hashlib.sha256(f.read_bytes()).hexdigest()
    if any(sha(a.windows / n) != h for n, h in FILES.items()):
        p.error('these are not the d3d11.dll and dxgi.dll of the tablet')
    with tempfile.TemporaryDirectory(dir='/var/tmp') as t:
        layout = layouts.read(Path(t))
    if a.look:
        return look(a, layout)
    parts = {'the families of the formats': ('families', a.windows, a.folder, layout), **{f'Direct3D {v}, the whole test program': ('scenes', a.windows, a.folder, layout, v) for v in LEVELS}}
    if a.before:
        parts |= {'the version before: families': ('families', a.windows, a.before, layout), 'the version before: Direct3D 10.1': ('scenes', a.windows, a.before, layout, '10.1')}
    wrong = 0
    with ProcessPoolExecutor(5) as pool:
        for (name, _), bad in zip(parts.items(), pool.map(play, parts.values())):
            refused = name.startswith('the version before')
            good = bool(bad) if refused else not bad
            wrong += not good
            print('OK ' if good else 'NOT', name, *(f'\n      {x}' for x in bad[:12]), '\n      (this one has to be refused)' if refused else '')
    print(f'{len(parts)} parts, {wrong} wrong, {time.time() - begin:.0f} s')
    if a.write and not wrong and a.before:
        built, files = json.loads((HERE.parent / 'receipt.json').read_text()), {n: sha(a.folder / n) for n in ('mochaum.dll', 'mochad3d.exe')}
        if any(built['files'][n]['sha256'] != h for n, h in files.items()):
            print('the receipt is about other files; nothing is written')
            return 1
        (HERE.parent / 'checks-windows.json').write_text(json.dumps(dict(
            label='离线', files=files, files_of_windows=FILES, parts=list(parts), wrong=0, refused_as_on_the_tablet=sha(a.before / 'mochaum.dll'),
            not_shown='no picture is drawn, and the window is not tried: there is no screen here',
            scripts_sha256={f.name: sha(f) for f in sorted(HERE.glob('*.py'))}), indent=1, ensure_ascii=False) + '\n')
        print('checks-windows.json written')
    return bool(wrong)


if __name__ == '__main__':
    raise SystemExit(main())
