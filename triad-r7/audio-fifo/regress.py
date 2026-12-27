#!/usr/bin/python3 -B
"""Run every check of the previous link (triad-r7/audio-start/check.py, unchanged) on this link. Host only."""
import importlib.util
import json
import struct
import sys
from hashlib import sha256
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = 'triad-r7/audio-start/check.py'
BASE_PIN = 'c456cddd2b21dbf8f79a8e4be239b029d26328443dc6661d2f027235a7045a03'
NEW = ('audio-fifo-1', '6cfcef1d564fbfb2ca5ccbaf877cbd94ce5b58cda2ff1a3528d49ebd2a021d34')


def load():
    path = ROOT / BASE
    if sha256(path.read_bytes()).hexdigest() != BASE_PIN:
        raise ValueError('unexpected ' + BASE)
    spec = importlib.util.spec_from_file_location('start_check', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def adapt(mod):
    """The record grew by three words and is called MDG8; everything before them is unchanged."""
    inner, short = mod.decode, mod.RECORD_BYTES
    long = short + 12

    def decode(raw, d1=None):
        if len(raw) != long or raw[:4] not in (b'MDG8', b'MDG7'):   # the previous check builds its own MDG7 header
            raise ValueError('not an eighth-version MochaAud diagnostic record')
        mod.RECORD_BYTES = short
        try:
            out = inner(b'MDG7' + raw[4:short], d1)
        finally:
            mod.RECORD_BYTES = long
        out['buffer'] = dict(zip(('bytes_asked_for', 'notifications', 'bytes_given'), struct.unpack('<3I', raw[short:])))
        return out

    mod.decode, mod.RECORD_BYTES, mod.NEW = decode, long, NEW
    return mod


if __name__ == '__main__':
    result = adapt(load()).run()
    print(json.dumps(dict(record_bytes=552, sha256_of_result=sha256(json.dumps(result, sort_keys=True).encode()).hexdigest(),
                          groups=sorted(result), start=result['stream_start']['new']), indent=1))
