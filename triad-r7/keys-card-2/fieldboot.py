#!/usr/bin/python3 -B
"""Field launcher for the first start with the lights of the touch keys: the image of ../wifi-desk4, unchanged.

Uses ../wifi-desk4/fieldboot.py for every check and every device step (--check, or --boot with --tf-inserted,
--cold-start and --unplugged; one `fastboot boot`, never flash). Different here: the card must have been written as the receipt in
CARDS says, and what the test looks for.
--boot ONLY after the owner has said "可以开始本次测试" in chat for THIS test. Before anything is sent it reads this computer's
USB log (../wifi-card-2/entry_check.py) and refuses if the tablet did not come into fastboot just now, after a power-off.

New on the card since the last start: MochaTouchVhf.sys of ../keys-2. It is the driver of ../keys-1, with which the volume keys and the
touch keys worked on 2026-12-26, and the lights of the touch keys. The WLAN drivers are those of the start of 2026-12-26 10:35.

When the desktop is there, in this order (../keys-2/README.md):
  1  touch the screen: the three keys below it light up, and go out about five seconds after the last touch
  2  touch screen, volume keys and touch keys as before
  3  power, short: the screen and the lights of the keys go dark at once, touches do nothing; again: both are back and touches work
  4  leave it alone for a minute: Windows switches its display off and the light goes with it; one press on power brings both back
  5  last of all, hold power for two seconds and let go at once: Windows shuts down normally
Then Android as the recovery check, and the card back to the computer: ../keys-2/notes.py --device tells the touch chip, the keys and the lights.
If the touch screen is dead: hold power for two seconds and wait half a minute. If Windows does not shut down, hold it for more than ten
seconds, and the old driver comes back with card.py restore --after-forced-off.
Stop conditions: a stop screen, a restart loop, the Windows logo for more than 5 minutes, a black screen that the power key does not
end, or the case getting clearly hot: one photo, then hold power. If Android does not start, flash nothing.
"""
import importlib.util
import json
from pathlib import Path
import re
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

THIS = (TRI / '2026-12-26T134942+0800-card-keys-2.json', '2d9676538f536c781a1090cc372eb35cea6c7d4591c11d12600ce083775e1bce')
CARDS = [(TRI / '2026-12-25T152142+0800-card-wifi-1.json', 'b74c879b5081a522f4cdff5ea418a610461966ef1c125a56b18b2de314807d73'),
         (TRI / '2026-12-25T203901+0800-card-wifi-2.json', '877894c45cf7bb77e47789e1a6c1c060852590adfcb763231d2410e80fcf2a7f'),
         (TRI / '2026-12-26T004748+0800-card-wifi-3.json', '301b18e0fa9ca71e5d06792083ebb18035e5b2d1362b53365efc4093521cfeb5'),
         (TRI / '2026-12-26T102924+0800-card-wifi-4.json', 'ea831993366fcef40afde26f633757678d530a5b3de0239aa6dfa06828c007b2'),
         (TRI / '2026-12-26T121644+0800-card-keys-1.json', '7bbcf464c50f64995ba9f92b5648dab1c397ee8d33e32978c941598cb381155d')]
CARDS += [THIS] if THIS else []
WLAN = {'mochawifi.sys': 'wifi-card-2', 'MochaSdio.sys': 'wifi-card-4', 'MochaWlan.sys': 'wifi-card-4'}
desk.CARD_SINCE = CARDS
desk.CARD_SAYS = ('HalExtTegra2.dll and key since 2026-12-21 17:19; signed WLAN drivers: host of wifi-start-fix-2, the other two of wifi-connect-2; '
                  'signed MochaTouchVhf.sys of keys-2, not changed after that')
desk.NAME = 'ap-desk4-wifi-1-keys-2'
desk.GOAL = ('The lights of the three touch keys come on with a touch and go out five seconds after the last one. Touch screen, volume keys and touch keys as before. '
             'Power, short: screen and key lights go off and come back. Power for two seconds: a normal shutdown. Criteria: keys-2/README.md.')


def card_matches_the_signed_releases():
    desk.need(THIS, 'the card has not been written yet, or its receipt is not filled in here (THIS)')
    written = json.loads(THIS[0].read_text())
    signed = lambda folder: json.loads((TRI / folder / 'sign-receipt.json').read_text())['drivers']
    rows = [('MochaTouchVhf.sys', signed('keys-card-2')['MochaTouchVhf.sys']['sha256'], written['after']['MochaTouchVhf.sys'])]
    rows += [(n, signed(folder)[n]['sha256'], written['not_written'][n]) for n, folder in WLAN.items()]
    for name, sha, state in rows:
        files = [x for x in state.values() if isinstance(x, dict)]
        desk.need(len(files) == 2 and all(x['sha256'] == sha for x in files), f'{name} on the card is not the signed one')
    latest = max(p.name for p in TRI.glob('2*-card-*.json'))
    desk.need(latest == THIS[0].name, f'the card was written again since: {latest}')


AGAIN = """
请从头再做一次:
  1  拔掉线
  2  按住电源键 10 秒以上，直到屏幕全黑，松手
  3  数到 30，这期间不碰平板、不插线
  4  按住音量减和电源，进 fastboot
  5  看到 fastboot 画面以后再插线，然后把同一条命令再运行一次"""


def in_chinese(reason):
    seconds = re.search(r'for only (\d+) s', reason)
    if seconds: return f'线只断开了 {seconds[1]} 秒，至少要 {entry.AWAY} 秒，这么短来不及真正关机'
    return next((c for e, c in (('no tablet in fastboot', '电脑上没有看到进了 fastboot 的平板'), ('no power-off since then', '平板进 fastboot 已经超过 15 分钟'),
                                ('still in the computer', 'TF 卡还插在电脑上'), ('not put in while the tablet was off', 'TF 卡是在平板进了 fastboot 以后才从电脑拔下的')) if e in reason), reason)


def boot(image):
    """In place of desk.boot: first the USB log, then the same steps as always. What it says is for the owner, who may run this alone."""
    against, seen = entry.ask()
    print('\n'.join('  ' + x for x in seen))
    if against:
        raise SystemExit('没有发送，平板什么都没收到。原因: ' + '；'.join(in_chinese(x) for x in against) + AGAIN)
    print('正在发送，约十几秒，不要动线……', flush=True)
    send(image)
    print('发送成功。平板现在会启动 Windows，线可以留着。')


desk.boot = boot

if __name__ == '__main__':
    card_matches_the_signed_releases()
    desk.main(__doc__)
