#!/usr/bin/python3 -B
"""All host checks of this link, run side by side: every check of the previous link (regress.py) and which half of the
buffer Windows writes (engine.py). Signs, installs and boots nothing."""
import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import engine
import regress


def previous():
    return regress.adapt(regress.load()).run()


def ring():
    """The new words of the record hold the last buffer handed out, also after a state change cleared the rest."""
    import struct
    mod = regress.adapt(regress.load())
    d1 = mod.load_d1()
    boot = d1.helper('triad-r7/audio-boot-start/check.py')
    life, h, _ = engine.driver(d1, boot, *regress.NEW)
    found = [line.split()[1:3] for line in h.symbols_text.splitlines() if ' MochaDiag ' in line]
    engine.need(len(found) == 1, 'map: MochaDiag')
    words = struct.unpack('<3I', h.u.mem_read(int(found[0][1], 16) + mod.RECORD_BYTES - 12, 12))
    engine.need(words == (engine.RING, 2, engine.RING), 'buffer words %r' % (words,))
    return dict(zip(('bytes_asked_for', 'notifications', 'bytes_given'), words))


def run():
    with ProcessPoolExecutor(3) as pool:
        a, b, c = pool.submit(previous), pool.submit(engine.run), pool.submit(ring)
        return dict(link=dict(directory='build/windows-triad-r7/' + regress.NEW[0], sys_sha256=regress.NEW[1], signed=False),
                    patch={'fifo.patch': sha256((HERE / 'fifo.patch').read_bytes()).hexdigest()},
                    which_half_windows_writes=b.result(), buffer_words_of_the_record=c.result(), checks_of_the_previous_link=a.result(),
                    limits='Host only. Driver and Windows routines run as ARM code; the DMA counter, a TX FIFO holding 59 '
                           'words while playing and the wake-up times are modelled. How late the audio engine really wakes on '
                           'the tablet was not measured. Not loaded by Windows, no sound heard.')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = cli.parse_args()
    text = (json.dumps(run(), indent=2, sort_keys=True) + '\n').encode('ascii')
    receipt = HERE / 'receipt.json'
    if args.verify:
        if receipt.read_bytes() != text:
            raise ValueError('fresh result differs from receipt.json')
        print('verify OK:', sha256(text).hexdigest())
    else:
        receipt.write_bytes(text)
        print('wrote receipt.json:', sha256(text).hexdigest())
