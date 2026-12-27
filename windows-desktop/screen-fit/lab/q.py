#!/usr/bin/python3 -B
"""q.py WORKDIR shot NAME | click X Y [W H] | type TEXT | key NAME.. | get FILE | quit   (several: separate with ,)"""
import json, os, socket, subprocess, sys, time
from pathlib import Path
sys.dont_write_bytecode = True
ROOT = Path('<workspace>/mocha-uefi'); sys.path.insert(0, str(ROOT))
from qemu_full_windows import Monitor
work = Path(sys.argv[1]); s = socket.socket(socket.AF_UNIX); s.settimeout(30); s.connect(str(work / 'ctl')); m = Monitor(s)
KEYS = {' ': 'spc', '\n': 'ret', '.': 'dot', '-': 'minus', '\\': 'backslash', '/': 'slash', ':': ('shift', 'semicolon'), '>': ('shift', 'dot'), '&': ('shift', '7'), '%': ('shift', '5'), '"': ('shift', 'apostrophe'), '=': 'equal', '_': ('shift', 'minus')}
def key(*names): m.call('send-key', keys=[dict(type='qcode', data=n) for n in names])
def shot(name):
    from PIL import Image
    m.call('screendump', filename=str(work / 'x.ppm'))
    with Image.open(work / 'x.ppm') as im: im.save(work / f'{name}.png'); return im.size
args = sys.argv[2:]; cmds = [[]]
for a in args: cmds.append([]) if a == ',' else cmds[-1].append(a)
for c in cmds:
    if c[0] == 'shot': print(c[1], shot(c[1]))
    elif c[0] == 'click':
        x, y = int(c[1]), int(c[2]); w, h = (int(c[3]), int(c[4])) if len(c) > 3 else (1536, 2048)
        m.call('input-send-event', events=[dict(type='abs', data=dict(axis='x', value=x * 32767 // (w - 1))), dict(type='abs', data=dict(axis='y', value=y * 32767 // (h - 1)))]); time.sleep(.3)
        for down in (True, False): m.call('input-send-event', events=[dict(type='btn', data=dict(button='left', down=down))]); time.sleep(.25)
    elif c[0] == 'type':
        for ch in c[1].replace('\\n', '\n'):
            k = KEYS.get(ch, ch if not ch.isupper() else ('shift', ch.lower())); key(*((k,) if isinstance(k, str) else k)); time.sleep(.06)
    elif c[0] == 'key': key(*c[1:])
    elif c[0] == 'sleep': time.sleep(float(c[1]))
    elif c[0] == 'get':
        sys.path.insert(0, str(ROOT / 'windows-desktop')); from deploy_media import run
        r = run('mcopy', '-i', f'{work}/private.raw@@1048576', '::/' + c[1], '-', check=False)
        print(f'--- {c[1]}'); print(r.stdout.decode('cp1252', 'replace') if r.returncode == 0 else r.stderr.decode()[-200:])
    elif c[0] == 'quit': m.call('quit')
