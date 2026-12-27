#!/usr/bin/env python3
"""Offline Mocha GK20A private-writer oracle. No candidate source is linked.

build(outdir, source_root=None) -> (typed ctypes.CDLL, provenance dictionary).
Run this file for the reference-side boundary tests. Optional --sources points
at a full checkout root or a flat directory holding all FILES below. It must
match the pinned Git objects; no lazy Git fetch, network or hardware access.
Without it, only the held verbatim ranges and manifest are checked on replay.
"""

import argparse
import ctypes as C
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
TREE = HERE.parents[1] / "gpu-r6/board/references/tree.json"
PIN = "8e2ed51f321777d3e1f21d9d72effaa9420ddd4e"
TREE_SHA256 = "b1141c89f74480300b50073433f081648c810c4534a39d23fadfb1de998f03d7"
PREFIX = "drivers/gpu/nvgpu/gk20a/"
# Full-file Git ID and SHA-256. The MM and sync files include documentary
# context; those whole drivers are NOT compiled in this host fixture.
FILES = {
    "channel_gk20a.c": ("79c4e63975c48933a13577e5d0453b2eeea814c2", "035fec22718e79518427ef8bfa898421320a9437591eabac7356c2c6cf4cf1e4"),
    "channel_gk20a.h": ("750e3a94612ebc66b0ed9f514cb4742e11b34a8e", "b4f8301a456569a834d50e8b83808232be83d1966de476757fd62ccaf06ece97"),
    "channel_sync_gk20a.c": ("f7ced61e5b21f81750b1e2c9f14c93163c69fc61", "a530ef991978fc24c8507f971eb4da4d04c366c38ad6dbc81b6b4304353789cc"),
    "gk20a.h": ("afab9fd30e99dd16e6059904bedac445888bd801", "2fda74dcbca50a9d5c11d70bc41719f228a94bd42a05215d7bf13ba97a7d09fd"),
    "hw_pbdma_gk20a.h": ("79d8cf2a8936c217b75398b295456f0fa27d72fc", "e9c886b6fe801874f88840b1392cd58c844daf11a6a631ee8cc0ebff00e948de"),
    "hw_ram_gk20a.h": ("7eff3881e864bcd42a96df1d98dff48559010ab6", "884429591b713cb7794b6c9273600a8a870bb47b13f494b21c5a250c77e0a2b7"),
    "mm_gk20a.c": ("c5a5791f948981c6d5998fdeaa157fa252380ba7", "fd350fd569304921b5ac1c467af5e9b822451d1aa1af91b7c6d8bc966c146572"),
    "mm_gk20a.h": ("8904eb46b34ec48cd894b42d09ebdbbfa97bf098", "3d8267d4825af03082173494f454d521f564ef2fd5fe9611c4730b2c07962f19"),
}
RANGES = {
    "channel_gk20a.h:38-41": "b1949d0c2b82eb173b3f9dd95b6d05164da9a987c03a0a5bae7eb203a709bd02",
    "mm_gk20a.h:55-67": "80750c2738d0ad51fef117cf6cc9c7f5cc62942b89e3d7e704a6eaed839c1446",
    "mm_gk20a.h:211-221": "0c57e09aa16934f78e563a63e3c5f83e516277a4cacac87ad64c339b0fc13d46",
    "gk20a.h:501-509": "87da816637643ab5e8b3acccb19bbd7823055f1e2c5a5c1fe1a06fc4b9b26db7",
    "hw_pbdma_gk20a.h:57-68": "d60ac9d4c0d2b0ffff174baefe3f268de3d57fb02494b52dea9eb36c63314b1f",
    "hw_ram_gk20a.h:369-376": "aae53da2495dc8b60d3b5099293642aa1ed0f2445bb7d634f79feb5d4548819e",
    "channel_gk20a.c:1250-1265": "22839f5fc081bf4179bc182f13d2365f1d7fcc70a5f193c4c970515db5a8c0ef",
    "channel_gk20a.c:1291-1338": "e1fa71a8af20b0301207582c21a3e5b1eefd6a7e2092ed21a4ba6a4094c496f0",
    "channel_gk20a.c:1325-1325": "67f78b16a1a037828411e6bede5f014af32014af2ef0b605e03d8193d4cd0285",
}
MARKED = re.compile(rb"^/\* upstream ([\w.]+):(\d+)-(\d+) \*/\n(.*?)^/\* end upstream \*/$", re.M | re.S)
U = C.c_uint32
MAX_U32 = (1 << 32) - 1


