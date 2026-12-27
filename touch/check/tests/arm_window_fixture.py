"""Controlled Win32 boundary for executing the linked 15035 ARMNT GUI under Unicorn."""
import re
import struct

import pefile
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_C1_C0_2, UC_ARM_REG_FPEXC, UC_ARM_REG_LR, UC_ARM_REG_PC,
                               UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP)

REGS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
SOURCE = r'ACPI\MCHA0001\0'
HID = r'HID\MOCHA\0'
PATH = r'\\?\HID#MOCHA#0#{4d1e55b2-f16f-11cf-88cb-001111000030}'
OTHER = r'\\?\HID#OTHER#0#{4d1e55b2-f16f-11cf-88cb-001111000030}'
WINDOW, SCREEN, BUFFER = 101, 201, 202


def signed(value):
    return value if value < 0x80000000 else value - 0x100000000


class Window:
    def __init__(self, image, width, height):
        pe = pefile.PE(str(image))
        assert pe.FILE_HEADER.Machine == 0x1c4 and pe.OPTIONAL_HEADER.Subsystem == 2
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        self.cpu.reg_write(UC_ARM_REG_C1_C0_2, 0xf << 20)
        self.cpu.reg_write(UC_ARM_REG_FPEXC, 1 << 30)
        base = pe.OPTIONAL_HEADER.ImageBase
        self.cpu.mem_map(base, pe.OPTIONAL_HEADER.SizeOfImage)
        self.cpu.mem_write(base, pe.get_memory_mapped_image())
        self.entry = base + pe.OPTIONAL_HEADER.AddressOfEntryPoint
        self.stack, self.stop, trap = 0x301f000, 0x3000000, 0x3000010
        self.cpu.mem_map(self.stop, 0x20000)
        for entry in pe.DIRECTORY_ENTRY_IMPORT:
            for symbol in entry.imports:
                self.put(symbol.address, trap | 1)
                self.cpu.mem_write(trap, bytes.fromhex('7047'))  # bx lr
                self.cpu.hook_add(UC_HOOK_CODE, self.api, symbol.name.decode(), begin=trap, end=trap)
                trap += 4
        self.size = (width, height)
        self.client = (0, 0, width, height-24)
        self.dirty = self.client
        self.workers, self.posted, self.actions = [], [], []
        self.fonts, self.selected = {}, {}
        self.pointer = (True, 2, 4, 1, True, PATH, (0, 0), 4)
        self.last_error = 0
        self.bus_case = 'ready'
        self.bus_reads = 0
        self.bitmap_ok = True
        self.bitmaps = self.timer = self.raw_registration = self.firmware_reads = 0
        self.maximized = self.dpi_aware = False

    def put(self, address, *values):
        self.cpu.mem_write(address, struct.pack('<'+'I'*len(values), *values))

    def get(self, address, fmt='I'):
        return struct.unpack('<'+fmt, self.cpu.mem_read(address, struct.calcsize('<'+fmt)))

    def string(self, address):
        data = bytes(self.cpu.mem_read(address, 512))
        end = next(i for i in range(0,len(data)-1,2) if data[i:i+2] == b'\x00\x00')
        return data[:end].decode('utf-16le')

    def text(self, address, text):
        self.cpu.mem_write(address, (text+'\0').encode('utf-16le'))

    def call(self, address, *args):
        for reg, value in zip(REGS, args):
            self.cpu.reg_write(reg, value)
        self.cpu.reg_write(UC_ARM_REG_SP, self.stack)
        self.cpu.reg_write(UC_ARM_REG_LR, self.stop | 1)
        self.cpu.emu_start(address | 1, self.stop, count=500000)
        assert self.cpu.reg_read(UC_ARM_REG_PC) == self.stop, 'function failed to return'

    def message(self, message, w=0, l=0):
        self.call(self.wndproc, WINDOW, message, w, l)

    def workers_done(self):
        while self.workers:
            address, argument = self.workers.pop(0)
            self.call(address, argument)
        while self.posted:
            self.message(*self.posted.pop(0))

    def api(self, cpu, address, size, name):
        args = [cpu.reg_read(reg) for reg in REGS] + list(self.get(cpu.reg_read(UC_ARM_REG_SP),'12I'))
        a,b,c,d = args[:4]
        rc = 1
        if name == 'GetTempPathW': rc = 0  # no log file; assertions use the published UI
        elif name == 'GetSystemMetrics': rc = {0:self.size[0], 1:self.size[1], 94:129, 95:1}[a]
        elif name == 'SetProcessDPIAware': self.dpi_aware = True
        elif name == 'RegisterClassW': self.wndproc, = self.get(a+4)
        elif name == 'CreateWindowExW':
            assert self.dpi_aware and tuple(args[4:8]) == (0,0,*self.size)
            rc = WINDOW
        elif name == 'ShowWindow': self.maximized = (a,b) == (WINDOW,3)
        elif name == 'GetMessageW': rc = 0
        elif name == 'ExitProcess':
            assert a == 0
            cpu.reg_write(UC_ARM_REG_PC, self.stop | 1)
            cpu.emu_stop()
            return
        elif name == 'SetTimer': self.timer = c
        elif name == 'RegisterRawInputDevices':
            assert self.get(a,'HHII') == (13,4,0x100,WINDOW) and (b,c) == (1,12)
            self.raw_registration += 1
        elif name == 'CreateThread': self.workers.append((c,d))
        elif name == 'PostMessageW':
            assert a == WINDOW
            self.posted.append((b,c,d))
        elif name == 'OpenProcessToken': self.put(c,6)
        elif name == 'SetLastError': self.last_error = a
        elif name == 'GetLastError': rc = self.last_error
        elif name == 'GetFirmwareEnvironmentVariableW':
            var = self.string(a)
            failed = self.bus_case in ('preflight', 'transfer-error', 'missing')
            if var == 'MochaTouchSnapshot':
                assert d == 64
                self.firmware_reads += 1
                record = bytearray(64)
                record[:6] = b'MTSN\x01\x40'
                record[6:8] = bytes({'preflight': (1, 21), 'transfer-error': (2, 15),
                                     'missing': (1, 20)}.get(self.bus_case, (3, 17)))
                if failed:
                    struct.pack_into('<i', record, 8, -110 if self.bus_case == 'transfer-error' else -16)
                    record[12] = 3
                else:
                    record[12:19] = bytes((3,15,15,1,32,1,2))
                    struct.pack_into('<III', record,20,1097,0,0)
                self.cpu.mem_write(c,bytes(record))
                rc = 64
            else:
                assert var == 'MochaTouchI2cBoot' and d == 56
                self.bus_reads += 1
                if self.bus_case == 'missing':
                    self.last_error, rc = 203, 0
                else:
                    if self.bus_case == 'preflight':
                        header = (1, 21, -16, 9, 0, -16)
                    elif self.bus_case == 'transfer-error':
                        header = (2, 15, -110, 0x1f, 0x20, -110)
                    else:
                        header = (3, 17, 0, 0x37, 0x4a, 0)
                    fifo = 0x98760070 if self.bus_case == 'preflight' else 0x98760080
                    before = (0x81808101, fifo, 0xfedc0030, 0x12345600)
                    after = (0xfedcaffe, 0x87650080, 0xdead0020, 0x87650080)
                    self.cpu.mem_write(c,struct.pack('<4sBBBBiIIi8I',b'MTIB',1,56,*header,*before,*after))
                    rc = 56
        elif name == 'CM_Get_Device_ID_List_SizeW': self.put(a,64); rc = 0
        elif name == 'CM_Get_Device_ID_ListW': self.text(b,SOURCE+'\0'+HID+'\0'); rc = 0
        elif name == 'CM_Locate_DevNodeW': self.put(a,{SOURCE:10,HID:12}[self.string(b)]); rc = 0
        elif name == 'CM_Get_Parent': self.put(a,{12:11,11:10}[b]); rc = 0
        elif name == 'CM_Get_DevNode_Status': self.put(a,8); self.put(b,0); rc = 0
        elif name == 'CM_Get_Device_Interface_ListW':
            self.text(c, (PATH if self.string(b) == HID else 'diag')+'\0'); rc = 0
        elif name == 'CreateFileW': assert self.string(a) == 'diag' and b == 0x80000000
        elif name == 'DeviceIoControl':
            assert (b,c,d,args[5]) == (0x226040,0,0,128)
            s = [0]*32
            s[:10] = [0x5356484d,1,128,1,0,1097,0xc00000a3,24,0xffffffff,0]
            s[11], s[29:32] = 1097, [20,28,1]
            self.put(args[4],*s); self.put(args[6],128)
        elif name == 'wsprintfW':
            values = iter(args[2:])
            def convert(match):
                val = next(values); kind = match.group(2)
                if kind == 's': return self.string(val)
                return (('%'+match.group(1)+kind) % (signed(val) if kind=='d' else val))
            text = re.sub(r'%([0-9]*)([sudX])',convert,self.string(b))
            self.text(a,text); rc = len(text)
        elif name == 'BeginPaint': self.put(b,SCREEN,0,*self.dirty); rc = SCREEN
        elif name == 'GetClientRect': self.put(b,*self.client)
        elif name == 'CreateCompatibleDC': rc = BUFFER
        elif name == 'CreateCompatibleBitmap':
            assert (a,b,c) == (SCREEN,self.client[2],self.client[3]); self.bitmaps += 1
            rc = 400 if self.bitmap_ok else 0
        elif name == 'CreateFontW':
            rc = 1000+len(self.fonts)
            self.fonts[rc] = (self.string(args[13]), -signed(a), args[4])
        elif name == 'SelectObject':
            rc = self.selected.get(a,1); self.selected[a] = b
        elif name == 'FillRect': self.actions.append(('fill',a,self.get(b,'4i')))
        elif name == 'DrawTextW':
            rect = self.get(d,'4i')
            self.actions.append(('text',a,rect,self.fonts[self.selected[a]],self.string(b)))
        elif name == 'BitBlt':
            self.actions.append(('blit',a,(b,c,d,args[4]),tuple(args[5:9])))
        elif name == 'GetRawInputData':
            assert (a,b,args[4]) == (73,0x10000003,16)
            report = bytes((1,1,0,0,0,0,0,0,0,1)) + bytes((1,0,0,0,0,0,0,0,0,1))
            self.put(c,2,44,92,0,10,2)
            self.cpu.mem_write(c+24,report)
            rc = 44
        elif name == 'DefWindowProcW':
            assert (a,b,d) == (WINDOW,0xff,73)
        elif name == 'GetCurrentInputMessageSource':
            ok,_,dev,origin,*_ = self.pointer
            self.put(a,dev,origin); rc = int(ok)
        elif name == 'GetPointerInfo':
            _,typ,_,_,ok,path,(x,y),flags = self.pointer
            self.put(b,typ,a,1,flags,92,WINDOW,x,y)
            rc = int(ok)
        elif name == 'GetRawInputDeviceInfoW':
            assert a == 92 and b == 0x20000007 and self.get(d) == (384,)
            path = self.pointer[5]; self.text(c,path); rc = len(path)+1
        elif name == 'ScreenToClient':
            x,y = self.get(b,'2I'); self.put(b,x,y-24)
        elif name == 'Polyline': self.actions.append(('line',a,self.get(b,'i'*(2*c))))
        elif name not in {'CloseHandle','GetModuleHandleW','LoadCursorW','UpdateWindow','GetCurrentProcess',
                          'AcquireSRWLockExclusive','ReleaseSRWLockExclusive','LookupPrivilegeValueW',
                          'AdjustTokenPrivileges','CreateSolidBrush','DeleteObject','SetBkMode','SetTextColor',
                          'EndPaint','DeleteDC','InvalidateRect','CreatePen','PostQuitMessage'}:
            raise AssertionError('unexpected Win32 call '+name)
        cpu.reg_write(UC_ARM_REG_R0,rc)
