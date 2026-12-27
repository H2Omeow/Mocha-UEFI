#!/usr/bin/python3
"""Cross-check the same pure C functions on native host and Windows ARMNT Thumb. No OS/device simulation."""
import argparse
import ctypes as ct
import json
from pathlib import Path
import struct
import subprocess
import tempfile

import pefile
import unicorn as uc
from unicorn import arm_const as rg

from get_inputs import CACHE, HERE, ROOT, collect, digest, require

WORDS = {'mocha_netb': 68, 'mocha_ctx_boot': 6, 'mocha_pmu_image': 13, 'mocha_ucode_word': 1}
LLVM = ROOT / 'desktop/.build/tools/usr'
CC = LLVM / 'bin/clang-18'
LD = LLVM / 'lib/llvm-18/bin/lld-link'
DATA, END, OUT, STACK, STOP = 0x2000000, 0x2090000, 0x3000000, 0x4000000, 0x5000000
ARGS = (rg.UC_ARM_REG_R0, rg.UC_ARM_REG_R1, rg.UC_ARM_REG_R2, rg.UC_ARM_REG_R3)

def build(work, sources=('mocha_fw.c',), exports=WORDS):
    sources = [HERE / name for name in sources]
    subprocess.run(['gcc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-Wpedantic', '-fPIC', '-shared', *sources, '-o', work / 'host.so'], check=True)
    objs = []
    for c in sources:
        obj = c.stem + '.obj'; objs.append(obj)
        subprocess.run([CC, '--target=thumbv7-pc-windows-msvc', '-mcpu=cortex-a15', '-mno-unaligned-access', '-isystem', str(ROOT/'.deps/wdk-rs5/VC/14.15.26726/include'), '-std=c11', '-Os', '-ffreestanding', '-Wall', '-Wextra', '-Werror', '-c', c, '-o', obj], cwd=work, check=True)
    subprocess.run([LD, '/dll', '/noentry', '/machine:arm', '/subsystem:console,10.0', '/base:0x10000000', '/nodefaultlib', '/opt:ref', '/timestamp:0', '/out:layout.dll', *objs, *('/export:'+n for n in exports)], cwd=work, check=True)

class Native:
    def __init__(self, lib):
        self.lib = ct.CDLL(str(lib)); self.last = self.buf = None
        for name in WORDS:
            fn = getattr(self.lib, name)
            fn.argtypes = [ct.c_void_p, ct.c_uint32] + ([ct.c_uint32] if name == 'mocha_ucode_word' else []) + [ct.c_void_p]
            fn.restype = ct.c_int

    def call(self, name, b, idx, sentinel):
        if b is not self.last:
            self.buf = ct.create_string_buffer(b); self.last = b
        out = ct.create_string_buffer(sentinel)
        args = [self.buf, len(b)] + ([idx] if idx is not None else []) + [ct.byref(out, 4)]
        status = getattr(self.lib, name)(*args)
        return status, out.raw[:len(sentinel)]

