#!/usr/bin/env python3
"""编译脚本。

    build.py host      电脑上的对照测试程序（i386 和 ARM Linux，静态）
    build.py win       Windows ARM32 程序
    build.py winstat   同上，带统计
    build.py guest     x86 测试程序
    build.py dist      安装程序和免安装压缩包，放在 build/dist
    build.py vmtest    虚拟机里用的 ARM 测试程序
    build.py all       除 winstat 以外全部
可以一次写几个目标。
"""
import concurrent.futures as cf
import pathlib
import re
import struct
import subprocess
import sys
import zipfile

VERSION = '0.14'
ROOT = pathlib.Path(__file__).resolve().parent
TOOLS = ROOT.parent / 'desktop/.build/tools/usr'
CLANG = str(TOOLS / 'bin/clang-18')
LLVM = TOOLS / 'lib/llvm-18/bin'
OUT = ROOT / 'build'

WARN = ['-Wall', '-Wextra', '-Wno-unused-parameter', '-Wno-atomic-alignment', '-Werror=implicit-function-declaration',
        '-Werror=return-type', '-Werror=incompatible-pointer-types']
JIT = ['src/jit/jit.c', 'src/jit/enter.S']
BASE = ['-std=gnu11', '-O2', '-ffreestanding', '-fno-math-errno', '-ffp-contract=off', '-fno-stack-protector',
        '-fno-vectorize', '-fno-slp-vectorize', '-fno-builtin', '-fno-strict-aliasing', *WARN, '-Isrc', '-Isrc/cpu', '-Isrc/jit']
CPU = ['src/cpu/decode.c', 'src/cpu/exec.c', 'src/cpu/fpu.c', 'src/cpu/sse.c']
HOST = {
    'i386': (['--target=i386-linux-gnu', '-march=pentium4', '-mstackrealign', '-fno-pic'], 'elf_i386'),
    'arm': (['--target=armv7-linux-gnueabihf', '-mthumb', '-mcpu=cortex-a9', '-mfpu=neon', '-mfloat-abi=hard',
             '-fno-pic', '-fno-unwind-tables', '-fno-asynchronous-unwind-tables'], 'armelf_linux_eabi'),
}


def run(cmd):
    r = subprocess.run([str(c) for c in cmd], cwd=ROOT, capture_output=True, text=True)
    if r.stdout or r.stderr:
        sys.stderr.write(r.stdout + r.stderr)
    if r.returncode:
        raise SystemExit(f'命令失败：{" ".join(str(c) for c in cmd)[:400]}')


def compile_all(pool, jobs):
    """jobs: [(源文件, 目标文件, 参数)]；只重编译比目标新的。"""
    headers = max(p.stat().st_mtime for g in ('src/**/*.h', 'tests/**/*.h') for p in ROOT.glob(g))
    todo = []
    for src, obj, flags in jobs:
        s = ROOT / src
        obj.parent.mkdir(parents=True, exist_ok=True)
        if obj.exists() and obj.stat().st_mtime > max(s.stat().st_mtime, headers, pathlib.Path(__file__).stat().st_mtime):
            continue
        todo.append(pool.submit(run, [CLANG, *flags, '-c', src, '-o', obj]))
    for t in todo:
        t.result()
    return [str(o) for _, o, _ in jobs]


def host(pool):
    for name, (flags, emul) in HOST.items():
        d = OUT / 'host' / name
        srcs = [*CPU, *(JIT if name == 'arm' else []), 'src/host/linux32.c', 'tests/host/diff.c']
        objs = compile_all(pool, [(s, d / (pathlib.Path(s).stem + '.o'), [*flags, *([] if s.endswith('.S') else BASE), '-Isrc/host']) for s in srcs])
        run([LLVM / 'ld.lld', '-m', emul, '-static', '-o', OUT / 'host' / f'diff-{name}', *objs])
        if name == 'i386':
            o = compile_all(pool, [('tests/host/trans.c', d / 'trans.o', [*flags, *BASE, '-Isrc/host'])])
            run([LLVM / 'ld.lld', '-m', emul, '-static', '-o', OUT / 'host/trans-i386', *objs[:-1], *o])


