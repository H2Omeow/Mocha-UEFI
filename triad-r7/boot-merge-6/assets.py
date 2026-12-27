#!/usr/bin/python3 -B
"""Pictures, layout and host model of the menu: ../boot-merge-2/assets.py, loaded unchanged, with the number of this version.

  assets.py --png DIR    write the first screen of the model as a PNG file into DIR (must exist)

Host only.
"""
import hashlib, importlib.util, sys
from pathlib import Path

sys.dont_write_bytecode = True
BASE = Path(__file__).resolve().parent.parent / 'boot-merge-2/assets.py'
BASE_SHA = 'bbbc5931757a1747065b9709c1c85dc2bee8fddd32e12a33d84df0e9b87e0e48'
VERSION = 11

if hashlib.sha256(BASE.read_bytes()).hexdigest() != BASE_SHA:
    raise SystemExit(f'FAIL: pinned file changed: {BASE}')
_spec = importlib.util.spec_from_file_location('mocha_merge_assets_2', BASE)
two = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(two)
two.VERSION = two.prev.VERSION = VERSION         # the second one is the one that is drawn

W, H, L, COUNT, IDLE, FAILED, Model, QUICK_TEXT = two.W, two.H, two.L, two.COUNT, two.IDLE, two.FAILED, two.Model, two.QUICK_TEXT
font_hashes, pack, sprites, header = two.font_hashes, two.pack, two.sprites, two.header


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--png':
        Model(sprites()).screen(0, 5).save(Path(sys.argv[2]) / 'model-first.png')
    else:
        raise SystemExit(__doc__)
