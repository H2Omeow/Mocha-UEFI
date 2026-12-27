"""Execute bounded pieces of the original ARMNT images; no guest boot or device IO."""
import struct

import unicorn as uc
from unicorn import arm_const as a

from providers import require

R = [getattr(a, 'UC_ARM_REG_R' + str(i)) for i in range(13)]
SP, LR, PC = a.UC_ARM_REG_SP, a.UC_ARM_REG_LR, a.UC_ARM_REG_PC
READ, WRITE, EXEC = uc.UC_PROT_READ, uc.UC_PROT_WRITE, uc.UC_PROT_EXEC
STACK, PAGE, STOP, THREAD = 0x21000000, 0x22000000, 0x23000000, 0x24000000
TOP = STACK + 0xf000
NT, KB, K32, NTDLL = 0x400000, 0x10000000, 0x68900000, 0x6a200000
NATIVE = 0x412fc0f1  # Unicorn Cortex-A15, not a tablet readback.
CANARY = bytes([0xa7]) * 8


def machine(*pes):
    m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
    m.ctl_set_cpu_model(a.UC_CPU_ARM_CORTEX_A15)
    for pe in pes:
        base = pe.OPTIONAL_HEADER.ImageBase
        m.mem_map(base, pe.OPTIONAL_HEADER.SizeOfImage, READ)
        m.mem_write(base, pe.get_memory_mapped_image())
        for s in pe.sections:
            size = (max(s.Misc_VirtualSize, s.SizeOfRawData) + 4095) & ~4095
            prot = sum(p for b, p in ((0x40000000, READ), (0x80000000, WRITE), (0x20000000, EXEC))
                       if s.Characteristics & b)
            if size:
                m.mem_protect(base + s.VirtualAddress, size, prot)
    m.mem_map(STACK, 65536, READ | WRITE)
    m.mem_map(PAGE, 4096, READ | WRITE)
    m.mem_map(STOP, 4096, READ | EXEC)
    return m


def block(m, start, end, limit=2000):
    m.emu_start(start | 1, end, count=limit)
    require(m.reg_read(PC) == end, 'did not reach expected stop at %#x (got %#x)' % (end, m.reg_read(PC)))


def put(m, addr, fmt, *vals):
    m.mem_write(addr, struct.pack('<' + fmt, *vals))


def word(m, addr):
    return struct.unpack('<I', bytes(m.mem_read(addr, 4)))[0]


def hook(m, addr, fn):
    return m.hook_add(uc.UC_HOOK_CODE, fn, begin=addr, end=addr)


def export(pe, name, rva):
    found = [(x.address, x.forwarder) for x in pe.DIRECTORY_ENTRY_EXPORT.symbols if x.name == name.encode()]
    require(found == [(rva | 1, None)], 'unexpected export: ' + name)
    return pe.OPTIONAL_HEADER.ImageBase + (rva | 1)


def slot(pe, name, host, rva):
    found = [s.address for x in pe.DIRECTORY_ENTRY_IMPORT if x.dll.decode().lower() == host
             for s in x.imports if s.name == name.encode()]
    require(found == [pe.OPTIONAL_HEADER.ImageBase + rva], 'unexpected import: ' + name)
    return found[0]


def kernel_reply(nt, midr, *, preexisting=None, nonzero_index=False, short=False):
    """Run MIDR extraction, the zero-index publisher slice and a class-1 user-mode query separately."""
    m = machine(nt)
    cookie = bytes([0xcd]) * 4
    m.mem_write(PAGE + 0x3bc, cookie * 3)
    m.mem_map(THREAD, 4096, READ | WRITE)
    m.mem_write(THREAD + 0x15a, bytes([1]))  # PreviousMode = UserMode; run the ordinary valid-buffer probe.
    m.reg_write(a.UC_ARM_REG_CP_REG, (15, 0, 0, 13, 0, 0, 3, THREAD))
    put(m, NT + 0x26afa0, 'I', 0x7fff0000)  # user probe ceiling fixture
    put(m, NT + 0x26ac7c, 'I', 1)          # unrelated count in the class-1 reply
    m.mem_write(NT + 0x26ac48, bytes([0]))
    m.reg_write(R[0], PAGE)
    m.reg_write(SP, TOP)
    captured = []
    def midr_return(m, pc, size, _):
        # MRC has actually retired. Only now supply a counterfactual input to that destination.
        require(m.reg_read(R[9]) == NATIVE and not captured, 'unexpected processor-model MIDR')
        captured.append(m.reg_read(R[9]))
        m.reg_write(R[9], midr)
    hook(m, NT + 0x27e9a6, midr_return)
    block(m, NT + 0x27e98c, NT + 0x27ed24)
    require(captured == [NATIVE] and m.reg_read(R[6]) == PAGE, 'lost MIDR or per-processor object')
    level, revision = struct.unpack('<HH', bytes(m.mem_read(PAGE + 0x3c0, 4)))
    expected = ((midr >> 4) & 0xfff, ((midr >> 20) & 15) << 8 | (midr & 15))
    require((level, revision) == expected and m.mem_read(PAGE+0x508, 1)[0] == midr >> 24 and
            bytes(m.mem_read(PAGE+0x3bc, 4)) == bytes(m.mem_read(PAGE+0x3c4, 4)) == cookie,
            'MIDR extraction or store extent')
    # In this variant the initialized globals deliberately disagree with the local record.
    lv, rv = preexisting if preexisting is not None else (0x4261, 0x789a)
    for rva, value in [(0x26a018, 5), (0x26ad18, lv), (0x26aecc, rv)]:
        put(m, NT + rva, 'H', value)
    m.reg_write(R[4], PAGE)
    m.reg_write(R[5], int(nonzero_index))
    m.reg_write(R[6], 0x80000080)
    block(m, NT + 0x27d9e2, NT + (0x27daa6 if nonzero_index else 0x27da04))
    cached = tuple(struct.unpack('<H', bytes(m.mem_read(NT + rva, 2)))[0] for rva in (0x26ad18, 0x26aecc))
    require(cached == ((lv, rv) if nonzero_index else expected), 'zero-index publication changed')
    # A deliberate post-publication mutation in RAM distinguishes query from rereading PRCB or MIDR.
    put(m, PAGE + 0x3c0, 'HH', 0xdddd, 0xeeee)
    out = PAGE + 0xe80
    m.mem_write(out - 8, CANARY + bytes([0xcc]) * 12 + CANARY)
    m.reg_write(SP, TOP)
    m.reg_write(LR, STOP | 1)
    for register, value in zip(R, [1, out, 11 if short else 12, 0]):
        m.reg_write(register, value)
    seen = []
    def mark(m, pc, size, _):
        seen.append(pc - NT)
    for at in (0x29cfc4, 0x29d188, 0x2ae204, 0xa9df0, 0xa9e06, 0xa9e0a):
        hook(m, NT + at, mark)
    block(m, NT + 0x29ca44, STOP)
    require(seen == [0x2ae204, 0x29cfc4, 0x29d188] + ([] if short else [0xa9df0, 0xa9e06, 0xa9e0a]),
            'different query dispatch: ' + repr(seen))
    require(bytes(m.mem_read(out - 8, 8)) == bytes(m.mem_read(out + 12, 8)) == CANARY and
            m.reg_read(SP) == TOP, 'class-1 buffer bounds or stack')
    result = bytes(m.mem_read(out, 12))
    status = m.reg_read(R[0])
    if short:
        require(status == 0xc0000004 and result == bytes([0xcc]) * 12, 'short class-1 reply')
    else:
        require(status == 0 and struct.unpack_from('<HHH', result) == (5, *cached), 'class-1 result fields')
    return result, expected