class Observation(C.Structure):
    _fields_ = [(k, U) for k in (
        "entry0 entry1 next_put saved_put get wrap read_count sync_count publish_count "
        "published_put seen_entry0 seen_entry1 seen_saved_put").split()]


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify(source_root=None):
    raw_tree = TREE.read_bytes()
    require(sha(raw_tree) == TREE_SHA256, "wrong held tree manifest SHA-256")
    tree = json.loads(raw_tree)
    require(tree['sha'] == PIN and tree['truncated'] is False, "wrong or incomplete tree")
    by_path = {v['path']: v for v in tree['tree'] if v['type'] == 'blob'}
    lines = {}
    for name, (git_id, digest) in FILES.items():
        obj = by_path[PREFIX + name]
        require(obj['sha'] == git_id, f"wrong manifest Git ID: {name}")
        if source_root is not None:
            root = Path(source_root)
            path = root / PREFIX / name
            if not path.is_file():
                path = root / name
            raw = path.read_bytes()
            hdr = f"blob {len(raw)}\0".encode()
            require(len(raw) == obj['size'] and hashlib.sha1(hdr + raw).hexdigest() == git_id
                    and sha(raw) == digest, f"source file differs from pinned blob: {name}")
            lines[name] = raw.splitlines(keepends=True)

    fixture = (HERE / 'ref.c').read_bytes()
    matched = set()
    for item in MARKED.finditer(fixture):
        name, a, b = [s.decode('ascii') for s in item.groups()[:3]]
        key, excerpt = f'{name}:{a}-{b}', item[4]
        require(key not in matched and RANGES.get(key) == sha(excerpt), f'wrong or duplicate held excerpt: {key}')
        require(int(b) - int(a) + 1 == excerpt.count(b'\n'), f'line count: {key}')
        if source_root is not None:
            require(b''.join(lines[name][int(a) - 1:int(b)]) == excerpt, f'not a verbatim source excerpt: {key}')
        matched.add(key)
    require(matched == set(RANGES), 'missing required source ranges')
    return {
        'repository': 'MiPadLinux/android_kernel_xiaomi_mocha', 'commit': PIN,
        'tree_sha256': TREE_SHA256, 'upstream_directory': PREFIX,
        'full_sources_matched_this_run': source_root is not None,
        'source_validation': ('full Git blobs, SHA-256 and byte-identical line ranges'
                              if source_root is not None else 'held manifest and recorded SHA-256 of literal ranges only'),
        'files': {name: dict(git_blob=git_id, sha256=digest) for name, (git_id, digest) in FILES.items()},
        'compiled_range_sha256': RANGES.copy(), 'host_fixture_sha256': sha(fixture),
    }


