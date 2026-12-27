"""Read only the named ARMNT members of the hash-pinned Mocha field RAM WIM."""
import hashlib
import json
from pathlib import Path
import runpy
import sys
import tempfile

import pefile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RELEASE = ROOT / 'build/windows-triad-r7/ram-passive-audio-state-origin-1'
IMAGE = RELEASE / 'mocha-triad-passive-audio-state-origin-1.img'
PHOTO = HERE.parent / '2026-12-05-passive-state-origin-screen.json'
MEDIA = runpy.run_path(str(ROOT / 'windows-desktop/touch-pe/media.py'))
IMG_SHA = '3eefe8e6a428d170bb2ad2c4df307fd993be7b22662f1fd1c31b03f42930970b'
WIM_SHA = 'c2e1b28d067d9f5e04259a5951035bbaeed9c6c21790d06a4a5c9769ec4aa07e'
RECEIPT_SHA = '8b16167849843a9bebe10ad3b4e2d5e4d0bf17b8713361dfb0a7e594b0e1f00f'
PINS = {
    'mochacompute.exe': '39af2b1162b5c6f3e272338210de8d7ec304b55402118152b9f29d5b9b057a4d',
    'kernel32.dll': '3198a4f12e31884271a617bfa1a7a8475b068dc6f5fa96e6b9f771c1def789f8',
    'kernelbase.dll': '589f5f16db4158485ac7569b5786ab27f7df2d5c5b85c1234c077760e7e0814b',
    'ntdll.dll': 'ee643e57276488af242de4f88a5f0098f0d2ed92f27319a493af249ca912f64b',
    'ntoskrnl.exe': '4d543dcdce34d2dbc110e7d9e3c579d19574b2c68bdc75a205df3c9e0f8756d1',
    'apisetschema.dll': 'dba90812ba9ab95b8f3f5dcf051f61626d95a786bf99e1b56b8f1487df840f01',
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def selected(wim, names):
    entries = [p for p in MEDIA['run']('wimlib-imagex', 'dir', wim, 1).stdout.decode().splitlines() if p.startswith('/')]
    folded = {p.casefold(): p for p in entries}
    require(len(folded) == len(entries), 'ambiguous WIM member')
    result = {}
    for name in names:
        prefix = '/mochatriad/' if name == 'mochacompute.exe' else '/windows/system32/'
        raw = MEDIA['wim_file'](wim, folded[prefix + name])
        require(hashlib.sha256(raw).hexdigest() == PINS[name], 'provider hash changed: ' + name)
        pe = pefile.PE(data=raw, fast_load=True)
        require((pe.FILE_HEADER.Machine, pe.OPTIONAL_HEADER.Magic) == (0x1c4, 0x10b), 'not ARMNT PE32: ' + name)
        pe.parse_data_directories(directories=[0, 1])
        result[name] = pe
    return result


def field():
    meta = RELEASE / 'verification.json'
    require(MEDIA['sha'](meta) == RECEIPT_SHA, 'wrong RAM build receipt')
    receipt = json.loads(meta.read_bytes())
    require(receipt['sha256'] == MEDIA['sha'](IMAGE) == IMG_SHA and receipt['wim_sha256'] == WIM_SHA,
            'wrong RAM image or WIM pin')
    with tempfile.TemporaryDirectory(prefix='mocha-native-id-') as tmp:
        wim = Path(tmp) / 'verified.wim'
        MEDIA['copy_wim'](MEDIA['fat_volume'](IMAGE, receipt['layout']['disk_offset']), wim)
        require(MEDIA['sha'](wim) == WIM_SHA and MEDIA['wim_index'](wim) == receipt['wim_index'],
                'WIM readback or ARM 15035 boot index changed')
        return selected(wim, PINS)
