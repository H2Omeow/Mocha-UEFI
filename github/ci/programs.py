#!/usr/bin/python3 -B
"""Builds x86run and Mocha Control Center on GitHub's computers (Ubuntu 24.04 with clang-18, lld-18 and llvm-18).   programs.py OUT

x86run is packed without x86\\msvcrt.dll and x86\\ucrtbase.dll, which are Wine's (12.0-rc3, i386): the text in the zip says so.
At home the build scripts take clang from desktop/.build/tools/usr; here that is a link to /usr. The control center is built without two things
that are not in the repository: the picture on its first page (an empty one takes its place), and the comparison with the DLLs of Windows 15035.
"""
import importlib.util
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[2]
MISSING = """这个压缩包还缺两个文件，放进来才能用：

  x86\\msvcrt.dll
  x86\\ucrtbase.dll

它们是 Wine 12.0-rc3 的 i386 版（LGPL 2.1 或更高，https://www.winehq.org），不是本项目写的，所以没有放进来。
"""


def empty_picture(path):
    w, h = 774, 471
    part = lambda kind, data: struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    path.write_bytes(b'\x89PNG\r\n\x1a\n' + part(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0)) + part(b'IDAT', zlib.compress(bytes((1 + 4 * w) * h), 9)) + part(b'IEND', b''))


def main():
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    tools = ROOT / 'desktop/.build/tools'
    if not (tools / 'usr').exists():
        tools.mkdir(parents=True, exist_ok=True)
        (tools / 'usr').symlink_to('/usr')
    subprocess.run([sys.executable, '-B', str(ROOT / 'x86run/build.py'), 'win'], check=True)
    build = ROOT / 'x86run/build'
    with zipfile.ZipFile(out / 'x86run-without-wine-dlls.zip', 'w', zipfile.ZIP_DEFLATED) as z:
        for name, path in (('x86run.exe', 'win/x86run.exe'), ('x86runw.exe', 'win/x86runw.exe'), ('x86/opengl32.dll', 'guest/opengl32.dll'), ('x86/glu32.dll', 'guest/glu32.dll')):
            z.write(build / path, 'x86run/' + name)
        z.write(ROOT / 'x86run/src/setup/说明.txt', 'x86run/说明.txt')
        z.writestr('x86run/还缺的文件.txt', '\ufeff' + MISSING.replace('\n', '\r\n'))
    if not (ROOT / 'control-center/assets/girl.png').exists():
        empty_picture(ROOT / 'control-center/assets/girl.png')
    spec = importlib.util.spec_from_file_location('control_center', ROOT / 'control-center/build.py')
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    with tempfile.TemporaryDirectory() as tmp:
        raw = m.link(Path(tmp), 'arm', ['app'])['app']
    if struct.unpack_from('<H', raw, struct.unpack_from('<I', raw, 60)[0] + 4)[0] != 0x1c4:
        sys.exit('not an ARM32 program')
    (out / 'MochaControlCenter.exe').write_bytes(raw)
    for p in sorted(out.iterdir()):
        print(p.name, p.stat().st_size)


if __name__ == '__main__':
    main()
