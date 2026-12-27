"""Runs an ARM DLL of ours on this computer, instruction by instruction, with Windows played by Python. No virtual machine and
no part of Windows: every function that the DLL imports is one of the methods called w_<name> here or in a class on top."""
import bisect
import math
import re
import struct

import pefile
from unicorn import Uc, UcError, UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_INVALID, UC_MODE_THUMB, UC_PROT_ALL, UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE
from unicorn.arm_const import *

STACK, STACK_BYTES = 0x70000000, 0x200000
HEAP, HEAP_BYTES = 0x20000000, 0x10000000
TRAP, TRAP_BYTES = 0x7f000000, 0x10000
TEB = 0x7e000000
MASK = 0xffffffff
CORE = [UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3]


class Fault(Exception):
    pass


def signed(v, bits=32):
    return v - (1 << bits) if v >> (bits - 1) & 1 else v


class Arm:
    def __init__(self):
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        self.images = {}                                            # name: (base, size, pe, exports)
        uc.mem_map(STACK, STACK_BYTES)
        uc.mem_map(HEAP, HEAP_BYTES)
        uc.mem_map(TRAP, TRAP_BYTES)
        uc.mem_map(TEB, 0x4000)
        uc.mem_write(TRAP, b'\x70\x47' * (TRAP_BYTES // 2))        # bx lr
        self.traps, self.names, self.known = {}, {}, {}
        self.top = HEAP + 16
        self.sizes, self.idle = {}, {}
        self.calls = {}
        self.output = []
        self.error = None
        self.symbols = {}
        self.depth = 0
        self.tls, self.tls_slots = TEB + 0x1000, 0
        uc.mem_write(TEB + 0x2c, struct.pack('<I', self.tls))
        uc.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 2, TEB))       # where Windows keeps the thread block
        uc.reg_write(UC_ARM_REG_CP_REG, (15, 0, 0, 1, 0, 0, 2, 0xf << 20))   # floating point on
        uc.reg_write(UC_ARM_REG_FPEXC, 1 << 30)
        uc.hook_add(UC_HOOK_CODE, self._trap, begin=TRAP, end=TRAP + TRAP_BYTES - 1)
        uc.hook_add(UC_HOOK_MEM_INVALID, self._invalid)

    def load(self, path):
        """As the loader of Windows: sections, imports, thread-local data; not the entry."""
        pe = pefile.PE(str(path))
        base, size = pe.OPTIONAL_HEADER.ImageBase, (pe.OPTIONAL_HEADER.SizeOfImage + 0xfff) & ~0xfff
        self.uc.mem_map(base, size, UC_PROT_ALL)
        self.write(base, pe.get_memory_mapped_image()[:size])
        exports = {e.name.decode(): base + e.address for e in getattr(pe, 'DIRECTORY_ENTRY_EXPORT', None).symbols if e.name} \
            if hasattr(pe, 'DIRECTORY_ENTRY_EXPORT') else {}
        self.images[path.name.lower()] = (base, size, pe, exports)
        for entry in getattr(pe, 'DIRECTORY_ENTRY_IMPORT', []):
            for i in entry.imports:
                self.put32(i.address, self.trap(i.name.decode(), getattr(self, 'w_' + i.name.decode(), None)))
        self._tls(base, pe)
        self.protect(base, pe)
        return base + pe.OPTIONAL_HEADER.AddressOfEntryPoint, exports

    def protect(self, base, pe):
        """What Windows maps read-only is read-only here."""
        for s in pe.sections:
            if not s.Characteristics & 0x80000000:
                self.uc.mem_protect(base + s.VirtualAddress, (s.Misc_VirtualSize + 0xfff) & ~0xfff,
                                    UC_PROT_READ | (UC_PROT_EXEC if s.Characteristics & 0x20000000 else 0))

    # ------------------------------------------------------------------ calls
    def trap(self, name, function):
        if name in self.known:
            return self.known[name] | 1
        at = TRAP + 0x100 + 4 * len(self.traps)
        self.traps[at] = function
        self.names[at] = name
        self.known[name] = at
        return at | 1

    def _tls(self, base, pe):
        d = pe.OPTIONAL_HEADER.DATA_DIRECTORY[9]
        if d.VirtualAddress:
            start, end, index, _ = struct.unpack('<4I', self.read(base + d.VirtualAddress, 16))
            block = self.malloc(end - start + 16)
            self.write(block, self.read(start, end - start))
            self.put32(index, self.tls_slots)
            self.put32(self.tls + 4 * self.tls_slots, block)
            self.tls_slots += 1

    def _invalid(self, uc, access, address, size, value, _):
        self.error = f'access {access} to {address:#x}, {size} bytes, at {self.where(uc.reg_read(UC_ARM_REG_PC))}, ' \
                     f'from {self.where(uc.reg_read(UC_ARM_REG_LR))}'
        return False

    def where(self, address):
        for name, (base, size, _, _) in self.images.items():
            if base <= address < base + size:
                at = address - base & ~1
                i = bisect.bisect_right(self.symbols.get(name, []), (at, '\xff')) - 1
                if i >= 0:
                    start, function = self.symbols[name][i]
                    return f'{function}+{at - start:#x}'
                return f'{name}+{at:#x}'
        return self.names.get(address & ~3, f'{address:#x}')

    def read_map(self, name, path):
        """The names of the functions, from the linker's map."""
        rows = re.findall(r'^ 0001:[0-9a-f]{8} +(\S+) +([0-9a-f]{16}) ', path.read_text(errors='replace'), re.M)
        self.symbols[name] = sorted((int(a, 16) - 0x10000000, n) for n, a in rows if not n.startswith('.L'))

    def way(self, most=14):
        """Where the program is: all addresses on the stack that stand behind a call. A few of them may be old."""
        out, sp = [], self.uc.reg_read(UC_ARM_REG_SP)
        for a in range(sp & ~3, min(sp + 0x3000, STACK + STACK_BYTES), 4):
            v = self.u32(a)
            if v & 1 and any(b <= v < b + n for b, n, _, _ in self.images.values()):
                before = self.read(v - 5, 4)
                w = self.where(v)
                if (before[3] & 0xd0 == 0xd0 and before[1] & 0xf8 == 0xf0 or before[3] == 0x47) and '+' in w:
                    out.append(w)
        return ' < '.join(out[:most])

    def _trap(self, uc, address, size, _):
        address &= ~3
        f = self.traps.get(address)
        name = self.names.get(address, '?')
        self.calls[name] = self.calls.get(name, 0) + 1
        if address == TRAP:                                         # the end of call()
            uc.emu_stop()
            return
        try:
            if f is None:
                raise Fault(f'{name} is not played here, called from {self.where(uc.reg_read(UC_ARM_REG_LR))}')
            r = f()
            if isinstance(r, tuple):                                # 64 bits
                uc.reg_write(UC_ARM_REG_R0, r[0] & MASK)
                uc.reg_write(UC_ARM_REG_R1, r[0] >> 32 & MASK)
            elif isinstance(r, float):
                pass
            else:
                uc.reg_write(UC_ARM_REG_R0, (r or 0) & MASK)
        except Exception as e:
            if self.error is None:
                self.error = e
            uc.emu_stop()

    def arg(self, n):
        if n < 4:
            return self.uc.reg_read(CORE[n])
        return self.u32(self.uc.reg_read(UC_ARM_REG_SP) + 4 * (n - 4))

    def args(self, n):
        return [self.arg(i) for i in range(n)]

    def call(self, address, *args):
        """Calls a function of the DLL; ints and pointers only. Returns r0."""
        uc = self.uc
        saved = uc.context_save() if self.depth else None
        sp = (uc.reg_read(UC_ARM_REG_SP) if self.depth else STACK + STACK_BYTES - 0x1000) & ~7
        extra = args[4:]
        sp -= (4 * len(extra) + 7) & ~7
        for i, a in enumerate(args):
            if i < 4:
                uc.reg_write(CORE[i], a & MASK)
            else:
                self.write(sp + 4 * (i - 4), struct.pack('<I', a & MASK))
        uc.reg_write(UC_ARM_REG_SP, sp)
        uc.reg_write(UC_ARM_REG_LR, TRAP | 1)
        self.depth += 1
        try:
            uc.emu_start(address | 1, TRAP)
        except UcError as e:
            raise Fault(self.error or f'{e} at {self.where(uc.reg_read(UC_ARM_REG_PC))}') from None
        finally:
            self.depth -= 1
        if self.error:
            raise self.error if isinstance(self.error, Exception) else Fault(self.error)
        r = uc.reg_read(UC_ARM_REG_R0)
        if saved:
            uc.context_restore(saved)
        return r

    # ------------------------------------------------------------------ memory
    def read(self, a, n):
        return bytes(self.uc.mem_read(a, n)) if n else b''

    def write(self, a, data):
        if data:
            self.uc.mem_write(a, bytes(data))

    def u32(self, a):
        return struct.unpack('<I', self.uc.mem_read(a, 4))[0]

    def put32(self, a, *values):
        self.write(a, struct.pack(f'<{len(values)}I', *(v & MASK for v in values)))

    def text(self, a):
        out = b''
        while True:
            part = self.read(a, 64 - a % 64)
            if b'\0' in part:
                return (out + part[:part.index(b'\0')]).decode('latin-1')
            out += part
            a += len(part)

    def wide(self, a):
        out = []
        while (c := struct.unpack('<H', self.read(a, 2))[0]):
            out.append(c)
            a += 2
        return ''.join(map(chr, out))

    def malloc(self, n, align=16):
        n = max((n + 15) & ~15, 16)
        if align <= 16 and self.idle.get(n):
            a = self.idle[n].pop()
        else:
            a = (self.top + align - 1) & -align
            self.top = a + n
            if self.top > HEAP + HEAP_BYTES:
                raise Fault('the heap is full')
        self.sizes[a] = n
        self.write(a, b'\xcd' * n)
        return a

    def free(self, a):
        if a:
            if a not in self.sizes:
                raise Fault(f'free of {a:#x}, which is not allocated, from {self.where(self.uc.reg_read(UC_ARM_REG_LR))}')
            n = self.sizes.pop(a)
            self.write(a, b'\xdd' * n)
            self.idle.setdefault(n, []).append(a)

    def used(self):
        return sum(self.sizes.values())

    # ------------------------------------------------------------------ the C library
    def w_malloc(self): return self.malloc(self.arg(0))
    def w_free(self): self.free(self.arg(0))

    def w_calloc(self):
        n = self.arg(0) * self.arg(1)
        a = self.malloc(n)
        self.write(a, bytes(n))
        return a

    def w_realloc(self):
        old, n = self.args(2)
        a = self.malloc(n)
        if old:
            self.write(a, self.read(old, min(self.sizes[old], n)))
            self.free(old)
        return a

    def w__aligned_malloc(self): return self.malloc(self.arg(0), max(self.arg(1), 16))
    def w__aligned_free(self): self.free(self.arg(0))

    def w_memcpy(self):
        d, s, n = self.args(3)
        self.write(d, self.read(s, n))
        return d

    w_memmove = w_memcpy

    def w_memset(self):
        d, c, n = self.args(3)
        self.write(d, bytes([c & 255]) * n)
        return d

    def w_memcmp(self):
        a, b, n = self.args(3)
        x, y = self.read(a, n), self.read(b, n)
        return (x > y) - (x < y)

    def w_strlen(self): return len(self.text(self.arg(0)))

    def w_strcmp(self):
        x, y = self.text(self.arg(0)), self.text(self.arg(1))
        return (x > y) - (x < y)

    def w_strncmp(self):
        x, y = (self.text(self.arg(i))[:self.arg(2)] for i in (0, 1))
        return (x > y) - (x < y)

    def w__stricmp(self):
        x, y = self.text(self.arg(0)).lower(), self.text(self.arg(1)).lower()
        return (x > y) - (x < y)

    def w__strnicmp(self):
        x, y = (self.text(self.arg(i))[:self.arg(2)].lower() for i in (0, 1))
        return (x > y) - (x < y)

    def w_strchr(self):
        a, c = self.args(2)
        i = (self.text(a) + '\0').find(chr(c & 255))
        return a + i if i >= 0 else 0

    def w_strrchr(self):
        a, c = self.args(2)
        i = (self.text(a) + '\0').rfind(chr(c & 255))
        return a + i if i >= 0 else 0

    def w_strnlen(self):
        a, n = self.args(2)
        for i in range(n):
            if not self.read(a + i, 1)[0]:
                return i
        return n

    def w_strcspn(self):
        t, stop = self.text(self.arg(0)), self.text(self.arg(1))
        return next((i for i, c in enumerate(t) if c in stop), len(t))

    def w_strpbrk(self):
        a, t = self.arg(0), self.text(self.arg(0))
        i = self.w_strcspn()
        return a + i if i < len(t) else 0

    def w_strncat(self):
        a, b, n = self.args(3)
        self.write(a + len(self.text(a)), self.text(b)[:n].encode('latin-1') + b'\0')
        return a

    def w_memchr(self):
        a, c, n = self.args(3)
        i = self.read(a, n).find(c & 255)
        return a + i if i >= 0 else 0

    def w_atoi(self):
        m = re.match(r'\s*[+-]?\d+', self.text(self.arg(0)))
        return int(m[0]) if m else 0

    def w_isalnum(self): return self.arg(0) < 128 and chr(self.arg(0)).isalnum()

    def w_strstr(self):
        i = self.text(self.arg(0)).find(self.text(self.arg(1)))
        return self.arg(0) + i if i >= 0 else 0

    def w_strcpy(self):
        self.write(self.arg(0), self.text(self.arg(1)).encode('latin-1') + b'\0')
        return self.arg(0)

    def w_strncpy(self):
        d, s, n = self.args(3)
        self.write(d, self.text(s).encode('latin-1')[:n].ljust(n, b'\0'))
        return d

    def w_strcat(self):
        self.write(self.arg(0) + len(self.text(self.arg(0))), self.text(self.arg(1)).encode('latin-1') + b'\0')
        return self.arg(0)

    def w__strdup(self):
        s = self.text(self.arg(0)).encode('latin-1') + b'\0'
        a = self.malloc(len(s))
        self.write(a, s)
        return a

    def w_tolower(self): return ord(chr(self.arg(0) & 255).lower())
    def w_towlower(self): return ord(chr(self.arg(0) & 0xffff).lower())

    def w_wcsstr(self):
        i = self.wide(self.arg(0)).find(self.wide(self.arg(1)))
        return self.arg(0) + 2 * i if i >= 0 else 0

    def w_wcschr(self):
        i = (self.wide(self.arg(0)) + '\0').find(chr(self.arg(1) & 0xffff))
        return self.arg(0) + 2 * i if i >= 0 else 0

    def w___chkstk(self):
        self.uc.reg_write(UC_ARM_REG_R4, self.uc.reg_read(UC_ARM_REG_R4) * 4)      # words in, bytes out, nothing else
        return 0.0

    def w_wcslen(self): return len(self.wide(self.arg(0)))

    def w_wcsrchr(self):
        a, c = self.args(2)
        i = (self.wide(a) + '\0').rfind(chr(c & 0xffff))
        return a + 2 * i if i >= 0 else 0

    def w_wcscpy(self):
        self.write(self.arg(0), (self.wide(self.arg(1)) + '\0').encode('utf-16le'))
        return self.arg(0)

    def w__wcsicmp(self):
        x, y = self.wide(self.arg(0)).lower(), self.wide(self.arg(1)).lower()
        return (x > y) - (x < y)

    def w__wcsnicmp(self):
        x, y = (self.wide(self.arg(i))[:self.arg(2)].lower() for i in (0, 1))
        return (x > y) - (x < y)

    def w_getenv(self): return 0
    def w_atexit(self): return 0
    def w__purecall(self): raise Fault('a pure virtual function was called')
    def w_abort(self): raise Fault(f'abort, from {self.where(self.uc.reg_read(UC_ARM_REG_LR))}')

    def w_qsort_s(self):
        base, n, size, compare, context = self.args(5)
        self.sort(base, n, size, lambda a, b: signed(self.call(compare, context, a, b)))

    def w_qsort(self):
        base, n, size, compare = self.args(4)
        self.sort(base, n, size, lambda a, b: signed(self.call(compare, a, b)))

    def sort(self, base, n, size, compare):
        if n < 2:
            return
        items = [self.read(base + i * size, size) for i in range(n)]
        a, b = self.malloc(size), self.malloc(size)
        from functools import cmp_to_key

        def one(x, y):
            self.write(a, x)
            self.write(b, y)
            return compare(a, b)
        items.sort(key=cmp_to_key(one))
        self.write(base, b''.join(items))
        self.free(a)
        self.free(b)

    # numbers: arguments and results in the floating-point registers
    def d(self, n): return struct.unpack('<d', struct.pack('<Q', self.uc.reg_read(UC_ARM_REG_D0 + n)))[0]
    def s(self, n): return struct.unpack('<f', struct.pack('<I', self.uc.reg_read(UC_ARM_REG_S0 + n)))[0]

    def give_d(self, v):
        self.uc.reg_write(UC_ARM_REG_D0, struct.unpack('<Q', struct.pack('<d', v))[0])
        return 0.0

    def give_s(self, v):
        try:
            self.uc.reg_write(UC_ARM_REG_S0, struct.unpack('<I', struct.pack('<f', v))[0])
        except OverflowError:
            self.uc.reg_write(UC_ARM_REG_S0, 0x7f800000 if v > 0 else 0xff800000)
        return 0.0

    # text with numbers in it
    def format(self, text, ap, wide=False):
        out, i = '', 0

        def word():
            nonlocal ap
            ap += 4
            return self.u32(ap - 4)

        def pair():
            nonlocal ap
            ap = (ap + 7) & ~7
            ap += 8
            return struct.unpack('<Q', self.read(ap - 8, 8))[0]
        while i < len(text):
            c = text[i]
            i += 1
            if c != '%':
                out += c
                continue
            spec = ''
            while text[i] in '-+ #0123456789.*':
                spec += str(signed(word())) if text[i] == '*' else text[i]
                i += 1
            size = ''
            while text[i] in 'hlLzjtwI':
                size += text[i]
                i += 1
                if size == 'I' and text[i:i + 2] in ('64', '32'):
                    size += text[i:i + 2]
                    i += 2
            k = text[i]
            i += 1
            long = size in ('ll', 'I64', 'j', 'L')
            if k in 'di':
                out += f'%{spec}d' % (signed(pair(), 64) if long else signed(word()))
            elif k in 'uxXo':
                out += f'%{spec}{k if k != "u" else "d"}' % (pair() if long else word())
            elif k in 'fFgGeE':
                out += f'%{spec}{k}' % struct.unpack('<d', struct.pack('<Q', pair()))[0]
            elif k == 's':
                a = word()
                out += f'%{spec}s' % ('(null)' if not a else self.wide(a) if size in ('l', 'w') or (wide and size != 'h') else self.text(a))
            elif k == 'c':
                out += chr(word() & 255)
            elif k == 'p':
                out += '%08X' % word()
            elif k == '%':
                out += '%'
            else:
                raise Fault(f'%{spec}{size}{k} is not played here')
        return out

    def w___stdio_common_vsprintf(self):
        _, _, buffer, count, form, _, ap = self.args(7)
        options = self.arg(0)
        s = self.format(self.text(form), ap).encode('latin-1')
        if buffer and count:
            if len(s) < count:
                self.write(buffer, s + b'\0')
            else:
                self.write(buffer, s[:count - 1] + b'\0')
                return len(s) if options & 2 else -1               # _CRT_INTERNAL_PRINTF_STANDARD_SNPRINTF_BEHAVIOR
        return len(s)

    def w___stdio_common_vswprintf(self):
        _, _, buffer, count, form, _, ap = self.args(7)
        s = self.format(self.wide(form), ap, True)
        if len(s) >= count:
            return -1
        self.write(buffer, (s + '\0').encode('utf-16le'))
        return len(s)

    def w___stdio_common_vfprintf(self):
        _, _, _, form, _, ap = self.args(6)
        s = self.format(self.text(form), ap)
        self.output.append(s)
        return len(s)

    def w_fwrite(self):
        at, size, n = self.args(3)
        self.output.append(self.read(at, size * n).decode('latin-1'))
        return n

    def w__wassert(self):                                           # only in a build with the compiler's and Mesa's own checks
        raise Fault(f'{self.wide(self.arg(0))}, {self.wide(self.arg(1))}:{self.arg(2)}')

    def w___acrt_iob_func(self): return 0x1000 + self.arg(0)
    def w_fflush(self): return 0
    def w_puts(self): self.output.append(self.text(self.arg(0)) + '\n')
    def w_fputs(self): self.output.append(self.text(self.arg(0)))
    def w_putchar(self): self.output.append(chr(self.arg(0) & 255))
    def w_fputc(self): self.output.append(chr(self.arg(0) & 255))

    # what kind of number: 0 zero, 1 infinite, 2 none, -1 usual, -2 very small
    @staticmethod
    def _kind(v, least):
        return 2 if v != v else 1 if math.isinf(v) else 0 if v == 0 else -2 if abs(v) < least else -1

    def w__dclass(self): return self._kind(self.d(0), 2.0 ** -1022)
    def w__fdclass(self): return self._kind(self.s(0), 2.0 ** -126)
    def w__fdtest(self): return self._kind(struct.unpack('<f', self.read(self.arg(0), 4))[0], 2.0 ** -126) & 0xffff

    def w_frexp(self):
        m, e = math.frexp(self.d(0))
        self.write(self.arg(0), struct.pack('<i', e))
        return self.give_d(m)

    def w_ldexp(self): return self.give_d(math.ldexp(self.d(0), self.arg(0) - (self.arg(0) >> 31 << 32)))
    def w_lrint(self): return round(self.d(0))
    def w_lrintf(self): return round(self.s(0))
    def w_llrint(self): return round(self.d(0)) & 2 ** 64 - 1,
    def w_llrintf(self): return round(self.s(0)) & 2 ** 64 - 1,


