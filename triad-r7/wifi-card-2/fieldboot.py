#!/usr/bin/python3 -B
"""Field launcher for a start with all three repaired WLAN drivers on the card: the image of ../wifi-desk4, unchanged.

Uses ../wifi-desk4/fieldboot.py for every check and every device step (--check, or --boot with --tf-inserted,
--cold-start and --unplugged; one `fastboot boot`, never flash). Different here: the card must have been written as
../2026-12-25T203901+0800-card-wifi-2.json says, and what the test looks for.
--boot ONLY after the owner has said "可以开始本次测试" in chat for THIS test. Before anything is sent it reads this computer's
USB log (entry_check.py) and refuses if the tablet did not come into fastboot just now: the start of 2026-12-25 21:08 stopped
before Windows, because the tablet had been in fastboot for two and a half hours (README.md, section 6).

New on the card since the last start: mochawifi.sys (SD host), MochaSdio.sys (function 2) and MochaWlan.sys (function 1, the
network adapter), all three from ../wifi-start-fix. So this is the first time that the chip gets its firmware from Windows.

Pass, about three minutes after the desktop is there:
  the network list (the network symbol at the right end of the taskbar) shows networks of the neighbourhood.
Also wanted, whether it passes or not: Device Manager. "Mocha BCM4354 SDIO data function" (System devices) without a warning
sign. "Mocha BCM4354 SDIO wireless station" (Network adapters) without a warning sign says little: Windows shows it like that
even when the chip did not start. The three SDIO devices gone altogether: function 2 failed to start, the chip was found.
Empty list, or the radio shown as off: `netsh wlan show interfaces` (Radio status has to be Hardware On, Software On) and
`netsh wlan show networks` in a command window say whether the service runs and whether anything was found.
Do not connect in this test. Then a normal shutdown and the card back to the computer: ../wifi-card-1/logs.py --device reads
how far function 1 came (step 16 is the end).
Stop conditions: a stop screen, a restart loop, the Windows logo for more than 5 minutes, a black screen, or the case
getting clearly hot: one photo, then hold power. The old files come back with card.py restore. Afterwards a normal
start as the recovery check (menu, then Android); if it does not start, flash nothing.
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
spec = importlib.util.spec_from_file_location('mocha_entry_check', HERE / 'entry_check.py')
entry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)
send = desk.boot

CARDS = [(TRI / '2026-12-25T152142+0800-card-wifi-1.json', 'b74c879b5081a522f4cdff5ea418a610461966ef1c125a56b18b2de314807d73'),
         (TRI / '2026-12-25T203901+0800-card-wifi-2.json', '877894c45cf7bb77e47789e1a6c1c060852590adfcb763231d2410e80fcf2a7f')]
desk.CARD_SINCE = CARDS
desk.CARD_SAYS = ('HalExtTegra2.dll and key since 2026-12-21 17:19; signed mochawifi.sys, MochaSdio.sys and MochaWlan.sys of wifi-start-fix-2 since '
                  '2026-12-25 20:39, not changed after that')
desk.NAME = 'ap-desk4-wifi-1-drivers-2'
desk.GOAL = ('The network list about three minutes after the desktop: are there networks of the neighbourhood. Device Manager: function 2 without a warning '
             'sign. No connecting. Then a normal shutdown, so that the card\'s logs can be read. Criteria: wifi-card-2/README.md.')


def card_matches_the_signed_release():
    signed = json.loads((HERE / 'sign-receipt.json').read_text())['drivers']
    card = CARDS[-1][0]
    after = json.loads(card.read_text())['after']
    for name, driver in signed.items():
        files = [x for x in after[name].values() if isinstance(x, dict)]
        desk.need(len(files) == 2 and all(x['sha256'] == driver['sha256'] for x in files), f'{name} on the card is not the signed one')
    latest = max(p.name for p in TRI.glob('*-card-*.json'))
    desk.need(latest == card.name, f'the card was written again since: {latest}')


def boot(image):
    """In place of desk.boot: first the USB log, then the same steps as always."""
    entry.need_a_fresh_start()
    send(image)


desk.boot = boot

if __name__ == '__main__':
    card_matches_the_signed_release()
    desk.main(__doc__)
