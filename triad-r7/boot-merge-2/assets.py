#!/usr/bin/python3 -B
"""Pictures, layout and host model of the menu in menu.c: ../boot-merge/assets.py, loaded unchanged, with the next
version number and one more line, for a Windows that has restarted again and again.

  assets.py --png DIR    write the model screens that differ as PNG files into DIR (must exist)

Host only.
"""
import hashlib, importlib.util, sys
from pathlib import Path

sys.dont_write_bytecode = True
BASE = Path(__file__).resolve().parent.parent / 'boot-merge/assets.py'
BASE_SHA = '0259a77c5445aceab5ca390018c37a75f5701402910f0e109ad7848021fa7f9f'
VERSION = 7
QUICK_TEXT = 'Windows 连续 3 次刚启动就重启，没有再自动启动'        # build.py compares the number with its limit

if hashlib.sha256(BASE.read_bytes()).hexdigest() != BASE_SHA:
    raise SystemExit(f'FAIL: pinned file changed: {BASE}')
_spec = importlib.util.spec_from_file_location('mocha_merge_assets_base', BASE)
prev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(prev)
prev.VERSION = VERSION

W, H, L, COUNT, IDLE, FAILED, Model = prev.W, prev.H, prev.L, prev.COUNT, prev.IDLE, prev.FAILED, prev.Model
font_hashes, pack = prev.font_hashes, prev.pack


def sprites():
    out = prev.sprites()
    line = prev.base.text(QUICK_TEXT, 52).point(lambda p: (p * 15 + 127) // 255)
    if line.width > W - 2 * 40 or line.height > L['MSG_H']:
        raise ValueError(f'a message does not fit its line: {line.size}')
    out['MSG_QUICK'] = line
    return out


def header(spr=None):
    return prev.header(spr or sprites())


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--png':
        out, spr = Path(sys.argv[2]), sprites()
        Model(spr).screen(0, 5, msg='MSG_QUICK').save(out / 'model-quick.png')
        Model(spr).screen(0, 5, msg='MSG_OFFFAIL').save(out / 'model-off-failed.png')
        print('header bytes', len(header(spr)))
    else:
        raise SystemExit(__doc__)