ARMWIN = ['--target=armv7-pc-windows-msvc', '-mthumb', '-mcpu=cortex-a9', '-mfpu=neon', '-fms-extensions',
          '-Wno-microsoft', '-DX86RUN_WIN']


def import_libs(headers=('src/win/win.h',)):
    """从头文件里的 IMPORT 声明生成导入库：Nt/Rtl/Ldr/Csr 开头的归 ntdll，其余归 kernel32"""
    names = set()
    for h in headers:
        names |= set(re.findall(r'^IMPORT [^(]*?(\w+)\(', (ROOT / h).read_text(), re.M))
    out = OUT / 'lib'
    out.mkdir(parents=True, exist_ok=True)
    libs = []
    for dll, match in (('ntdll', True), ('kernel32', False)):
        mine = sorted(n for n in names if bool(re.match(r'(Nt|Rtl|Ldr|Csr|Dbg)[A-Z]', n)) == match)
        text = f'LIBRARY {dll}.dll\nEXPORTS\n' + ''.join(f'  {n}\n' for n in mine)
        d = out / f'{dll}.def'
        if not d.exists() or d.read_text() != text or not (out / f'{dll}.lib').exists():
            d.write_text(text)
            run([LLVM / 'lld-link', '/lib', '/machine:arm', f'/def:{d}', f'/out:{out / dll}.lib'])
        libs.append(out / f'{dll}.lib')
    return libs


def link_arm(exe, objs, libs, subsystem='console', extra=()):
    run([LLVM / 'lld-link', '/nologo', '/machine:arm', '/nodefaultlib', '/entry:mainCRTStartup', f'/subsystem:{subsystem},6.02', '/dynamicbase', '/nxcompat',
         '/timestamp:0', '/opt:ref', *extra, f'/out:{exe}', *objs, *libs])


X86WIN = ['--target=i686-pc-windows-msvc', '-march=pentium4', '-mno-stack-arg-probe', '-fms-extensions', '-Wno-microsoft', '-Wno-unused-function',
          '-Wno-unused-variable']


def link_x86(out, objs, libs=(), extra=()):
    run([LLVM / 'lld-link', '/nologo', '/machine:x86', '/nodefaultlib', '/safeseh:no', '/timestamp:0', '/opt:ref', *extra, f'/out:{out}', *objs, *libs])


def x86rt(pool):
    """x86 一侧的辅助库，转成 C 数组嵌进主程序"""
    d = OUT / 'guest'
    objs = compile_all(pool, [('src/guest/x86rt.c', d / 'x86rt.o', [*X86WIN, *BASE])])
    link_x86(d / 'x86rt.dll', objs, extra=['/dll', '/noentry', '/def:src/guest/x86rt.def', '/base:0x5e000000', f'/implib:{d}/x86rt.lib'])
    data = (d / 'x86rt.dll').read_bytes()
    text = '\n'.join(','.join(str(b) for b in data[i:i + 40]) + ',' for i in range(0, len(data), 40)) + '\n'
    inc = OUT / 'gen/x86rt.inc'
    inc.parent.mkdir(parents=True, exist_ok=True)
    if not inc.exists() or inc.read_text() != text:
        inc.write_text(text)
    gl = compile_all(pool, [('src/guest/opengl32.c', d / 'opengl32.o', [*X86WIN, *BASE])])
    for n, base in (('opengl32', '0x5ec00000'), ('glu32', '0x5ed00000')):       # 系统里没有的库，放进 x86 目录
        link_x86(d / f'{n}.dll', gl, extra=['/dll', '/noentry', f'/def:src/guest/{n}.def', f'/base:{base}'])


