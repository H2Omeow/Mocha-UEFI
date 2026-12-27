#!/usr/bin/python3 -B
"""Field launcher for the first start with working WLAN drivers on the card: the image of ../wifi-desk4, unchanged.

Uses ../wifi-desk4/fieldboot.py for every check and every device step (--check, or --boot with --tf-inserted,
--cold-start and --unplugged; one `fastboot boot`, never flash). Different here: the card must have been written as
../2026-12-25T152142+0800-card-wifi-1.json says, and what the test looks for.
--boot ONLY after the owner has said "可以开始本次测试" in chat for THIS test.

New on the card since the last start: mochawifi.sys (SD host) and MochaSdio.sys (function 2), without the header flag
for which Windows refused them. So this is the first time that Windows itself talks to the WLAN chip on the board.
MochaWlan.sys, the network adapter, is still the old file that Windows refuses; there is no Wi-Fi yet.

Pass, in Device Manager after about five minutes on the desktop:
  System devices:   "Mocha BCM4354 SDIO data function" is there, without a warning sign;
  and new devices WITH a warning sign, as expected: the network adapter (old file) and SDIO function 3 (no driver).
"Mocha Tegra124 onboard WLAN SDIO host" without a warning sign is not enough: Windows shows it like that even when its
slot could not be started (store_test.py). Host fine and nothing new: Windows did not enumerate the chip. Either way
shut down normally and bring the card back: logs.py --device reads what Windows wrote down.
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

CARD = TRI / '2026-12-25T152142+0800-card-wifi-1.json'
CARD_SHA = 'b74c879b5081a522f4cdff5ea418a610461966ef1c125a56b18b2de314807d73'
desk.CARD_SINCE = [(CARD, CARD_SHA)]
desk.CARD_SAYS = ('HalExtTegra2.dll and key since 2026-12-21 17:19; signed mochawifi.sys and MochaSdio.sys since '
                  '2026-12-25 15:21, not changed after that')
desk.NAME = 'ap-desk4-wifi-1-drivers'
desk.GOAL = ('Device Manager after about five minutes on the desktop: are the SDIO functions of the chip there (function 2 '
             'without a warning sign). Then a normal shutdown, so that the card\'s logs can be read. '
             'Criteria: wifi-card-1/README.md.')


def card_matches_the_signed_release():
    signed = json.loads((HERE / 'sign-receipt.json').read_text())['drivers']
    after = json.loads(CARD.read_text())['after']
    for name, driver in signed.items():
        files = [x for x in after[name].values() if isinstance(x, dict)]
        desk.need(len(files) == 2 and all(x['sha256'] == driver['sha256'] for x in files), f'{name} on the card is not the signed one')
    latest = max(p.name for p in TRI.glob('*-card-*.json'))
    desk.need(latest == CARD.name, f'the card was written again since: {latest}')


if __name__ == '__main__':
    card_matches_the_signed_release()
    desk.main(__doc__)
