#!/usr/bin/env python3
"""Exercise linked ARMNT check_tone in Unicorn; no Windows guest, endpoints or drivers.

From the project root (existing 15035 headers, LLVM and install.wim):
  t=$(mktemp -d)
  /usr/bin/python3 -B audio-wifi-check/build.py --out "$t" --include build/windows-avwifi-15035/check/sdk/usr/share/mingw-w64/include
  /usr/bin/python3 -B audio-wifi-check/tone_regression.py "$t/build.json"
"""
import argparse
from dataclasses import dataclass, replace
import hashlib
import io
import json
import math
from pathlib import Path
import struct
import zipfile

import pefile
import unicorn
from unicorn import Uc, UcError, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE
from unicorn import arm_const as arm

PAGE = 4096
STACK, FORMAT, OUTPUT, CRT = 0x10000000, 0x11000000, 0x12000000, 0x13000000
RET = CRT + 0x100
# The PE's own calls execute through its imported thunks. Only these CRT contracts are modeled.
STUBS = {b'memcmp': CRT, b'memcpy': CRT + 2}
POISON = bytes((57 + i * 173) % 256 for i in range(PAGE))
PCM, FLOAT, EXT = 1, 3, 0xfffe
BOTH, LEFT, RIGHT = range(3)
GUID_SUFFIX = bytes.fromhex('00001000800000aa00389b71')
REGS = (arm.UC_ARM_REG_R0, arm.UC_ARM_REG_R1, arm.UC_ARM_REG_R2, arm.UC_ARM_REG_R3)