def win(pool, out='win', extra=()):
    x86rt(pool)
    libs = import_libs()
    d = OUT / out
    srcs = [*CPU, *JIT, *sorted(str(p.relative_to(ROOT)) for p in (ROOT / 'src/win').glob('*.[cS]'))]
    newest = max(p.stat().st_mtime for p in [OUT / 'gen/x86rt.inc', ROOT / 'src/win/sigs.inc'])
    for s, f in (('loader.c', 'gen/x86rt.inc'), ('com.c', None)):
        o = d / (pathlib.Path(s).stem + '.o')
        dep = OUT / f if f else ROOT / 'src/win/sigs.inc'
        if o.exists() and o.stat().st_mtime < dep.stat().st_mtime:
            o.unlink()
    del newest
    objs = compile_all(pool, [(s, d / (pathlib.Path(s).stem + '.o'), [*ARMWIN, *([] if s.endswith('.S') else BASE), '-Isrc', '-Isrc/cpu', '-Isrc/jit', '-Ibuild/gen', f'-DVERSION=L"{VERSION}"', *extra]) for s in srcs])
    for name, sub in (('x86run', 'console'), ('x86runw', 'windows')):
        link_arm(d / f'{name}.exe', objs, libs, sub, ['/base:0x5f000000', '/stack:4194304,65536', f'/map:{d}/{name}.map'])


def winstat(pool):
    """带统计的版本：日志里定期写出哪些指令还在解释执行"""
    win(pool, 'winstat', ['-DSTATS'])


WINE = pathlib.Path('/opt/wine-devel/lib/wine/i386-windows')


def guest(pool):
    """tests/guest/*.c：x86 测试程序。gui_ 开头的用窗口子系统。"""
    d = OUT / 'guest'
    srcs = sorted((ROOT / 'tests/guest').glob('*.c'))
    compile_all(pool, [(str(s.relative_to(ROOT)), d / (s.stem + '.o'), [*X86WIN, *BASE]) for s in srcs])
    libs = [WINE / f'lib{n}.a' for n in ('kernel32', 'user32', 'gdi32', 'ole32', 'oleaut32', 'advapi32', 'winmm', 'comctl32', 'shell32')]
    for s in srcs:
        dll = s.stem.startswith('dll_')
        link_x86(d / (s.stem + ('.dll' if dll else '.exe')), [d / (s.stem + '.o')], libs,
                 ['/dll', '/entry:DllMain@12', '/base:0x10000000'] if dll else ['/entry:start', '/base:0x400000', '/fixed', f'/subsystem:{"windows" if s.stem.startswith("gui_") else "console"},4.0'])


def vmtest(pool):
    """tests/vm/*.c：直接在虚拟机里跑的 ARM32 小程序"""
    libs = import_libs()
    for src in sorted((ROOT / 'tests/vm').glob('*.c')):
        o = OUT / 'vmtest' / (src.stem + '.o')
        compile_all(pool, [(str(src.relative_to(ROOT)), o, [*ARMWIN, *BASE])])
        link_arm(OUT / 'vmtest' / (src.stem + '.exe'), [o], libs)


