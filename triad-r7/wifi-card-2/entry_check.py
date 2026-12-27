#!/usr/bin/python3 -B
"""Did the tablet come into fastboot just now, after it was off? Read from this computer's own kernel log; the tablet is not asked.

  entry_check.py          what the log says now; exit 0 if nothing speaks against a start
  entry_check.py --test   the same rules on the recorded lines of three starts of 2026-12-25, and on made-up ones

Why: the image stops before Windows if the supply of the touch panel is still on from an earlier run (../wifi-desk4/README.md,
section 7). On 2026-12-25 21:08 every step had been confirmed, but the tablet had been in fastboot with the cable in since
18:34, and the test was lost. A log cannot prove a power-off, but it can show that there was none. The rules:
  1  the tablet is in fastboot, and came up less than 15 minutes ago
  2  before that it was away from USB for at least 20 s: 10 s with a dark screen, and the way into fastboot
  3  the TF card had left the computer before the tablet came up, because it goes in while the tablet is off
fieldboot.py asks this before it sends anything, and refuses.
"""
import re
import subprocess
import sys
import time

FASTBOOT, TABLET = '18d1:d00d', ('18d1', '0955', '2717')        # fastboot and adb, NVIDIA, Xiaomi
YOUNG, AWAY = 15 * 60, 20
LINE = re.compile(r'^(\d+(?:\.\d+)?) \S+ kernel: (.*)')
FOUND = re.compile(r'usb (\S+): New USB device found, idVendor=(\w+), idProduct=(\w+)')
GONE = re.compile(r'usb (\S+): USB disconnect')
DISK = re.compile(r'usb-storage (\S+):\d+\.\d+: USB Mass Storage device detected')
EMPTY = re.compile(r'.*sd[a-z]+\]?:? detected capacity change from [1-9]\d* to 0')


def clock(t):
    return time.strftime('%H:%M:%S', time.localtime(t))


def judge(log, now, card_here):
    """What speaks against a start, and what was seen."""
    here, disks, up, away, left, card = {}, set(), None, None, None, None
    for line in log.splitlines():
        m = LINE.match(line)
        if not m:
            continue
        t, text = float(m[1]), m[2]
        if m := FOUND.match(text):
            here[m[1]] = f'{m[2]}:{m[3]}'
            if here[m[1]] == FASTBOOT:
                up, away = t, None if left is None else t - left
        elif m := DISK.match(text):
            disks.add(m[1])
        elif m := GONE.match(text):
            who = here.pop(m[1], '')
            if who.startswith(TABLET):
                left = t
                up = None if who == FASTBOOT else up
            if m[1] in disks:
                disks.remove(m[1])
                card = t
        elif EMPTY.match(text):
            card = t
    against, seen = [], []
    if card_here:
        against.append('the TF card is still in the computer')
    if up is None:
        against.append('no tablet in fastboot on USB')
        return against, seen
    seen.append(f'in fastboot since {clock(up)}, {(now - up) / 60:.1f} minutes ago')
    seen.append('away from USB before that: ' + ('never seen since this computer started' if away is None else f'{away:.0f} s'))
    seen.append('a card or USB disk last left the computer: ' + ('not seen' if card is None else clock(card)))
    if now - up > YOUNG:
        against.append(f'the tablet has been in fastboot since {clock(up)}: no power-off since then')
    if away is not None and away < AWAY:
        against.append(f'the tablet was away from USB for only {away:.0f} s: a restart, not a power-off')
    if card is not None and card > up:
        against.append(f'the card left the computer at {clock(card)}, after the tablet had come into fastboot: it was not put in while the tablet was off')
    return against, seen


def ask():
    r = subprocess.run(['journalctl', '-k', '-o', 'short-unix', '--no-pager'], capture_output=True, text=True)
    disks = subprocess.run(['lsblk', '-n', '-o', 'LABEL'], capture_output=True, text=True)
    if r.returncode or disks.returncode or ' kernel: ' not in r.stdout:
        return ['the kernel log of this computer cannot be read'], []
    return judge(r.stdout, time.time(), 'RT-ESP' in disks.stdout)


