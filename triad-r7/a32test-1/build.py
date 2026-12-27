#!/usr/bin/python3 -B
"""Build a32fp.exe (see README.md) into the folder given. Host only."""
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'touch-platform'))
from verify_wdk import LLVM                                     # noqa: E402

ENV = dict(os.environ, LD_LIBRARY_PATH=os.pathsep.join(str(LLVM / p) for p in ('lib/x86_64-linux-gnu', 'lib/llvm-18/lib')))


def text(elf):
    """The code of an ARM ELF object."""
    at, size, count, names = struct.unpack_from('<I10x3H', elf, 32)
    head = [struct.unpack_from('<6I', elf, at + size * i) for i in range(count)]
    return next(elf[h[4]:h[4] + h[5]] for h in head if elf[head[names][4] + h[0]:].startswith(b'.text\0'))


def build(out):
    with tempfile.TemporaryDirectory(dir='/dev/shm') as t:
        t = Path(t)

        def go(*a):
            return subprocess.run([str(x) for x in a], env=ENV, cwd=t, check=True, stdout=subprocess.PIPE).stdout
        clang, link, binary = LLVM / 'bin/clang-18', LLVM / 'bin/lld-link-18', {}
        for name, flags in (('a32', ['-DA32', '-marm']), ('t32', ['-mthumb'])):
            go(clang, '--target=armv7a-none-eabi', *flags, '-c', HERE / 'snippets.S', '-o', name + '.o')
            binary[name] = text((t / (name + '.o')).read_bytes())
        (t / 'snippets.h').write_text(''.join('static const u8 %s[] = { %s };\n' % (n, ','.join(map(str, b))) for n, b in binary.items()))
        source = (HERE / 'a32fp.c').read_text()
        (t / 'kernel32.def').write_text('LIBRARY kernel32.dll\nEXPORTS\n' + ''.join(f' {n}\n' for n in re.findall(r'^IN .*?(\w+)\(', source, re.M)))
        go(link, '/lib', '/machine:arm', '/def:kernel32.def', '/out:kernel32.lib')
        cc = [clang, '--target=thumbv7-pc-windows-msvc', '-Os', '-Wall', '-Wextra', '-Wno-int-to-pointer-cast', '-ffreestanding', '-mno-implicit-float',
              '-fno-vectorize', '-fno-slp-vectorize', '-fno-stack-protector', '-I', t, HERE / 'a32fp.c']
        listing = go(*cc, '-S', '-o', '-').decode()
        own = re.findall(r'^\tv[a-z]+[.\t].*', listing, re.M)
        if own or '\tbl\t' not in listing:                      # a new thread must reach the piece without any
            raise SystemExit('floating point code in a32fp.c:\n' + '\n'.join(own))
        go(*cc, '-c', '-o', 'a32fp.obj')
        go(link, '/machine:arm', '/subsystem:console,10.00', '/entry:start', '/nodefaultlib', '/dynamicbase', '/nxcompat', '/Brepro', '/out:a32fp.exe', 'a32fp.obj', 'kernel32.lib')
        out.mkdir(parents=True, exist_ok=True)
        (out / 'a32fp.exe').write_bytes((t / 'a32fp.exe').read_bytes())
        return binary


if __name__ == '__main__':
    for name, data in build(Path(sys.argv[1])).items():
        print(name, len(data), 'bytes')
