#!/usr/bin/env python3
"""Run the pinned MiCode symbolic-supply lookup on two local flattened trees."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
KERNEL = ROOT / '.deps/mocha-touch-kernel-temp'
REV = '79b4898e25fe3b506ff902e182b47068598c838a'
SOURCES = {
    'of_regulator.c': 'bd460951e7c497ce4e7e354dfc7cd14448f35496',
    'core.c': 'ab8a773e35f4608fc7225e1425d01caa4b3aa8f1',
}
DT = {
    'stock': ('build/windows-avwifi-15035/wifi-board/miui-cn-board.dtb',
              '4a274221594e83fee7a721a69e3178f5a8c1474302eb948165f2166e78661f54'),
    'ram': ('build/windows-triad-r7/passive-board/board-touch.dtb',
            '319a56983e1e3a3f7d1847f199becb19c38a8e78bbfda9d8d620032c69949063'),
}


def pinned_sources():
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
               GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='', GIT_TERMINAL_PROMPT='0',
               GIT_NO_REPLACE_OBJECTS='1', GIT_OPTIONAL_LOCKS='0')
    sources = {}
    for name, oid in SOURCES.items():
        path = 'drivers/regulator/' + name
        member = subprocess.check_output(['git', '-C', KERNEL, '-c', 'protocol.allow=never',
                                          'rev-parse', '--verify', REV + ':' + path], env=env, text=True).strip()
        data = (HERE / 'upstream' / name).read_bytes()
        got = hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
        if not member == got == oid:
            raise ValueError('MiCode tree or bytes do not match: ' + path)
        sources[name] = data.splitlines(keepends=True)
    return sources


def main():
    src = pinned_sources()

    def extract(file, first, last):
        return f'#line {first} "MiCode/drivers/regulator/{file}"\n'.encode() + b''.join(src[file][first-1:last])

    data = {}
    for key, (path, digest) in DT.items():
        data[key] = (ROOT / path).read_bytes()
        if hashlib.sha256(data[key]).hexdigest() != digest:
            raise ValueError('unexpected board DTB: ' + path)
    with tempfile.TemporaryDirectory(prefix='mocha-supply-') as tmp:
        out = Path(tmp)
        (out / 'legacy.inc').write_bytes(
            extract('of_regulator.c', 19, 69) + extract('core.c', 68, 73) +
            extract('core.c', 123, 131) + extract('core.c', 1264, 1316) + extract('core.c', 1428, 1476))
        (out / 'install.inc').write_bytes(extract('core.c', 4160, 4173))
        exe = out / 'lookup'
        subprocess.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-O2', '-I', out,
                        HERE / 'host.c', '-lfdt', '-o', exe], check=True)
        for case in ('stock', 'ram', 'scoped', 'missing-supply'):
            dt = data['ram' if case == 'ram' else 'stock']
            subprocess.run([exe, case, str(len(dt))], input=dt, check=True)
    print('PASS: MiCode DT consumer parsing + alias installation + name lookup; no hardware activity.')


if __name__ == '__main__':
    main()