MANIFEST = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
<trustInfo xmlns="urn:schemas-microsoft-com:asm.v3"><security><requestedPrivileges><requestedExecutionLevel level="asInvoker" uiAccess="false"/></requestedPrivileges></security></trustInfo>
<dependency><dependentAssembly><assemblyIdentity type="win32" name="Microsoft.Windows.Common-Controls" version="6.0.0.0" processorArchitecture="*" publicKeyToken="6595b64144ccf1df" language="*"/></dependentAssembly></dependency>
</assembly>
"""


def icon(path):
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
    g = ImageDraw.Draw(im)
    g.rounded_rectangle((8, 8, 247, 247), 48, fill=(24, 90, 188, 255))
    font = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', 96)
    g.text((128, 92), 'x86', font=font, fill='white', anchor='mm')
    g.polygon([(104, 150), (104, 222), (166, 186)], fill=(255, 196, 0, 255))
    im.save(path, sizes=[(n, n) for n in (16, 24, 32, 48, 64, 256)])


def resources(ico, out):
    """清单和图标，直接写成 .res"""
    def entry(kind, name, data, flags=0x1030):
        head = struct.pack('<HHHH', 0xffff, kind, 0xffff, name) + struct.pack('<IHHII', 0, flags, 0, 0, 0)
        return struct.pack('<II', len(data), 8 + len(head)) + head + data + bytes(-len(data) % 4)
    d = ico.read_bytes()
    n = struct.unpack('<H', d[4:6])[0]
    res = struct.pack('<IIHHHH', 0, 32, 0xffff, 0, 0xffff, 0) + bytes(16)
    group = d[:6]
    for k in range(n):
        size, off = struct.unpack('<II', d[6 + 16 * k + 8:6 + 16 * k + 16])
        group += d[6 + 16 * k:6 + 16 * k + 12] + struct.pack('<H', k + 1)
        res += entry(3, k + 1, d[off:off + size])
    out.write_bytes(res + entry(14, 1, group) + entry(24, 1, MANIFEST.encode()))


def dist(pool):
    win(pool)
    d, o = OUT / 'dist', OUT / 'setup'
    d.mkdir(parents=True, exist_ok=True)
    o.mkdir(parents=True, exist_ok=True)
    icon(o / 'x86run.ico')
    resources(o / 'x86run.ico', o / 'setup.res')
    srcs = ['src/setup/setup.c', 'src/win/shell.c', 'src/win/rt.c', 'src/win/rtarm.S']
    objs = compile_all(pool, [(s, o / (pathlib.Path(s).stem + '.o'), [*ARMWIN, *([] if s.endswith('.S') else BASE), f'-DVERSION=L"{VERSION}"']) for s in srcs])
    link_arm(o / 'setup.exe', objs, import_libs(), 'windows', [o / 'setup.res'])
    pay = [('x86run.exe', OUT / 'win/x86run.exe'), ('x86runw.exe', OUT / 'win/x86runw.exe'), ('x86run.ico', o / 'x86run.ico'), ('说明.txt', ROOT / 'src/setup/说明.txt'),
           ('x86/msvcrt.dll', OUT / 'x86/msvcrt.dll'), ('x86/ucrtbase.dll', OUT / 'x86/ucrtbase.dll'), ('x86/opengl32.dll', OUT / 'guest/opengl32.dll'),
           ('x86/glu32.dll', OUT / 'guest/glu32.dll'), ('x86/Wine-LGPL-2.1.txt', pathlib.Path('/usr/share/common-licenses/LGPL-2.1'))]
    listed = re.findall(r'L"([^"]+)"', re.search(r'files\[\] = \{(.*?)\};', (ROOT / 'src/setup/setup.c').read_text(), re.S)[1])
    if [n.replace('/', '\\\\') for n, _ in pay] + ['崩溃记录.txt'] != listed:      # 最后一个是程序崩溃时才写的，不在包里
        raise SystemExit('setup.c 里要卸载的文件和这里要装的不一致')
    body, table = bytearray((o / 'setup.exe').read_bytes()), b''
    for name, src in pay:
        data = src.read_bytes()
        if name.endswith('.txt'):
            data = b'\xef\xbb\xbf' + data.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')      # 记事本能直接看
        table += name.replace('/', '\\').encode('utf-16-le').ljust(128, b'\0') + struct.pack('<II', len(body), len(data))
        body += data + bytes(-len(data) % 4)
    body += table + struct.pack('<II', len(body), len(pay)) + b'X86RPAK1'
    (d / 'x86run-setup.exe').write_bytes(body)
    with zipfile.ZipFile(d / 'x86run-免安装.zip', 'w', zipfile.ZIP_DEFLATED) as z:
        for name, src in pay:
            if name != 'x86run.ico':
                z.write(src, 'x86run/' + name)


def main():
    steps = {'host': host, 'win': win, 'winstat': winstat, 'guest': guest, 'dist': dist, 'vmtest': vmtest}
    want = sys.argv[1:] or ['all']
    bad = [w for w in want if w not in steps and w != 'all']
    if bad:
        raise SystemExit(f'不认识的目标：{" ".join(bad)}。可用：{" ".join(steps)} all')
    if 'all' in want:
        want = [*(n for n in steps if n != 'winstat'), *(['winstat'] if 'winstat' in want else [])]
    with cf.ThreadPoolExecutor(8) as pool:
        for name in steps:                                 # 按依赖顺序，不按参数顺序
            if name in want:
                steps[name](pool)
                print(name, '编译完成')


if __name__ == '__main__':
    main()
