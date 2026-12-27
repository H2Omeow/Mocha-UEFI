#!/usr/bin/python3 -B
"""Build "Mocha Control Center.exe" for Windows 10 ARM32 15035 (this computer only: no network, no tablet).

  --write     builds, checks, and writes Mocha Control Center.exe, receipt.json
  --verify    builds again and compares
  --test DIR  the same program and the tests for this computer's Wine (x86_64) into DIR; --arm-test the same for ARM32
"""
import argparse, hashlib, json, os, re, struct, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LLVM = ROOT / 'desktop/.build/tools/usr'
WIM = ROOT / '.deps/windows-media/15035-arm32/sources/install.wim'
NAME = 'Mocha Control Center.exe'
TESTS = ['shot', 'devices', 'touch', 'letters', 'helpers', 'screen']    # tests/*.c: pages as pictures; data.c with invented devices; a finger; outlines for host.c; arm.S; screen sizes
SOURCES = ['draw', 'icons', 'ui', 'say', 'sys', 'main', 'data', 'act']
ARCH = {'arm': ['--target=thumbv7-pc-windows-msvc', '-mcpu=cortex-a15'], 'x64': ['--target=x86_64-pc-windows-msvc', '-mno-stack-arg-probe']}
FLAGS = ['-std=c11', '-O2', '-ffast-math', '-ffreestanding', '-fno-stack-protector', '-fno-unwind-tables', '-fno-asynchronous-unwind-tables', '-fno-ident',
         '-Wall', '-Wextra', '-Werror', '-Wno-unused-command-line-argument']


def need(ok, why):
    if not ok:
        raise SystemExit('FAIL: ' + why)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def tool(name, *args, cwd):
    env = dict(os.environ, LD_LIBRARY_PATH=os.pathsep.join(str(LLVM / p) for p in ('lib/x86_64-linux-gnu', 'lib/llvm-18/lib')))
    r = subprocess.run([str(LLVM / 'bin' / name), *map(str, args)], env=env, cwd=cwd, capture_output=True, text=True)
    need(r.returncode == 0, f'{name}\n{r.stdout}{r.stderr}'[:6000])


def picture():
    """The pixels of girl.png as they lie in the file: a zlib stream of rows with a filter byte each; sys.c unpacks them."""
    raw, at, z = (HERE / 'assets/girl.png').read_bytes(), 8, b''
    while at < len(raw):
        n, kind = struct.unpack_from('>I4s', raw, at)
        part = raw[at + 8:at + 8 + n]
        if kind == b'IHDR':
            w, h, *rest = struct.unpack('>IIBBBBB', part)
            need(rest == [8, 6, 0, 0, 0], 'girl.png: only plain 8-bit RGBA')
        z += part if kind == b'IDAT' else b''
        at += 12 + n
    return w, h, z