def win32(p, procinfo, *, process_version, fail_class=None):
    """Real kernel32, kernelbase and ntdll. Model the three successful system-call responses only."""
    k32, kb, nt = (p[n] for n in ('kernel32.dll', 'kernelbase.dll', 'ntdll.dll'))
    m = machine(k32, kb, nt)
    for src, symbol, dll, iat, dest, entry in (
        (k32, 'GetNativeSystemInfo', 'api-ms-win-core-sysinfo-l1-2-1.dll', 0x72c98, kb, 0xf5ac0),
        (kb, 'RtlGetNativeSystemInformation', 'ntdll.dll', 0x17e920, nt, 0x212d0),
        (kb, 'NtQueryInformationProcess', 'ntdll.dll', 0x17e3ac, nt, 0x21100),
        (kb, 'memset', 'ntdll.dll', 0x17ea50, nt, 0x23930)):
        put(m, slot(src, symbol, dll, iat), 'I', export(dest, symbol, entry))
    out = PAGE + 0x100
    m.mem_write(out - 8, CANARY + bytes([0xcc]) * 36 + CANARY)
    # Class 0 input is synthetic and distinct from the class-1 fields; no registry or shared page mapped.
    basic = bytearray(44)
    struct.pack_into('<I', basic, 8, 4096)
    struct.pack_into('<IIIIB', basic, 24, 65536, 0x10000, 0x7fff0000, 1, 1)
    calls = []
    def service(m, pc, size, _):
        cls, dst, length, retlen = [m.reg_read(r) for r in R[:4]]
        ip = m.reg_read(R[12])
        require(bytes(m.mem_read(pc, size)) == bytes.fromhex('01df'), 'not SVC #1')
        status = 0
        if pc == NTDLL + 0x212d4:
            require(ip == 0x36 and cls in (0, 1) and length == (44, 12)[cls] and retlen == 0,
                    'wrong native information request')
            calls.append(cls)
            require(STACK <= dst <= TOP - length, 'non-stack query buffer')
            if cls == fail_class:
                status = 0xc0000004
            else:
                m.mem_write(dst, bytes(basic) if cls == 0 else procinfo)
        else:
            require(pc == NTDLL + 0x21104 and ip == 0x19 and (cls, dst, retlen) == (0xffffffff, 0x25, 0x30)
                    and word(m, m.reg_read(SP)) == 0 and STACK <= length <= TOP - 0x30, 'wrong process version query')
            calls.append('process_version')
            reply = bytearray(0x30)
            struct.pack_into('<I', reply, 0x14, process_version)
            m.mem_write(length, bytes(reply))
        m.reg_write(R[0], status)
        m.reg_write(PC, (pc + size) | 1)
    for pc in (NTDLL + 0x212d4, NTDLL + 0x21104):
        hook(m, pc, service)
    m.reg_write(R[0], out)
    m.reg_write(SP, TOP)
    m.reg_write(LR, STOP | 1)
    block(m, K32 + 0x12460, STOP)
    want = [0, 1, 'process_version'] if fail_class is None else [0, 1][:fail_class + 1]
    require(calls == want and m.reg_read(SP) == TOP and
            bytes(m.mem_read(out - 8, 8)) == bytes(m.mem_read(out + 36, 8)) == CANARY, 'Win32 calls, bounds or stack')
    result = bytes(m.mem_read(out, 36))
    if fail_class is not None:
        require(result == bytes([0xcc]) * 36, 'failed query modified caller output')
        return None
    require(struct.unpack_from('<H', result)[0] == 5 and word(m, out + 20) == 1, 'Win32 architecture/count')
    fields = struct.unpack_from('<HH', result, 32)
    require(fields == ((0, 0) if process_version < 0x30033 else struct.unpack_from('<HH', procinfo, 2)),
            'Win32 level/revision mismatch')
    return fields
