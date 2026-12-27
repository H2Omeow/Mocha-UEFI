"""Where the fields of the graphics kernel's structures are, as the compiler sees it for ARM: nothing is counted by hand."""
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import build                                                        # noqa: E402

NAMES = '''D3DKMT_ENUMADAPTERS2 D3DKMT_ADAPTERINFO D3DKMT_QUERYADAPTERINFO D3DKMT_CREATEDEVICE D3DKMT_CREATEALLOCATION D3DDDI_ALLOCATIONINFO2
D3DKMT_DESTROYALLOCATION2 D3DKMT_LOCK2 D3DKMT_UNLOCK2 D3DDDI_MAKERESIDENT D3DDDI_MAPGPUVIRTUALADDRESS D3DKMT_FREEGPUVIRTUALADDRESS
D3DKMT_CREATEPAGINGQUEUE D3DDDI_DESTROYPAGINGQUEUE D3DKMT_CREATECONTEXTVIRTUAL D3DKMT_DESTROYCONTEXT D3DKMT_CREATESYNCHRONIZATIONOBJECT2
D3DKMT_DESTROYSYNCHRONIZATIONOBJECT D3DKMT_WAITFORSYNCHRONIZATIONOBJECTFROMCPU D3DKMT_SIGNALSYNCHRONIZATIONOBJECTFROMGPU
D3DKMT_SUBMITCOMMAND D3DKMT_DESTROYDEVICE D3DKMT_GETDEVICESTATE D3DKMT_ESCAPE MOCHA_GPU_ADAPTER MOCHA_GPU_ALLOCATION
MOCHA_GPU_STATE'''.split()


def read(work):
    source = work / 'layouts.c'
    source.write_text('#include "um/mocha_winsys.h"\n#include <d3dkmthk.h>\n' + ''.join(f'{n} v{i};\n' for i, n in enumerate(NAMES)))
    kit = build.overlay(work)
    done = build.tool('clang-18', *build.FLAGS, *build.C, '-I', build.HERE, '-I', build.HERE.parent / 'gpu-windows-driver-2', '-I', build.MESA / 'include/winddk',
                      *kit, '-Xclang', '-fdump-record-layouts', '-S', '-o', '/dev/null', source)
    out = {}
    for part in done.stdout.split('*** Dumping AST Record Layout')[1:]:
        lines = [m for l in part.splitlines() if (m := re.match(r'\s*(\d+)(?::[\d-]+)? \|( +)(.*)', l))]
        name = lines[0][3].split()[-1].lstrip('_')
        fields, path = {}, []
        for m in lines[1:]:
            depth = (len(m[2]) - 1) // 2
            word = m[3].split()[-1] if not m[3].endswith(')') else ''
            path = path[:depth - 1] + [word]
            fields['.'.join(p for p in path if p)] = int(m[1])
        size = re.search(r'sizeof=(\d+)', part)
        out[name] = (fields, int(size[1]) if size else 0)
    return {n: out[n] for n in NAMES}


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(dir='/var/tmp') as t:
        for n, (f, size) in read(Path(t)).items():
            print(n, size, f)