class Thumb:
    def __init__(self, path, exports=WORDS):
        pe = pefile.PE(str(path)); h = pe.OPTIONAL_HEADER; base = h.ImageBase
        require(pe.FILE_HEADER.Machine == 0x1c4 and h.Magic == 0x10b and h.AddressOfEntryPoint == 0, 'not a no-entry ARMNT test library')
        require(not h.DATA_DIRECTORY[1].Size and not h.DATA_DIRECTORY[13].Size and not h.DATA_DIRECTORY[9].Size, 'unexpected import or TLS')
        self.sym = {s.name.decode():base+s.address for s in pe.DIRECTORY_ENTRY_EXPORT.symbols if s.name and not s.forwarder}
        require(set(self.sym) == set(exports), 'wrong parser exports')
        self.u = u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB | uc.UC_MODE_LITTLE_ENDIAN)
        u.mem_map(base, h.SizeOfImage, uc.UC_PROT_READ)
        u.mem_write(base, pe.get_memory_mapped_image())
        for s in pe.sections:
            if s.Characteristics & 0x20000000:
                require(not (s.Characteristics & 0x80000000), 'unexpected writable code')
                sz = (max(s.Misc_VirtualSize, s.SizeOfRawData) + 4095) & ~4095
                u.mem_protect(base+s.VirtualAddress, sz, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        u.mem_map(DATA, END-DATA, uc.UC_PROT_READ)
        u.mem_map(OUT, 4096, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        u.mem_map(STACK, 0x8000, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        u.mem_map(STOP, 4096, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        self.last = None

    def call(self, name, b, idx, sentinel):
        u = self.u
        if b is not self.last:
            if b: u.mem_write(END-len(b), b)
            self.last = b
        dest = OUT+4096-len(sentinel)
        u.mem_write(dest, sentinel)
        args = [END-len(b), len(b)] + ([idx] if idx is not None else []) + [dest+4]
        for reg, arg in zip(ARGS, args): u.reg_write(reg, arg)
        u.reg_write(rg.UC_ARM_REG_SP, STACK+0x7ff8); u.reg_write(rg.UC_ARM_REG_LR, STOP|1)
        u.emu_start(self.sym[name]|1, STOP, count=160000)
        require(u.reg_read(rg.UC_ARM_REG_PC) == STOP and u.reg_read(rg.UC_ARM_REG_SP) == STACK+0x7ff8, 'did not return normally')
        return u.reg_read(ARGS[0]), bytes(u.mem_read(dest, len(sentinel)))

def changed(b, offset, value):
    return b[:offset] + struct.pack('<I', value) + b[offset+4:]

def run(cache):
    inputs = collect(cache)
    with tempfile.TemporaryDirectory(prefix='mocha-fw-check-') as tmp:
        work = Path(tmp); build(work)
        binary_sha = digest((work/'layout.dll').read_bytes())
        other = work/'second'; other.mkdir(); build(other)
        require(digest((other/'layout.dll').read_bytes()) == binary_sha, 'different ARMNT rebuild')
        machines = [Native(work/'host.so'), Thumb(work/'layout.dll')]
        cases = []; calls = 0
        def check(name, b, expected, idx=None):
            nonlocal calls
            length = 4 * WORDS[name]
            guard = bytes([0xa5]) * 4
            sentinel = guard + bytes([0xcd])*length + guard
            after = sentinel if expected is None else guard + struct.pack('<'+'I'*len(expected), *expected) + guard
            require(len(after) == len(sentinel), 'test oracle has wrong output length')
            for m in machines:
                status, buf = m.call(name, b, idx, sentinel)
                require((status, buf) == (int(expected is not None), after), type(m).__name__+': '+name+' output/status differs')
            calls += 1
        p = cache/'stock'
        net = (p/'NETB_img.bin').read_bytes()
        # In downstream region-ID order; checked against the original ROM bytes.
        rows = [(15515,1916),(260,15255),(25489,1796),(17431,8058),(27285,6696),(33981,4464),
                (38445,1360),(39805,10304),(50109,2064),(52173,984),(53157,768),(53925,672),
                (54597,144),(54741,108),(54849,48),(54897,4),(54901,4),(54905,4),(54909,4),
                (54597,0),(54897,0)]
        stride = [4,4,4,4,8,12,8,8,12,12,12,12,12,12,12,4,4,4,4,12,12]
        regions = [[off, n, (n+s-1)//s] for (off,n),s in zip(rows,stride)]
        expected_net = [v for row in regions for v in row] + [0,0,4,0,15]
        check('mocha_netb', net, expected_net)
        check('mocha_netb', net[:8]+net[20:32]+net[8:20]+net[32:], expected_net)
        summaries = []
        for i, name in enumerate(('FECS_DATA','FECS_INST','GPCCS_DATA','GPCCS_INST')):
            off, n, words = regions[i]; b = net[off:off+n]
            for k in range(words):
                ref = int.from_bytes(b[4*k:4*k+4], 'little')
                check('mocha_ucode_word', b, [ref], k)
            check('mocha_ucode_word', b, None, words)
            summaries.append(dict(role=name, file_offset=off, bytes=n, words=words, zero_pad_bytes=4*words-n))
        for n in (1,2,3,4):
            part = bytes.fromhex('91a2b3c4')[:n]
            check('mocha_ucode_word', part, [int.from_bytes(part,'little')], 0)
        check('mocha_ucode_word', b'', None, 0); check('mocha_ucode_word', b'1234', None, 0xffffffff)
        def reject(label, fun, data):
            check(fun, data, None); cases.append(label)
        for name, bad in {
            'net.empty':b'', 'net.table_short':net[:259], 'net.payload_short':net[:-1], 'net.trailing':net+bytes(1),
            'net.version':changed(net,0,1), 'net.count':changed(net,4,22), 'net.id':changed(net,8,21),
            'net.duplicate':changed(net,20,1), 'net.table_alias':changed(net,16,259),
            'net.overlap':changed(net,28,260), 'net.offset':changed(net,16,0xfffffff0),
            'net.size':changed(net,12,0xffffffff), 'net.empty_inst':changed(net,12,0),
            'net.av_stride':changed(net,8+12*4+4,6695), 'net.aiv_stride':changed(net,8+12*5+4,4463),
            'net.scalar_width':changed(net,8+12*17+4,0),
        }.items(): reject(name,'mocha_netb',bad)
        boots = {}
        for f, imem in [('fecs.bin',0x4f00), ('gpccs.bin',0x2700)]:
            b = (p/f).read_bytes(); values = [16,133,136,256,imem,imem]
            check('mocha_ctx_boot', b, values); boots[f] = values
        for name, bad in {
            'boot.header_short':b[:15], 'boot.payload_short':b[:16+132], 'boot.rounded_short':b[:16+133],
            'boot.start':changed(b,0,1), 'boot.empty':changed(b,4,0), 'boot.size':changed(b,4,0xffffffff),
            'boot.imem_align':changed(b,8,imem+1), 'boot.entry_before':changed(b,12,imem-1),
            'boot.entry_after':changed(b,12,imem+133),
        }.items(): reject(name,'mocha_ctx_boot',bad)
        b = (p/'gpmu_ucode.bin').read_bytes()
        pmu = [652,37632,2,17997577,652,133,908,37376,908,5352,29068,2676,17]
        check('mocha_pmu_image', b, pmu)
        for name, bad in {
            'pmu.prefix_short':b[:395], 'pmu.image_short':b[:-1], 'pmu.desc_short':changed(b,0,392),
            'pmu.desc_oob':changed(b,0,0xffffffff), 'pmu.image_large':changed(b,4,0xffffffff),
            'pmu.tools':changed(b,8,3), 'pmu.unknown_abi':changed(b,12,0), 'pmu.compression_field':changed(b,392,1),
            'pmu.boot_offset':changed(b,80,0xffffffff), 'pmu.boot_size':changed(b,84,0),
            'pmu.boot_entry':changed(b,92,0), 'pmu.boot_app_overlap':changed(b,84,257),
            'pmu.app_offset':changed(b,96,0xfffffff0), 'pmu.app_size':changed(b,100,0xffffffff),
            'pmu.code_relative':changed(b,116,0xffffff00), 'pmu.data_relative':changed(b,124,0xffffff00),
            'pmu.code_data_overlap':changed(b,124,0), 'pmu.data_size':changed(b,128,0xffffffff),
            'pmu.overlay_count':changed(b,132,33), 'pmu.overlay_offset':changed(b,136,0xffffffff),
            'pmu.overlay_size':changed(b,140,0xffffffff),
        }.items(): reject(name,'mocha_pmu_image',bad)
        return dict(inputs=inputs, parser_sha256={s:digest((HERE/s).read_bytes()) for s in ('mocha_fw.h','mocha_fw.c')},
                    armnt=dict(sha256=binary_sha,rebuild_identical=True,machine='ARMNT PE32 Thumb',entry=0,static_and_delay_imports=0),
                    results=dict(function_calls_per_architecture=calls, architectures=['native host','Windows ARMNT instructions in Unicorn'],
                    netb_version=0, netb_number=15, region_count=21, region_ids_19_20_empty=True,
                    microcode=summaries, microcode_words_compared=sum(x['words'] for x in summaries),
                    ctx_boot_fields=['file_offset','declared','word_rounded_copy','available','imem_offset','entry'],ctx_boot=boots,
                    pmu=dict(descriptor_bytes=pmu[0],image_bytes=pmu[1],tools_version=2,app_version=pmu[3],
                             boot=[pmu[4],pmu[5]],app=[pmu[6],pmu[7]],resident_code=[pmu[8],pmu[9]],resident_data=[pmu[10],pmu[11]],overlays=17),
                    negative_layout_cases=cases, failed_parse_leaves_output_unchanged=True),
                    scope='Original firmware bytes as data only; no GPU/firmware execution, virtual device, Windows load, PnP, MMIO, DMA, card or board access.')

if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--cache', type=Path, default=CACHE)
    ap.add_argument('--output', type=Path, help='new JSON receipt only; otherwise stdout')
    args = ap.parse_args(); report = run(args.cache)
    text = json.dumps(report, indent=2) + chr(10)
    if args.output:
        with args.output.open('x') as f: f.write(text)
    print(report['results']['function_calls_per_architecture'], 'calls per architecture;', report['armnt']['sha256']) if args.output else print(text,end='')
