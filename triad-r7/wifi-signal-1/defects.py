#!/usr/bin/python3 -B
"""Do the tests notice when one part of signal.patch is missing? Host only.

Spoils one place at a time in the patched tree, links the driver and runs ndis_regression, which has to refuse it. Prints what it noticed.

defects.py [WORD...]     all, or those whose name contains one of the words; about a minute for all
defects.py --write       all, and stores what was noticed in defects.json
"""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


build = load('wifi_signal_1_build', HERE / 'build.py')
FULLMAC, STATION, OIDS = 'wifi/fullmac.c', 'wifi-ndis/station.c', 'wifi-ndis/oids.c'
NDIS = ['wifi-ndis/tests/ndis_regression.py']
DEFECTS = {     # name: the places (file, what is there, what is there instead)
    'what is heard last counts': [(STATION, 'BOOLEAN keep = again && (', 'BOOLEAN keep = FALSE && (')],
    'the stronger value counts, wherever it was heard': [(STATION, 'e->ownChannel != own ? e->ownChannel : e->channel == b->channel && ', '')],
    'the value of the search before counts': [(STATION, 'BOOLEAN again = pos < s->observedN && ', 'BOOLEAN again = ')],
    'another bit is read': [(FULLMAC, '#define BSS_RSSI_ON_CHANNEL 4u', '#define BSS_RSSI_ON_CHANNEL 2u')],
    'nothing is told after the association': [(STATION, 'tell_signal(s,TRUE);', '')],
    'every value is told': [(STATION, '#define STA_QUALITY_STEP 6u', '#define STA_QUALITY_STEP 0u')],
    'the length of the report is that of the structure': [(STATION, 'FIELD_OFFSET(REPORT,entry)+sizeof(r.entry),NULL', 'sizeof(r),NULL')],
    'the firmware is never asked': [(STATION, 's->joinCmd=0;join(s);}watch_signal(s);}', 's->joinCmd=0;join(s);}}')],
    'the firmware is asked all the time': [(STATION, '||now<s->signalTime', '')],
    'asks before the keys are there': [(STATION, '||!s->authorized', '')],
    'asks while the router waits for an answer': [(STATION, '||now<s->owed', '')],
    'asks during a search': [(STATION, '||s->scanning||s->scanCmd', '')],
    'asks again after a refusal': [(STATION, 'else if(rc==MW_FIRMWARE)s->signalRefused=TRUE;', '')],
    'no value is taken for a value': [(FULLMAC, 'if(value>=0 || value<-127) return MW_FORMAT;', '')],
    'the list keeps the value of the search': [(OIDS, 's->linked&&s->signalLive&&', 'FALSE&&')],
}


def spoil(edits):
    def change(root):
        for file, was, now in edits:
            path = root / file
            text = path.read_text()
            build.need(text.count(was) == 1, f'{file}: {text.count(was)} times {was!r}')
            path.write_text(text.replace(was, now))
    return change


def one(name):
    with tempfile.TemporaryDirectory(dir=build.TMP, prefix='mocha-wifi-defect-') as tmp:
        work = Path(tmp)
        try:
            root, _, _ = build.link(work, True, spoil(DEFECTS[name]))
        except SystemExit as why:
            lines = [x.strip() for x in str(why).splitlines() if x.strip()]
            return name, None, lines[-1]
        env = dict(os.environ, MOCHA_WIFI_BUILD_ROOT=str(work / 'out/net'), PYTHONDONTWRITEBYTECODE='1')
        done = subprocess.run([sys.executable, '-B', *NDIS], cwd=root, env=env, capture_output=True, text=True, timeout=300)
        told = re.findall(r'"failed_check": "(.*)"', done.stdout) or done.stderr.strip().splitlines()
        return name, 'ndis_regression' if done.returncode else '', (told or [''])[-1][:130]


if __name__ == '__main__':
    write = sys.argv[1:] == ['--write']
    chosen = [n for n in DEFECTS if write or not sys.argv[1:] or any(w in n for w in sys.argv[1:])]
    missed, noticed = [], {}
    with ThreadPoolExecutor(5) as pool:
        for name, who, what in pool.map(one, chosen):
            print(f'{name}: ' + ('NOT NOTICED' if who == '' else f'DOES NOT BUILD: {what}' if who is None else f'noticed by {who}: {what}'), flush=True)
            noticed[name] = [who, what]
            if not who: missed.append(name)
    if missed:
        raise SystemExit(f'FAIL: {len(missed)} of {len(chosen)} not noticed')
    if write:
        (HERE / 'defects.json').write_text(json.dumps(dict(label='离线', patch_sha256=build.sha(build.PATCH.read_bytes()), script_sha256=build.sha(Path(__file__).read_bytes()),
                                                           noticed_by=noticed), indent=1, ensure_ascii=False) + '\n')
    print(f'OK: {len(chosen)} of {len(chosen)} noticed')
