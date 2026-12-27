#!/usr/bin/python3 -B
"""Field launcher for the first start with the graphics driver on the card: the image of ../wifi-desk4, unchanged.

Uses ../keys-card-2/fieldboot.py, and through it ../wifi-desk4/fieldboot.py, for every check and every device step (--check, or --boot
with --tf-inserted, --cold-start and --unplugged; one `fastboot boot`, never flash). Different here: the card must have been
written as the receipt in THIS says, and what the test looks for.
--boot ONLY after the owner has said "可以开始本次测试" in chat for THIS test. Before anything is sent it reads this computer's
USB log (../wifi-card-2/entry_check.py) and refuses if the tablet did not come into fastboot just now, after a power-off.

It is not the only way to start this test: the firmware in the tablet's own boot partition has the same graphics node, so
Windows can be started from the tablet's menu as well, without a cable and without this file. There is no WLAN then.

New on the card since the last start: MochaTouchVhf.sys of ../keys-2 (its test is still open, ../keys-2/README.md, section 5), and
the graphics driver of ../gpu-windows-driver, switched off. Until somebody runs the test Windows does not even load it.

When the desktop is there, in this order:
  1  the keys and their lights, as in ../keys-2/README.md, section 5, but for the last step, the shutdown
  2  This PC, drive C, folder MochaGpu, GPU-TEST: two taps. It switches the device on and tests it, waits 40 seconds, and tests it again. The window
     turns green (ALL GOOD) or red (NOT ALL GOOD): a photo of it
  3  touch, windows, keys for a minute more: everything as before
  4  a normal shutdown
Then Android as the recovery check, and the card back to the computer: card.py results, and ../keys-2/notes.py for the keys.
From then on the device is switched on, and the driver starts with Windows.
If the picture stands still for more than a minute: hold power for more than ten seconds and start Windows again. The driver finds
its latch (mochagpu.dat) and leaves the hardware alone, so the desktop comes; then shut down normally.
Stop conditions: a stop screen, a restart loop, the Windows logo for more than 5 minutes, a black screen that the power key does not
end, or the case getting clearly hot: one photo, then hold power. If Android does not start, flash nothing.
"""
import importlib.util
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRI = HERE.parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


keys = load('mocha_keys_card_2_fieldboot', TRI / 'keys-card-2/fieldboot.py')
desk, need = keys.desk, keys.desk.need

THIS = (TRI / '2026-12-26T144452+0800-card-gpu-1.json', '63a2963287b4b9b42bf077785425d9353c0b2097af369d19cbf4a3bfb453a137')
desk.CARD_SINCE = [*keys.CARDS, THIS]
desk.CARD_SAYS += '; signed mochagpu.sys of gpu-windows-driver, its device switched off, not changed after that'
desk.NAME = 'ap-desk4-wifi-1-gpu-1'
desk.GOAL = ('First the keys and lights of keys-2. Then C:\\MochaGpu\\GPU-TEST: the graphics unit is switched on and tested twice, 40 s apart; '
             'the window turns green (ALL GOOD) or red. The desktop, touch, keys and WLAN as before. Criteria: gpu-windows-driver/README.md, section 8.')


def card_matches_the_signed_releases():
    signed = lambda folder: json.loads((TRI / folder / 'sign-receipt.json').read_text())['drivers']
    earlier = json.loads(keys.THIS[0].read_text())
    rows = [('MochaTouchVhf.sys', signed('keys-card-2')['MochaTouchVhf.sys']['sha256'], earlier['after']['MochaTouchVhf.sys'])]
    rows += [(n, signed(folder)[n]['sha256'], earlier['not_written'][n]) for n, folder in keys.WLAN.items()]
    for name, sha, state in rows:
        files = [x for x in state.values() if isinstance(x, dict)]
        need(len(files) == 2 and all(x['sha256'] == sha for x in files), f'{name} on the card is not the signed one')
    written = json.loads(THIS[0].read_text())
    release = json.loads((TRI / 'gpu-windows-driver/receipt.json').read_text())
    on_card = {p.rsplit('/', 1)[1]: x and x['sha256'] for p, x in written['files'].items()}
    need(on_card['mochagpu.sys'] == signed('gpu-card-1')['mochagpu.sys']['sha256'] and
         on_card['NETB_img.bin'] == release['firmware_not_included']['sha256'] and
         on_card['gputest.exe'] == release['files']['gputest.exe']['sha256'] and
         on_card['GPU-TEST.cmd'] == desk.sha(HERE / 'GPU-TEST.cmd') and all(on_card.values()), 'the graphics files on the card are not the checked ones')
    need(all(s['service'] and s['config_flags'] == 1 for k, s in written['registry'].items() if k != 'control_sets'),
         'the graphics device on the card is not entered, or not switched off')
    latest = max(p.name for p in TRI.glob('2*-card-*.json'))
    need(latest == THIS[0].name, f'the card was written again since: {latest}')


if __name__ == '__main__':
    card_matches_the_signed_releases()
    desk.main(__doc__)