def need_a_fresh_start():
    against, seen = ask()
    print('\n'.join('  ' + x for x in seen))
    if against:
        raise SystemExit('NOT SENT, the tablet got nothing: ' + '; '.join(against))


def test():
    """The USB lines of 2026-12-25, without the name of the computer; 15:07 and 15:40 were good starts, 21:08 stopped."""
    at = lambda hms: time.mktime(time.strptime('2026-12-25 ' + hms, '%Y-%m-%d %H:%M:%S'))
    line = lambda hms, text: f'{at(hms):.6f} pc kernel: {text}'
    up = lambda hms, n: [line(hms, 'usb 2-1.1: New USB device found, idVendor=18d1, idProduct=d00d, bcdDevice= 0.00'), line(hms, 'usb 2-1.1: Product: Fastboot')]
    down = lambda hms, n: [line(hms, f'usb 2-1.1: USB disconnect, device number {n}')]
    disk = lambda hms: [line(hms, 'usb 1-1.1: New USB device found, idVendor=05e3, idProduct=0747, bcdDevice= 8.19'), line(hms, 'usb-storage 1-1.1:1.0: USB Mass Storage device detected')]
    pulled = lambda hms, n: [line(hms, f'usb 1-1.1: USB disconnect, device number {n}')]
    day = up('15:06:03', 4)
    first = list(day)
    day += down('15:07:02', 4) + disk('15:13:15') + pulled('15:36:27', 4) + up('15:38:19', 5)
    second = list(day)
    day += down('15:40:13', 5) + up('18:34:00', 6) + disk('18:37:16') + pulled('21:08:19', 5)
    third = list(day)
    day += down('21:08:49', 6)
    phone = [line('21:20:00', 'usb 1-1.4: New USB device found, idVendor=046d, idProduct=c077, bcdDevice=72.00'), line('21:29:59', 'usb 1-1.4: USB disconnect, device number 9')]
    cases = [('15:07 as it was', first, '15:07:02', False, []),
             ('15:40 as it was', second, '15:40:12', False, []),
             ('21:08 as it was', third, '21:08:48', False, ['since 18:34:00', 'after the tablet had come into fastboot']),
             ('after 21:08, nothing done', day, '21:15:00', False, ['no tablet in fastboot']),
             ('a restart with the cable in', day + up('21:08:58', 7), '21:10:00', False, ['only 9 s']),
             ('the steps done properly', day + up('21:30:00', 7), '21:32:00', False, []),
             ('and another device pulled out meanwhile', day + phone + up('21:30:00', 7), '21:32:00', False, []),
             ('the card still in the computer', day + disk('21:20:00') + up('21:30:00', 7), '21:32:00', True, ['still in the computer']),
             ('the reader stays, only the card is pulled out, too late', day + disk('21:20:00') + up('21:30:00', 7) +
              [line('21:31:00', 'sdc: detected capacity change from 122138624 to 0')], '21:32:00', False, ['after the tablet had come into fastboot'])]
    bad = 0
    for name, log, now, card_here, want in cases:
        against, _ = judge('\n'.join(log), at(now), card_here)
        ok = len(against) == len(want) and all(w in a for w, a in zip(want, against))
        bad += not ok
        print('ok  ' if ok else 'NOT ', name + ':', '; '.join(against) or 'nothing against a start')
    if bad:
        raise SystemExit(f'FAIL: {bad}')
    print('OK')


if __name__ == '__main__':
    if sys.argv[1:] == ['--test']:
        test()
    elif not sys.argv[1:]:
        against, seen = ask()
        print('\n'.join(seen + ['AGAINST: ' + x for x in against]) or 'nothing seen')
        sys.exit(1 if against else 0)
    else:
        raise SystemExit(__doc__)