def resources():
    """Icon, manifest and version as a .res file."""
    def entry(kind, name, data, lang=0x804):
        head = struct.pack('<HHHH', 0xffff, kind, 0xffff, name) + struct.pack('<IHHII', 0, 0x1030, lang, 0, 0)
        return struct.pack('<II', len(data), 8 + len(head)) + head + data + bytes(-len(data) % 4)
    out = entry(0, 0, b'', 0)
    ico = (HERE / 'assets/app.ico').read_bytes()
    n = struct.unpack_from('<H', ico, 4)[0]
    group = struct.pack('<HHH', 0, 1, n)
    for i in range(n):
        w, h, c, r, planes, bits, size, at = struct.unpack_from('<BBBBHHII', ico, 6 + 16 * i)
        out += entry(3, i + 1, ico[at:at + size])
        group += struct.pack('<BBBBHHIH', w, h, c, r, planes, bits, size, i + 1)
    out += entry(14, 1, group)
    out += entry(24, 1, (HERE / 'src/app.manifest').read_bytes(), 0)

    def block(key, value=b'', kids=b'', text=False):
        head = key.encode('utf-16le') + b'\0\0'
        head += bytes(-(6 + len(head)) % 4)
        body = head + value + (bytes(-len(value) % 4) + kids if kids else b'')
        return struct.pack('<HHH', 6 + len(body), len(value) // 2 if text else len(value), int(text)) + body

    def join(parts):
        r = b''
        for p in parts:
            r += bytes(-len(r) % 4) + p
        return r
    ver = re.search(r'version_text\[\] = L"(\d+)\.(\d+)"', (HERE / 'src/ui.c').read_text())
    a, b = int(ver[1]), int(ver[2])
    fixed = struct.pack('<13I', 0xfeef04bd, 0x10000, a << 16 | b, 0, a << 16 | b, 0, 0x3f, 0, 0x40004, 1, 0, 0, 0)
    text = {'CompanyName': 'Mocha board project', 'FileDescription': 'Mocha Control Center', 'FileVersion': f'{a}.{b}', 'ProductName': 'Mocha Control Center',
            'OriginalFilename': NAME, 'ProductVersion': f'{a}.{b}'}
    strings = block('StringFileInfo', kids=block('080404b0', kids=join(block(k, (v + '\0').encode('utf-16le'), text=True) for k, v in text.items())))
    var = block('VarFileInfo', kids=block('Translation', struct.pack('<HH', 0x804, 1200)))
    out += entry(16, 1, block('VS_VERSION_INFO', fixed, join([strings, var])))
    return out


def libraries(work, arch):
    lists = {}
    for dll, name in re.findall(r'^API\((\w+), .*?, (\w+), .*\) *$', re.sub(r'\bu32 \(\*\)\(void \*\)|BOOL \(\*\)\(H, LP\)', 'void *', (HERE / 'src/win_api.h').read_text()), re.M):
        lists.setdefault(dll, []).append(name)
    for dll, names in lists.items():
        (work / f'{dll}.def').write_text(f'LIBRARY {dll}.dll\nEXPORTS\n' + ''.join(f' {n}\n' for n in names))
        tool('lld-link-18', '/lib', f'/machine:{arch}', f'/def:{dll}.def', f'/out:{dll}.lib', cwd=work)
    return [f'{d}.lib' for d in lists]


def link(work, arch, programs):
    w, h, z = picture()
    (work / 'girl.z').write_bytes(z)
    (work / 'girl.S').write_text(f'.section .rdata,"dr"\n.globl girl_z, girl_bytes, girl_w, girl_h\n.p2align 4\ngirl_z: .incbin "girl.z"\n.p2align 2\n'
                                 f'girl_bytes: .long {len(z)}\ngirl_w: .long {w}\ngirl_h: .long {h}\n')
    jobs = [(HERE / 'src' / f'{s}.c', f'{s}.obj') for s in SOURCES] + [(work / 'girl.S', 'girl.obj')]
    jobs += [(HERE / f'tests/{t}.c', f'{t}.obj') for t in TESTS if t in programs]
    if arch == 'arm':
        jobs += [(HERE / 'src/arm.S', 'arm.obj'), (HERE / 'src/arm.c', 'armc.obj')]
    jobs = [j for j in jobs if j[0].exists()]
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda j: tool('clang-18', *ARCH[arch], *(FLAGS if j[0].suffix == '.c' else []), '-c', j[0], '-o', j[1], cwd=work), jobs))
    libs = libraries(work, arch)
    objs = [o for s, o in jobs]
    out = {}
    for p in programs:
        mine = [o for o in objs if o not in ('main.obj', 'data.obj', 'act.obj', *(f'{t}.obj' for t in TESTS))]
        if p in ('touch', 'letters', 'helpers', 'screen'):
            mine = ['sys.obj', 'girl.obj', 'say.obj'] + [o for o in mine if o.startswith('arm')]
        mine += {'app': ['main.obj', 'data.obj', 'act.obj'], 'shot': ['shot.obj'], 'devices': ['devices.obj', 'act.obj'], 'touch': ['touch.obj'], 'letters': ['letters.obj'], 'helpers': ['helpers.obj'], 'screen': ['screen.obj']}[p]
        extra = []
        if p == 'app':
            (work / 'app.res').write_bytes(resources())
            extra = ['app.res']
        tool('lld-link-18', f'/machine:{arch}', f"/subsystem:{'console' if p in TESTS else 'windows'},{'10.00' if arch == 'arm' else '6.02'}", '/entry:start', '/nodefaultlib',
             '/dynamicbase', '/nxcompat', '/timestamp:0', '/opt:ref', f'/out:{p}.exe', *mine, *extra, *libs, cwd=work)
        out[p] = (work / f'{p}.exe').read_bytes()
    return out


