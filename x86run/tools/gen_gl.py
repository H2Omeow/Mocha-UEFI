#!/usr/bin/env python3
"""生成 src/guest/opengl32.def 和 glu32.def：只取公开接口的函数名和参数字节数（来自本机 Wine 的 i386 导入库）。"""
import pathlib, re
W = pathlib.Path('/opt/wine-devel/lib/wine/i386-windows')
OUT = pathlib.Path(__file__).resolve().parent.parent / 'src/guest'
SPECIAL = {'wglCreateContext': 'noctx4', 'wglCreateLayerContext': 'noctx8', 'wglChoosePixelFormat': 'noctx8', 'wglGetPixelFormat': 'noctx4',
           'wglGetProcAddress': 'noproc4', 'wglGetDefaultProcAddress': 'noproc4', 'wglMakeCurrent': 'current8'}
for lib in ('opengl32', 'glu32'):
    f = sorted({m.groups() for m in re.finditer(rb'_(w?gl[A-Za-z0-9]+)@(\d+)', (W / f'lib{lib}.a').read_bytes())})
    lines = [f'  {n.decode()}={SPECIAL.get(n.decode(), "zero" + b.decode())}' for n, b in f]
    for n, b in f:                                         # 特殊的几个弹栈字节数也要对得上
        s = SPECIAL.get(n.decode())
        assert not s or s.endswith(b.decode()), (n, b, s)
    (OUT / f'{lib}.def').write_text(f'LIBRARY {lib}.dll\nEXPORTS\n' + '\n'.join(lines) + '\n')
    print(lib, len(lines))
