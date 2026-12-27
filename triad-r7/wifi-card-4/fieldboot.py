#!/usr/bin/python3 -B
"""Field launcher for the first start with WLAN drivers that leave the chip running: the image of ../wifi-desk4, unchanged.

Uses ../wifi-desk4/fieldboot.py for every check and every device step (--check, or --boot with --tf-inserted,
--cold-start and --unplugged; one `fastboot boot`, never flash). Different here: the card must have been written as
../2026-12-26T102924+0800-card-wifi-4.json says, and what the test looks for.
--boot ONLY after the owner has said "可以开始本次测试" in chat for THIS test. Before anything is sent it reads this computer's
USB log (../wifi-card-2/entry_check.py) and refuses if the tablet did not come into fastboot just now, after a power-off.

New on the card since the last start with WLAN: MochaSdio.sys (function 2) and MochaWlan.sys (function 1), both from
../wifi-connect-2. mochawifi.sys (SD host) is the one of ../wifi-card-2. The two new files have not run in any Windows before:
the owner has decided to try them here and not in QEMU. On 2026-12-26 00:58 the list was empty, because the drivers before these
stopped the chip for a routine reset and it did not come back.

About three minutes after the desktop is there, in this order (../wifi-connect-2/README.md, section 6):
  1  the network list shows networks of the neighbourhood, and still does after some minutes. If it is empty: one photo, a normal
     shutdown, the card back to the computer; switching Wi-Fi off and on again and again tells nothing more
  2  connect to the owner's network. Pass: "Connected", and a page opens (or: ipconfig shows an address of the router, ping
     to the router is answered). If not: a photo, then a phone's hotspot. If the hotspot works and the router does not, what
     is left is the router's mixed mode (TKIP for broadcasts)
  3  Wi-Fi off, wait 10 s, on again. Pass: within a minute the list is back and Windows has connected again by itself
  4  a normal shutdown from the start menu while connected. Pass: no stop screen
Then Android as the recovery check, and the card back to the computer: ../wifi-connect-2/trail.py --device tells every request of
Windows, every answer of the driver and every event of the chip.
Stop conditions: a stop screen, a restart loop, the Windows logo for more than 5 minutes, a black screen, or the case getting
clearly hot: one photo, then hold power. The old files come back with card.py restore. If Android does not start, flash nothing.
"""
import importlib.util
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRI = HERE.parent
spec = importlib.util.spec_from_file_location('mocha_wifi_desk4_fieldboot', TRI / 'wifi-desk4/fieldboot.py')
desk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desk)
spec = importlib.util.spec_from_file_location('mocha_entry_check', TRI / 'wifi-card-2/entry_check.py')
entry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)
send = desk.boot

CARDS = [(TRI / '2026-12-25T152142+0800-card-wifi-1.json', 'b74c879b5081a522f4cdff5ea418a610461966ef1c125a56b18b2de314807d73'),
         (TRI / '2026-12-25T203901+0800-card-wifi-2.json', '877894c45cf7bb77e47789e1a6c1c060852590adfcb763231d2410e80fcf2a7f'),
         (TRI / '2026-12-26T004748+0800-card-wifi-3.json', '301b18e0fa9ca71e5d06792083ebb18035e5b2d1362b53365efc4093521cfeb5'),
         (TRI / '2026-12-26T102924+0800-card-wifi-4.json', 'ea831993366fcef40afde26f633757678d530a5b3de0239aa6dfa06828c007b2')]
desk.CARD_SINCE = CARDS
desk.CARD_SAYS = ('HalExtTegra2.dll and key since 2026-12-21 17:19; signed mochawifi.sys of wifi-start-fix-2 since 2026-12-25 20:39; signed '
                  'MochaSdio.sys and MochaWlan.sys of wifi-connect-2 since 2026-12-26 10:29, not changed after that')
desk.NAME = 'ap-desk4-wifi-1-drivers-4'
desk.GOAL = ('The network list is not empty. Connect to the owner\'s network and open a page. Then Wi-Fi off, 10 s, on again: the list comes back and '
             'Windows connects by itself. Then a normal shutdown while connected. Criteria: wifi-connect-2/README.md, section 6.')


def card_matches_the_signed_releases():
    card = CARDS[-1][0]
    written = json.loads(card.read_text())
    want = {n: d['sha256'] for n, d in json.loads((HERE / 'sign-receipt.json').read_text())['drivers'].items()}
    host = json.loads((TRI / 'wifi-card-2/sign-receipt.json').read_text())['drivers']['mochawifi.sys']['sha256']
    desk.need(set(want) == {'MochaSdio.sys', 'MochaWlan.sys'}, 'the release has other drivers')
    for name, sha, state in [(n, h, written['after'][n]) for n, h in want.items()] + [('mochawifi.sys', host, written['not_written']['mochawifi.sys'])]:
        files = [x for x in state.values() if isinstance(x, dict)]
        desk.need(len(files) == 2 and all(x['sha256'] == sha for x in files), f'{name} on the card is not the signed one')
    latest = max(p.name for p in TRI.glob('*-card-*.json'))
    desk.need(latest == card.name, f'the card was written again since: {latest}')


def boot(image):
    """In place of desk.boot: first the USB log, then the same steps as always."""
    entry.need_a_fresh_start()
    send(image)


desk.boot = boot

if __name__ == '__main__':
    card_matches_the_signed_releases()
    desk.main(__doc__)