@dataclass(frozen=True)
class Format:
    tag: int = PCM
    bits: int = 16
    channels: int = 2
    rate: int = 14080  # 32 frames per cycle; hit every table phase, including both signs.
    sub: int = PCM
    valid: int | None = None
    mask: int = 3
    align: int | None = None
    byte_rate: int | None = None
    extra: int | None = None
    suffix: bytes = GUID_SUFFIX

    def pack(self):
        align = self.channels * (self.bits // 8) if self.align is None else self.align
        avg = self.rate * align if self.byte_rate is None else self.byte_rate
        ext = b''
        if self.tag == EXT:
            valid = self.bits if self.valid is None else self.valid
            ext = struct.pack('<HII', valid, self.mask, self.sub) + self.suffix
        count = len(ext) if self.extra is None else self.extra
        return struct.pack('<HHIIHHH', self.tag, self.channels, self.rate, avg, align, self.bits, count) + ext[:count]


def expected(fmt, mode, frames):
    """Closed-form phase, mathematical sine and signed quantization (not the C table/loop)."""
    out = bytearray()
    bits = fmt.bits
    valid = bits if fmt.valid is None else fmt.valid
    for i in range(frames):
        phase_bin = (i * 440 * 32 // fmt.rate) % 32
        peak = round(1000 * math.sin(math.tau * phase_bin / 32))
        for ch in range(fmt.channels):
            sample = peak if mode == BOTH or mode == ch + 1 else 0
            if (fmt.sub if fmt.tag == EXT else fmt.tag) == FLOAT:
                out.extend(struct.pack('<f', sample / 32768))
            else:
                code = sample * (1 << (valid - 1)) // 32768
                if bits == 8:
                    code += 1 << (valid - 1)  # unsigned PCM silence at 0x80
                out.extend((code << (bits - valid)).to_bytes(bits // 8, 'little', signed=bits != 8))
    return bytes(out)


def cases():
    for tag, sub, bits, valid in [
        (PCM, PCM, n, n) for n in (8, 16, 24, 32)
    ] + [
        (FLOAT, FLOAT, 32, 32), (EXT, FLOAT, 32, 32), (EXT, PCM, 8, 7),
        (EXT, PCM, 16, 12), (EXT, PCM, 24, 20), (EXT, PCM, 32, 24), (EXT, PCM, 32, 10),
    ]:
        fmt = Format(tag=tag, sub=sub, bits=bits, valid=valid)
        for mode in (BOTH, LEFT, RIGHT):
            yield f'{tag:04x}-{sub}-{valid}in{bits}-{("both","left","right")[mode]}', fmt, mode, 67, True
    base = Format()
    ext = replace(base, tag=EXT)
    for label, fmt, mode, frames in [
        ('48k-left', replace(base, rate=48000), LEFT, 251),
        ('44k1-float-right', replace(ext, sub=FLOAT, bits=32, rate=44100), RIGHT, 277),
        ('mono-both', replace(base, channels=1), BOTH, 67),
        ('other-pair-both', replace(ext, mask=0x30), BOTH, 67),
        ('unmapped-both', replace(ext, mask=0), BOTH, 67),
        ('six-channel-both', replace(ext, channels=6, mask=0x3f), BOTH, 67),
        ('empty-success', base, LEFT, 0), ('one-frame', base, RIGHT, 1),
    ]:
        yield label, fmt, mode, frames, True
    for label, fmt, mode in [
        ('mask-unspecified', replace(ext, mask=0), LEFT),
        ('mask-other-pair', replace(ext, mask=0x30), RIGHT),
        ('mask-incomplete', replace(ext, mask=1), LEFT),
        ('mask-extra', replace(ext, mask=7), RIGHT),
        ('mono-left', replace(base, channels=1), LEFT),
        ('surround-right', replace(ext, channels=6, mask=0x3f), RIGHT),
        ('bad-mode', base, 3), ('negative-mode', base, 0xffffffff),
        ('empty-channels', replace(base, channels=0), BOTH),
        ('empty-rate', replace(base, rate=0), BOTH),
        ('below-nyquist', replace(base, rate=440), RIGHT),
        ('at-nyquist', replace(base, rate=880), LEFT),
        ('excessive-rate', replace(base, rate=1000001), BOTH),
        ('bad-byte-rate', replace(base, byte_rate=7), BOTH),
        ('byte-rate-overflow', replace(base, rate=1000000, channels=8192, byte_rate=(16384*1000000) & 0xffffffff), BOTH),
        ('bad-stride', replace(base, align=3), LEFT),
        ('empty-bits', replace(base, bits=0), BOTH),
        ('packed-20', replace(base, bits=20), BOTH),
        ('unknown-tag', replace(base, tag=0x55), BOTH),
        ('float16', replace(base, tag=FLOAT, bits=16), LEFT),
        ('float64', replace(base, tag=FLOAT, bits=64), RIGHT),
        ('float-partial', replace(ext, sub=FLOAT, bits=32, valid=24), BOTH),
        ('empty-valid', replace(ext, valid=0), LEFT),
        ('pcm-full-scale-step', replace(ext, valid=1), LEFT),
        ('pcm-one-sided-step', replace(ext, valid=6), RIGHT),
        ('excessive-valid', replace(ext, valid=17), RIGHT),
        ('missing-extension', replace(ext, extra=0), BOTH),
        ('short-extension', replace(ext, extra=21), RIGHT),
        ('unknown-subtype', replace(ext, sub=0x55), LEFT),
        ('oversized-subtype', replace(ext, sub=0x10001), RIGHT),
        ('bad-guid-tail', replace(ext, suffix=GUID_SUFFIX[:-1]+bytes(1)), BOTH),
    ]:
        yield label, fmt, mode, 67, False


def check(condition, message):
    if not condition:
        raise ValueError(message)


def read_bundle(path):
    raw = path.read_bytes()
    payloads = ('AvCheck.exe', 'README.zh-CN.txt')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        check(sorted(archive.namelist()) == sorted((*payloads, 'SHA256SUMS.txt')), 'wrong or duplicate ZIP members')
        data = {name: archive.read(name) for name in archive.namelist()}  # also checks each member CRC
    hashes = {name: hashlib.sha256(value).hexdigest() for name, value in data.items()}
    actual = sorted(data['SHA256SUMS.txt'].decode('ascii').splitlines())
    check(actual == sorted(f'{hashes[name]}  {name}' for name in payloads), 'ZIP member checksum mismatch')
    data['README.zh-CN.txt'].decode('utf-8-sig')
    return data['AvCheck.exe'], dict(name=path.name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                                     member_sha256=hashes)


def load(contents, receipt):
    digest = hashlib.sha256(contents).hexdigest()
    check((digest, len(contents)) == (receipt['sha256'], receipt['bytes']), 'EXE/receipt SHA-256 or size mismatch')
    pe = pefile.PE(data=contents)
    opt = pe.OPTIONAL_HEADER
    check((pe.FILE_HEADER.Machine, opt.Magic, opt.Subsystem, opt.AddressOfEntryPoint & 1) ==
          (0x01c4, 0x10b, 3, 1), 'expected Windows ARMNT PE32 Thumb CUI executable')
    rva = int(receipt['symbols_rva']['check_tone'], 0)
    text = pe.get_section_by_rva(rva)
    check(rva % 2 == 0 and text is not None and text.Characteristics & 0x20000000 and
          rva - text.VirtualAddress < text.SizeOfRawData, 'linked symbol is not in a raw executable section')
    image = bytearray(pe.get_memory_mapped_image())
    found = set()
    for provider in pe.DIRECTORY_ENTRY_IMPORT:
        if provider.dll.lower() == b'msvcrt.dll':
            for imp in provider.imports:
                if imp.name in STUBS:
                    struct.pack_into('<I', image, imp.address - opt.ImageBase, STUBS[imp.name] | 1)
                    found.add(imp.name)
    check(found == STUBS.keys(), 'required CRT imports not found')
    return bytes(image), opt.ImageBase, opt.SizeOfImage, rva, text.VirtualAddress, text.Misc_VirtualSize


def run_case(binary, fmt, mode, frames, wanted, edge):
    image, base, size, rva, text, text_size = binary
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    uc.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
    uc.reg_write(arm.UC_ARM_REG_FPEXC, 1 << 30)
    uc.mem_map(base, size, UC_PROT_READ)
    uc.mem_write(base, image)
    uc.mem_protect(base + text, (text_size + PAGE-1) // PAGE * PAGE, UC_PROT_READ | UC_PROT_EXEC)
    uc.mem_map(STACK, PAGE * 2, UC_PROT_READ | UC_PROT_WRITE)
    uc.mem_map(FORMAT, PAGE, UC_PROT_READ)
    header = fmt.pack()
    header_at = FORMAT + PAGE - len(header)
    uc.mem_write(header_at, header)  # No readable byte beyond the declared structure.
    n = len(wanted) if wanted is not None else 0
    uc.mem_map(OUTPUT, PAGE, UC_PROT_READ | (UC_PROT_WRITE if n else 0))
    uc.mem_write(OUTPUT, POISON)
    check(n <= PAGE, 'fixture output exceeds guard page')
    offset = 0 if edge == 'start' else PAGE - n
    out = OUTPUT + offset  # On rejection/end or empty/end this is an unmapped address.
    uc.mem_map(CRT, PAGE, UC_PROT_READ | UC_PROT_EXEC)
    uc.mem_write(CRT, bytes.fromhex('70477047'))  # bx lr for each modeled CRT import

    def c_runtime(cpu, pc, _size, _data):
        dst, src, count = (cpu.reg_read(r) for r in REGS[:3])
        if pc == STUBS[b'memcmp']:
            a, b = cpu.mem_read(dst, count), cpu.mem_read(src, count)
            cpu.reg_write(REGS[0], ((a > b) - (a < b)) & 0xffffffff)
        elif pc == STUBS[b'memcpy']:
            check((out <= dst and dst + count <= out + n) or
                  (STACK <= dst and dst + count <= STACK + 2*PAGE), 'CRT write outside output or stack')
            cpu.mem_write(dst, bytes(cpu.mem_read(src, count)))
        # memcpy returns its original destination in r0.

    uc.hook_add(UC_HOOK_CODE, c_runtime, begin=CRT, end=CRT+2)
    for reg, value in zip(REGS, (out, header_at, frames, mode)):
        uc.reg_write(reg, value)
    sp = STACK + 2 * PAGE
    uc.reg_write(arm.UC_ARM_REG_SP, sp)
    uc.reg_write(arm.UC_ARM_REG_LR, RET | 1)
    uc.emu_start((base + rva) | 1, RET, count=300000)
    check(uc.reg_read(arm.UC_ARM_REG_PC) == RET and uc.reg_read(arm.UC_ARM_REG_SP) == sp,
          'did not return via Thumb LR with restored stack')
    check(uc.reg_read(REGS[0]) == int(wanted is not None), 'wrong BOOL return')
    actual = bytes(uc.mem_read(OUTPUT, PAGE))
    full = POISON[:offset] + (wanted or b'') + POISON[offset+n:]
    if actual != full:
        i = next(i for i in range(PAGE) if actual[i] != full[i])
        raise ValueError(f'first differing byte at output offset {i-offset}: got {actual[i]:02x}, expected {full[i]:02x}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('receipt', type=Path, help='build.json from the same link as the executable')
    source = ap.add_mutually_exclusive_group()
    source.add_argument('--exe', type=Path, help='exact EXE to verify (defaults to sibling of receipt)')
    source.add_argument('--zip', type=Path, help='check the diagnostic ZIP and execute its embedded EXE')
    ap.add_argument('--json', type=Path, help='write a compact pass receipt after all cases succeed')
    args = ap.parse_args()
    meta = json.loads(args.receipt.read_bytes())
    bundle = None
    if args.zip:
        executable, bundle = read_bundle(args.zip)
    else:
        executable = (args.exe or args.receipt.with_name(meta['executable'])).read_bytes()
    binary = load(executable, meta)
    passed, rejected, decoded, failures = [], [], 0, []
    for label, fmt, mode, frames, accepted in cases():
        wanted = expected(fmt, mode, frames) if accepted else None
        for edge in ('start', 'end'):
            try:
                run_case(binary, fmt, mode, frames, wanted, edge)
            except (ValueError, UcError) as exc:
                failures.append(f'{label}/{edge}: {exc}')
        (passed if accepted else rejected).append(label)
        decoded += 2 * len(wanted or b'')
    if failures:
        raise SystemExit('FAIL: ' + '\n'.join(failures))
    report = dict(exe_sha256=meta['sha256'], exe_bytes=meta['bytes'], check_tone_rva=hex(binary[3]),
                  fixture_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  unicorn=unicorn.__version__, pefile=pefile.__version__, accepted=passed, rejected=rejected,
                  placements=['start','end'], invocations=2*(len(passed)+len(rejected)), expected_sample_bytes_compared=decoded)
    if bundle:
        report['zip_readback'] = bundle
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + '\n')
    print(f"PASS sha256={meta['sha256']} check_tone={report['check_tone_rva']} accepted={len(passed)} "
          f"rejected={len(rejected)} invocations={report['invocations']} sample_bytes={decoded} guards=ok")


if __name__ == '__main__':
    main()
