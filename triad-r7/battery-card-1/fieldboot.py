#!/usr/bin/python3 -B
"""Field launcher for the first start with the battery level: the image of ../wifi-desk4, unchanged.

Uses ../keys-card-2/fieldboot.py, and through it ../wifi-desk4/fieldboot.py, for every check and every device step (--check, or --boot
with --tf-inserted, --cold-start and --unplugged; one `fastboot boot`, never flash). Different here: the card must have been
written as the receipt in THIS says, and what the test looks for.
--boot ONLY after the owner has said "可以开始本次测试" in chat for THIS test. Before anything is sent it reads this computer's
USB log (../wifi-card-2/entry_check.py) and refuses if the tablet did not come into fastboot just now, after a power-off.

It is not the only way to start this test: the same card starts from the menu in the tablet's own boot partition too, without a cable
and without this file. There is no WLAN then, everything else is the same.

New on the card since the last start: MochaTouchVhf.sys of ../battery-1. It is the driver of ../keys-2, with which all keys and their lights
worked on 2026-12-26, and the battery level. The battery should have 30 % or more: below 5 % Windows shuts down by itself.

When the desktop is there, in this order (../battery-1/README.md, section 7):
  1  wait half a minute: a battery beside the clock, and its percentage. Write the number down; Android should say about the same later
  2  charger in: "charging" within five seconds; charger out: back again. Is Wi-Fi still connected?
  3  touch, volume keys, touch keys and power as before
  4  a normal shutdown
Then Android as the recovery check, and the card back to the computer: ../battery-1/notes.py --device tells what the two chips said.
No battery beside the clock: nothing is broken, everything else goes on as before; the same way to the end, the record on the card tells why.
If the touch screen is dead: hold power for two seconds and wait half a minute. If Windows does not shut down, hold it for more than ten
seconds, and the old driver comes back with card.py restore --after-forced-off.
Stop conditions: Windows shuts down by itself, a stop screen, a restart loop, the Windows logo for more than 5 minutes, a black screen that the
power key does not end, or the case getting clearly hot: one photo, then hold power. If Android does not start, flash nothing.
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
desk = keys.desk

THIS = (TRI / '2026-12-26T234634+0800-card-battery-1.json', '8b2156015bad5b8bdc77a623d70b17ac4b1c1a510266560e2ec76fc30497fd15')
BETWEEN = [(TRI / '2026-12-26T144452+0800-card-gpu-1.json', '63a2963287b4b9b42bf077785425d9353c0b2097af369d19cbf4a3bfb453a137')]
desk.CARD_SINCE = [*keys.CARDS, *BETWEEN, *([THIS] if THIS else [])]
desk.CARD_SAYS = ('HalExtTegra2.dll and key since 2026-12-21 17:19; signed WLAN drivers: host of wifi-start-fix-2, the other two of wifi-connect-2; '
                  'the graphics driver of gpu-card-1; signed MochaTouchVhf.sys of battery-1, not changed after that')
desk.NAME = 'ap-desk4-wifi-1-battery-1'
desk.GOAL = ('A battery and its percentage beside the clock within half a minute; charger in and out is seen within five seconds; WLAN stays '
             'connected without the charger; touch, keys and lights as before. Criteria: battery-1/README.md, section 7.')


def card_matches_the_signed_releases():
    desk.need(THIS, 'the card has not been written yet, or its receipt is not filled in here (THIS)')
    written = json.loads(THIS[0].read_text())
    signed = lambda folder: json.loads((TRI / folder / 'sign-receipt.json').read_text())['drivers']
    rows = [('MochaTouchVhf.sys', signed('battery-card-1')['MochaTouchVhf.sys']['sha256'], written['after']['MochaTouchVhf.sys'])]
    rows += [(n, signed(folder)[n]['sha256'], written['not_written'][n]) for n, folder in keys.WLAN.items()]
    for name, sha, state in rows:
        files = [x for x in state.values() if isinstance(x, dict)]
        desk.need(len(files) == 2 and all(x['sha256'] == sha for x in files), f'{name} on the card is not the signed one')
    desk.need(written['battc_sys']['sha256'] == json.loads((TRI / 'battery-1/checks.json').read_text())['battc_sys_sha256'], 'battc.sys on the card is another one')
    latest = max(p.name for p in TRI.glob('2*-card-*.json'))
    desk.need(latest == THIS[0].name, f'the card was written again since: {latest}')


if __name__ == '__main__':
    card_matches_the_signed_releases()
    desk.main(__doc__)
