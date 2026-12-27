#!/usr/bin/python3
"""Verify the scalar GK20A decoder against exact board source. Offline; no device I/O."""
import argparse
import ctypes
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BOARD = ROOT / 'gpu-r6/board/references'
DRV = 'drivers/gpu/nvgpu/gk20a/'
REV = '8e2ed51f321777d3e1f21d9d72effaa9420ddd4e'
# (relative path, exact source lines included in the test oracle, full-blob SHA-256)
SOURCES = [
    (DRV+'hw_mc_gk20a.h', 53, 72, '3ba2199a091fe19dc997c95fff527f1452a7dcd08c694acf6cebc86b133762c1'),
    ('include/linux/nvhost_gpu_ioctl.h', 93, 94, '3bb008d764fd44052422d3d8b64959bb2368e6633f69cbfb804d4ee3d4962f40'),
    (DRV+'gk20a.h', 567, 574, '2fda74dcbca50a9d5c11d70bc41719f228a94bd42a05215d7bf13ba97a7d09fd'),
    (DRV+'gk20a.c', 784, 800, 'e04e7602cd9a1e4f92820e4ee8a502f638f88a2fdcf4fddcb9b55b0856ad95b5'),
    (DRV+'hal.c', 19, 33, '4eb4472b8f40f0de544b083ad2466469c65b20a887bd7d04ad6fa786b3a8eafc'),
]
MC_PIN = '35f48e61b39db2225ee475af0fc2aebee898e684d95382672f54bfeb651ac89d'
NOISE = 0xe00fff00


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def oracle(w):
    index = json.loads((BOARD/'tree.json').read_bytes())
    need(index['sha'] == REV and index['truncated'] is False, 'unrecognized board Git tree')
    blobs = {e['path']: e['sha'] for e in index['tree'] if e['type'] == 'blob'}
    slices = []
    for p, a, z, pin in SOURCES:
        root = BOARD/'kernel' if p == DRV+'gk20a.c' else HERE/'reference'
        b = (root/p).read_bytes()
        git = hashlib.sha1(b'blob %d' % len(b) + bytes(1) + b).hexdigest()
        need(blobs.get(p) == git and sha(b) == pin, 'source blob or SHA-256 mismatch: '+p)
        slices.extend(b.splitlines(keepends=True)[a-1:z])
    (w/'oracle.inc').write_bytes(b''.join(slices))
    mc = HERE/'reference/linux-v6.6/drivers/memory/tegra/tegra124.c'
    need(sha(mc.read_bytes()) == MC_PIN, 'unrecognized Tegra124 MC table')
    subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC','-I',w,
                    HERE/'boot0.c',HERE/'oracle_fixture.c','-o',w/'test.so'], check=True)
    lib = ctypes.CDLL(str(w/'test.so'))
    for f in (lib.decoded, lib.original):
        f.argtypes = [ctypes.c_uint32]; f.restype = ctypes.c_uint32
    return lib


def check_ssdt(w):
    spec = importlib.util.spec_from_file_location('gpu_resources', HERE.parent/'gpu-start-resources/check.py')
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    result = mod.board(w)  # Only the two published standalone SSDTs, not the rest of that verifier.
    dsl = re.sub(r'//[^\n]*|/\*.*?\*/', '', (w/'gpu.dsl').read_text(), flags=re.S)
    names = re.findall(r'\b(?:Name|Method|PowerResource)\s*\(\s*(\w+)', dsl)
    need(names == ['_HID', '_UID', '_STA', '_CRS'], 'unexpected GPU namespace objects')
    return result['sha256']


def native(lib):
    def check(w):
        x = lib.original(w)
        need(lib.decoded(w) == x, f'host field/selection mismatch for {w:#x}')
        return x
    matches = 0
    for key in range(512):
        for rev in range(256):
            word = (key << 20) | rev
            plain, noisy = check(word), check(word | NOISE)
            need(plain == noisy, 'ignored bits changed result')
            matches += 2 * (plain & 1)
    need(matches == 512, 'wrong number of matching words')
    match = (0xea << 20) | 0xb3  # Constructed control, not a board value.
    controls = [0, 0xffffffff, match, match ^ (1 << 20), match ^ (1 << 24), match ^ (1 << 28)]
    need([check(x) & 1 for x in controls] == [0,0,1,0,0,0], 'HAL control cases')
    need(check(match) == ((0xe0 << 16) | (0xa << 12) | (0xb3 << 1) | 1), 'packed field order')
    for bit in range(32):
        if NOISE & (1 << bit):
            for word in (match, match ^ (1 << 28)):
                need(check(word) == check(word ^ (1 << bit)), 'single ignored bit changed result')
    return matches


def parse_word(s):
    v = int(s, 0)
    if not 0 <= v <= 0xffffffff:
        raise argparse.ArgumentTypeError('expected unsigned 32-bit integer')
    return v


def main():
    from thumb_test import run_arm
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--word', type=parse_word, help='optional ordinary dword in host byte order')
    args = p.parse_args()
    with tempfile.TemporaryDirectory() as d:
        w = Path(d); lib = oracle(w)
        report = {'board_commit': REV, 'source_sha256': {k: v for k, _, _, v in SOURCES},
                  'tegra124_mc_sha256': MC_PIN, 'r7_gpu_ssdt_sha256': check_ssdt(w),
                  'exhaustive_host_words': 262144, 'exhaustive_matches': native(lib),
                  'thumb': run_arm(w, HERE, ROOT, lib.original)}
        if args.word is not None:
            x = lib.decoded(args.word)
            report['supplied_integer_only'] = {'word': hex(args.word), 'architecture': hex(x >> 16),
                'implementation': (x >> 12) & 15, 'major': (x >> 5) & 15, 'minor': (x >> 1) & 15,
                'selects_gk20a_hal': bool(x & 1)}
        print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
