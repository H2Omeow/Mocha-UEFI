#!/usr/bin/python3 -B
"""Field launcher for the first start with the keys: the image of ../wifi-desk4, unchanged.

Uses ../wifi-desk4/fieldboot.py for every check and every device step (--check, or --boot with --tf-inserted,
--cold-start and --unplugged; one `fastboot boot`, never flash). Different here: the card must have been written as the receipt in
CARDS says, and what the test looks for.
--boot ONLY after the owner has said "可以开始本次测试" in chat for THIS test. Before anything is sent it reads this computer's
USB log (../wifi-card-2/entry_check.py) and refuses if the tablet did not come into fastboot just now, after a power-off.

New on the card since the last start: MochaTouchVhf.sys of ../keys-1. The WLAN drivers are those of the start of 2026-12-26 10:35.
The file has not run in any Windows before.

When the desktop is there, in this order (../keys-1/README.md, section 7):
  1  the touch screen works as before
  2  volume up and down: the bar appears and the number changes
  3  Home: start menu; Menu: task view; Back: in Settings, one page back
  4  a text field: does the on-screen keyboard still appear as before
  5  power, short: the screen goes dark at once, touches do nothing; again: it is lit and touches work
  6  last of all, hold power for two seconds: Windows shuts down normally
Then Android as the recovery check, and the card back to the computer: ../keys-1/notes.py --device tells the touch chip and the keys.
If the touch screen is dead: hold power for two seconds and wait half a minute. If Windows does not shut down, hold it for more than ten
seconds, and the old driver comes back with card.py restore --after-forced-off.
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


desk = load('mocha_wifi_desk4_fieldboot', TRI / 'wifi-desk4/fieldboot.py')
entry = load('mocha_entry_check', TRI / 'wifi-card-2/entry_check.py')
send = desk.boot

THIS = (TRI / '2026-12-26T121644+0800-card-keys-1.json', '7bbcf464c50f64995ba9f92b5648dab1c397ee8d33e32978c941598cb381155d')
CARDS = [(TRI / '2026-12-25T152142+0800-card-wifi-1.json', 'b74c879b5081a522f4cdff5ea418a610461966ef1c125a56b18b2de314807d73'),
         (TRI / '2026-12-25T203901+0800-card-wifi-2.json', '877894c45cf7bb77e47789e1a6c1c060852590adfcb763231d2410e80fcf2a7f'),
         (TRI / '2026-12-26T004748+0800-card-wifi-3.json', '301b18e0fa9ca71e5d06792083ebb18035e5b2d1362b53365efc4093521cfeb5'),
         (TRI / '2026-12-26T102924+0800-card-wifi-4.json', 'ea831993366fcef40afde26f633757678d530a5b3de0239aa6dfa06828c007b2'),
         THIS]
WLAN = {'mochawifi.sys': 'wifi-card-2', 'MochaSdio.sys': 'wifi-card-4', 'MochaWlan.sys': 'wifi-card-4'}
desk.CARD_SINCE = CARDS
desk.CARD_SAYS = ('HalExtTegra2.dll and key since 2026-12-21 17:19; signed WLAN drivers: host of wifi-start-fix-2, the other two of wifi-connect-2; '
                  'signed MochaTouchVhf.sys of keys-1 since 2026-12-26 12:16, not changed after that')
desk.NAME = 'ap-desk4-wifi-1-keys-1'
desk.GOAL = ('The touch screen as before. Volume keys, Home, Menu and Back do their work in Windows. Power, short: the light goes off and comes back. '
             'Power for two seconds: a normal shutdown. Criteria: keys-1/README.md, section 7.')


def card_matches_the_signed_releases():
    written = json.loads(THIS[0].read_text())
    signed = lambda folder: json.loads((TRI / folder / 'sign-receipt.json').read_text())['drivers']
    rows = [('MochaTouchVhf.sys', signed('keys-card-1')['MochaTouchVhf.sys']['sha256'], written['after']['MochaTouchVhf.sys'])]
    rows += [(n, signed(folder)[n]['sha256'], written['not_written'][n]) for n, folder in WLAN.items()]
    for name, sha, state in rows:
        files = [x for x in state.values() if isinstance(x, dict)]
        desk.need(len(files) == 2 and all(x['sha256'] == sha for x in files), f'{name} on the card is not the signed one')
    latest = max(p.name for p in TRI.glob('2*-card-*.json'))
    desk.need(latest == THIS[0].name, f'the card was written again since: {latest}')


def boot(image):
    """In place of desk.boot: first the USB log, then the same steps as always."""
    entry.need_a_fresh_start()
    send(image)


desk.boot = boot

if __name__ == '__main__':
    card_matches_the_signed_releases()
    desk.main(__doc__)