def _math(name, f, count=1):
    def d(self): return self.give_d(f(*(self.d(i) for i in range(count))))
    def s(self): return self.give_s(f(*(self.s(i) for i in range(count))))
    setattr(Arm, 'w_' + name, d)
    setattr(Arm, 'w_' + name + 'f', s)


def _safe(f):
    def g(*a):
        try:
            return f(*a)
        except ValueError:
            return math.nan
        except OverflowError:
            return math.inf
        except ZeroDivisionError:
            return math.inf
    return g


for _n in 'sin cos tan asin acos atan exp floor ceil trunc fabs sqrt'.split():
    _math(_n, _safe(lambda x, _f=getattr(math, _n): float(_f(x))))
for _n in ('log', 'log2', 'log10'):
    _math(_n, lambda x, _f=getattr(math, _n): _f(x) if x > 0 else -math.inf if x == 0 else math.nan)
_math('exp2', _safe(lambda x: 2.0 ** x))
_math('pow', _safe(lambda x, y: math.pow(x, y)), 2)
_math('fmod', _safe(math.fmod), 2)
_math('atan2', math.atan2, 2)
_math('fmin', min, 2)
_math('fmax', max, 2)
_math('round', lambda x: math.floor(abs(x) + 0.5) * math.copysign(1, x))
_math('rint', lambda x: float(round(x)))
_math('nearbyint', lambda x: float(round(x)))
_math('fma', lambda x, y, z: x * y + z, 3)
