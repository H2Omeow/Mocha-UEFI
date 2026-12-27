#!/usr/bin/python3
"""Offline build/test. No persistent products and no firmware inputs."""
import ctypes
import hashlib
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'gpu-r6/firmware-format'))
from verify import ARGS, CC, LD, STACK, STOP, Thumb, rg

SYMBOL = 'mocha_stop_selftest'
REFERENCE = ROOT / '.deps/gk20a-format-8e2ed51f/sources'
PINS = {'h': '36bbccd18a0bff154d2b24b6943634de704f20150c51e992b0731fffd930beb5',
        'c': '0e9b0b01a549de693d485a2655c25f6f17177710b1f7cf9906dae176b87b670b'}
SOURCES = [HERE/'sequence.c', HERE.parent/'gpu-driver/pmu_transport.c', HERE/'test.c']


def build(work):
    for ext, sha in PINS.items():
        data = (REFERENCE / ('pmu_gk20a.' + ext)).read_bytes()
        if hashlib.sha256(data).hexdigest() != sha:
            raise ValueError('wrong held Linux ' + ext)
        if ext == 'h':
            lines = data.splitlines(keepends=True)
            spans = [(54, 54), (386, 386), (415, 428), (654, 658), (676, 678),
                     (720, 725), (776, 781), (879, 882)]
            (work/'linux-wire.inc').write_bytes(b''.join(b''.join(lines[i-1:j]) for i, j in spans))
    flags = ['-std=c11', '-Wall', '-Wextra', '-Werror', '-Wpedantic', '-I', work]
    subprocess.run(['gcc', *flags, '-O2', '-fsanitize=undefined', '-fno-sanitize-recover=all',
                    '-shared', '-fPIC', *SOURCES, '-o', 'native.so'], cwd=work, check=True)
    native = getattr(ctypes.CDLL(str(work/'native.so')), SYMBOL)
    native.argtypes, native.restype = [], ctypes.c_int
    result = native()
    if result:
        raise ValueError(f'native failed at test.c:{result}')
    for src in SOURCES:
        subprocess.run([CC, '--target=thumbv7-pc-windows-msvc', '-mcpu=cortex-a15', '-mfpu=none',
                        '-mno-unaligned-access', '-mno-incremental-linker-compatible', '-ffreestanding',
                        '-isystem', ROOT/'.deps/wdk-rs5/VC/14.15.26726/include', *flags, '-Os',
                        '-c', src, '-o', src.stem + '.obj'], cwd=work, check=True)
    subprocess.run([LD, '/dll', '/noentry', '/machine:arm', '/nodefaultlib', '/timestamp:0',
                    '/subsystem:console,10.0', '/base:0x10000000', '/out:replay.dll', '/export:' + SYMBOL,
                    *(s.stem + '.obj' for s in SOURCES)], cwd=work, check=True)
    obj = (work/'sequence.obj').read_bytes()
    machine, _, timestamp = struct.unpack_from('<HHI', obj)
    if (machine, timestamp) != (0x1c4, 0):
        raise ValueError('not reproducible ARMNT COFF')
    arm = Thumb(work/'replay.dll', [SYMBOL])  # validates image, no entry, imports or TLS
    u, sp = arm.u, STACK + 0x7ff8
    u.reg_write(rg.UC_ARM_REG_SP, sp)
    u.reg_write(rg.UC_ARM_REG_LR, STOP | 1)
    u.emu_start(arm.sym[SYMBOL] | 1, STOP, count=2000000)
    result = u.reg_read(ARGS[0])
    if result or u.reg_read(rg.UC_ARM_REG_PC) != STOP or u.reg_read(rg.UC_ARM_REG_SP) != sp:
        raise ValueError(f'ARMNT did not return success, test.c:{result}')
    return obj, (work/'replay.dll').read_bytes()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='mocha-stop-') as a, tempfile.TemporaryDirectory(prefix='mocha-stop-') as b:
        first = build(Path(a))
        if first != build(Path(b)):
            raise ValueError('clean ARMNT object or replay image differed')
        print('PASS: native GCC/UBSan and ARMNT Thumb lifecycle tests; 32 quarantined wire IDs, two identical clean ARMNT builds.')
        print('sequence.obj SHA-256:', hashlib.sha256(first[0]).hexdigest())
