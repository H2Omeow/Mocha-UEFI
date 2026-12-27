import sys, os, subprocess, tempfile
from pathlib import Path
sys.dont_write_bytecode = True
F = '<workspace>/mocha-uefi/windows-desktop/screen-fit'; sys.path.insert(0, F)
import build as b
X = Path('/tmp/claude-1000/s/559886509137/scratchpad')
env = dict(os.environ, LD_LIBRARY_PATH=os.pathsep.join(str(b.LLVM / p) for p in ('lib/x86_64-linux-gnu', 'lib/llvm-18/lib')))
with tempfile.TemporaryDirectory(dir=X) as t:
    go = lambda *a: subprocess.run([str(x) for x in a], env=env, cwd=t, check=True)
    go(b.LLVM / 'bin/clang-18', '--target=thumbv7-pc-windows-msvc', '-mcpu=cortex-a15', '-Os', '-ffreestanding', '-fno-stack-protector', '-I', F, '-c', X / 'tools/probe.c', '-o', 'p.obj')
    imp = {'kernel32': 'GetStdHandle WriteFile ExitProcess', 'user32': 'EnumDisplaySettingsExW ChangeDisplaySettingsExW QueryDisplayConfig SetDisplayConfig SetProcessDpiAwarenessContext'}
    for d, n in imp.items():
        Path(t, d + '.def').write_text(f'LIBRARY {d}.dll\nEXPORTS\n' + ''.join(f' {x}\n' for x in n.split())); go(b.LLVM / 'bin/lld-link-18', '/lib', '/machine:arm', f'/def:{d}.def', f'/out:{d}.lib')
    go(b.LLVM / 'bin/lld-link-18', '/machine:arm', '/subsystem:console,10.00', '/entry:start', '/nodefaultlib', '/dynamicbase', '/nxcompat', f'/out:{X}/probe.exe', 'p.obj', 'kernel32.lib', 'user32.lib')