def build(outdir, source_root=None):
    provenance = verify(source_root)
    out = Path(outdir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    so = out / 'libmocha_gpfifo_ref.so'
    cc = shlex.split(os.environ.get('CC', 'cc'))
    subprocess.run([*cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-pedantic',
                    '-UNDEBUG', '-fPIC', '-shared', str(HERE / 'ref.c'), '-o', str(so)], check=True)
    lib = C.CDLL(str(so))
    for name, args, result in (
            ('ref_entry', [U, U, U, C.POINTER(U)], None),
            ('ref_free', [U, U, U], U), ('ref_next', [U, U], U),
            ('ref_length_field', [U], U), ('ref_decode_length', [U], U), ('ref_decode_hi', [U], U),
            ('ref_observe', [U] * 8 + [C.POINTER(Observation)], C.c_int)):
        fn = getattr(lib, name)
        fn.argtypes, fn.restype = args, result
    return lib, provenance


def selftest(lib):
    # Independent capacity check: walk empty slots up to (not including) GET's predecessor.
    rings = 0
    for n in (2, 4, 8, 16, 32, 64):
        for put in range(n):
            require(lib.ref_next(n, put) == (put + 1) % n, 'put wrap')
            for get in range(n):
                available, i = 0, put
                while (i + 1) % n != get:
                    available, i = available + 1, (i + 1) % n
                require(lib.ref_free(n, get, put) == available, 'ring occupancy')
                rings += 1
    for n, get, put in ((0, 0, 0), (3, 0, 1), (2, 2, 0), (8, 0, 8)):
        require(lib.ref_free(n, get, put) == MAX_U32, 'fixture refused invalid layout')
    # Encoded value versus private source carrier; include out-of-domain controls.
    vectors = [(0, 0), (1, 0x400), (6, 0x1800), (0xffff, 0x03fffc00),
               (0x10000, 0x04000000), (0x1fffff, 0x7ffffc00), (0x200000, 0)]
    for words, field in vectors:
        require(lib.ref_length_field(words) == field, '21-bit hardware field')
        require(lib.ref_decode_length(field | 0x800003ff) == words % (1 << 21), 'field decode')
        require(lib.ref_decode_hi(field | 0x800003ff) == 0xff, 'GET high decode')
    private = [(0x08000000, 0, 6, 0x1800), (0xfffffffc, 3, 1, 0x403),
               (0, 1, 0xffff, 0x03fffc01), (0, 0xff, 1, 0x4ff),
               (3, 0x100, 0x10000, 0x100)]
    for low, high, words, word1 in private:
        # The last tuple is intentionally malformed. The Linux writer copies low
        # and high unmasked; the private u16 and wire field helpers are not validators.
        v = (U * 2)()
        lib.ref_entry(low, high, words, v)
        require(tuple(v) == (low, word1), 'private writer')

    # get, put, new get, flags, status, read/sync/publish callback counts.
    cases = [(2, 7, 2, 0, 0, (1, 1, 1)), (7, 0, 1, 0, -errno.EAGAIN, (1, 0, 0)),
             (7, 3, 6, 4, 0, (1, 1, 1)), (7, 1, 0, 0, 0, (1, 1, 1)),
             (0, 7, 0, 0, -errno.EAGAIN, (1, 0, 0)),
             (4, 1, 3, 2, -errno.EIO, (1, 1, 0)),
             (4, 1, 3, 1, -errno.ETIMEDOUT, (0, 0, 0)),
             (4, 1, 3, 8, -errno.ENOMEM, (0, 0, 0))]
    for get, put, fresh, flags, status, counts in cases:
        o = Observation()
        rc = lib.ref_observe(8, get, put, fresh, 0x12345000, 1, 6, flags, C.byref(o))
        require((rc, o.read_count, o.sync_count, o.publish_count) == (status, *counts), 'WFI return or events')
        require(o.get == (fresh if counts[0] else get) and
                o.wrap == (bool(flags & 4) ^ bool(counts[0] and fresh < get)), 'observed GET and wrap')
        if status == 0:
            new = (put + 1) % 8
            require((o.next_put, o.saved_put, o.published_put, o.seen_saved_put) == (new,) * 4,
                    'PUT saved before fake publication')
            require((o.seen_entry0, o.seen_entry1, o.entry0, o.entry1) == (0x12345000, 0x1801) * 2,
                    'ring visible to synchronous host callback')
        else:
            require((o.entry0, o.entry1, o.next_put, o.saved_put) ==
                    (0xcf000000 + put, 0xd0000000 + put, put, MAX_U32), 'failure wrote a slot or PUT')
    return dict(ring_cursor_pairs=rings, invalid_layouts=4, field_vectors=len(vectors),
                private_writer_vectors=len(private), observed_wfi_paths=len(cases))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--sources', type=Path, help='optional offline checkout or flat blob directory')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-gpfifo-ref-') as temp:
        lib, provenance = build(temp, args.sources)
        print(json.dumps(dict(provenance=provenance, checks=selftest(lib)), indent=2))


if __name__ == '__main__':
    main()