def check(raw, work):
    """The header Windows ARM32 wants, no writable code, and every import present in 15035's own DLLs."""
    import pefile
    pe = pefile.PE(data=raw)
    need(pe.FILE_HEADER.Machine == 0x1c4 and pe.OPTIONAL_HEADER.Subsystem == 2, 'not an ARM32 window program')
    need(pe.OPTIONAL_HEADER.DllCharacteristics & 0x140 == 0x140, 'no ASLR or no NX')
    need(not any(s.Characteristics & 0xa0000000 == 0xa0000000 for s in pe.sections), 'writable code')
    wanted = {d.dll.decode().lower(): sorted(i.name.decode() for i in d.imports) for d in pe.DIRECTORY_ENTRY_IMPORT}
    subprocess.run(['7z', 'e', '-y', '-bso0', '-bsp0', '-o' + str(work / 'dll'), str(WIM), *(f'Windows/System32/{d}' for d in wanted)], check=True)
    for dll, names in wanted.items():
        have = {e.name.decode() for e in pefile.PE(str(work / 'dll' / dll)).DIRECTORY_ENTRY_EXPORT.symbols if e.name}
        need(set(names) <= have, f'{dll} of 15035 lacks {set(names) - have}')
    return wanted


def inputs():
    return [f for d in ('src', 'assets', 'tests', 'tools') for f in sorted((HERE / d).iterdir()) if f.is_file()] + [HERE / 'build.py']


def build():
    with tempfile.TemporaryDirectory(prefix='mocha-control-', dir='/dev/shm') as tmp:
        work = Path(tmp)
        raw = link(work, 'arm', ['app'])['app']
        return raw, dict(label='离线', output=dict(name=NAME, bytes=len(raw), sha256=sha(raw), signed=False),
                         sources={str(f.relative_to(HERE)): sha(f.read_bytes()) for f in inputs()}, imports_found_in_15035=check(raw, work))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--write', action='store_true')
    g.add_argument('--verify', action='store_true')
    g.add_argument('--test', metavar='DIR')
    g.add_argument('--arm-test', metavar='DIR')
    ap.add_argument('--only', choices=['app', *TESTS])
    a = ap.parse_args()
    if a.test or a.arm_test:
        d = Path(a.test or a.arm_test).resolve()
        d.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='mocha-control-', dir='/dev/shm') as tmp:
            for p, raw in link(Path(tmp), 'x64' if a.test else 'arm', [a.only] if a.only else ['app', *TESTS]).items():
                (d / f'{p}.exe').write_bytes(raw)
                print(p, len(raw))
        return
    raw, receipt = build()
    if a.write:
        (HERE / NAME).write_bytes(raw)
        (HERE / 'receipt.json').write_text(json.dumps(receipt, indent=1, ensure_ascii=False) + '\n')
    else:
        need((HERE / NAME).read_bytes() == raw, NAME + ' is not this build')
        need(json.loads((HERE / 'receipt.json').read_text()) == receipt, 'receipt.json differs')
    print('OK', receipt['output'])


if __name__ == '__main__':
    main()
