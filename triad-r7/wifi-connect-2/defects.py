#!/usr/bin/python3 -B
"""Do the tests notice when one repair of keep-running.patch is missing? Host only.

Takes one repair at a time out of the patched tree (or spoils it) and runs the test that has to refuse the result: on the portable code
alone (model), or on newly linked drivers (the others). Prints who noticed, and what.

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


build = load('wifi_connect_2_build', HERE / 'build.py')
CHIP, FULLMAC, WIRE, ADAPTER, OIDS = 'wifi/chip.c', 'wifi/fullmac.c', 'wifi/wire.c', 'wifi-ndis/adapter.c', 'wifi-ndis/oids.c'
POWER, NDIS = 'wifi-ndis/tests/power_15035.py', 'wifi-ndis/tests/ndis_regression.py'
MODEL, RESET, SWITCH, SLEEP, REGRESSION = ['wifi/model.py'], [POWER, 'reset_first'], [POWER, 'switched'], [POWER, 'sleeping_chip'], [NDIS]
DEFECTS = {     # name: test, then the places (file, what is there, what is there instead)
    'a reset stops the chip': (RESET, [(OIDS, 'StaIdle(s,DOT11_ASSOC_STATUS_DISASSOCIATED_BY_RESET);', 'StaStopOps(s,DOT11_ASSOC_STATUS_DISASSOCIATED_BY_RESET);StaPower(s,FALSE);')]),
    'the switch stops the chip': (SWITCH, [(ADAPTER, ' if (s->hw && obeyed(s, mw_radio(s->fm, on))) return NDIS_STATUS_SUCCESS;\n', '')]),
    'a chip that does not obey is left as it is': (SWITCH, [(ADAPTER, 's->bus.lastCommand);\n StaPower(s, FALSE);\n return FALSE;', 's->bus.lastCommand);\n return FALSE;')]),
    'no registers in the record': (SLEEP, [(FULLMAC, 'if(cb->note) chip_state(f); ', '')]),
    'no answer for netsh': (REGRESSION, [(OIDS, ' case OID_802_3_CURRENT_ADDRESS:case OID_DOT11_MAC_ADDRESS:', ' case OID_DOT11_MAC_ADDRESS:')]),
    'the question of netsh is not in the list': (REGRESSION, [(OIDS, 'X(PNP_QUERY_POWER) X(802_3_CURRENT_ADDRESS)', 'X(PNP_QUERY_POWER)')]),
    'function 1 goes off with the chip': (MODEL, [(CHIP, 'if (c->f1) (void)wb(t,CLKCSR,0x21);', 'if (c->f1) { (void)wb(t,CLKCSR,0); (void)t->enable(t->io.context,1,0); }')]),
    'the clock goes off with the chip': (MODEL, [(CHIP, 'if (c->f1) (void)wb(t,CLKCSR,0x21);', 'if (c->f1) (void)wb(t,CLKCSR,0);')]),
    'function 1 goes off when it does not get ready': (MODEL, [(WIRE, 'if (enabled && function==2 && r!=MW_OFFLINE', 'if (enabled && r!=MW_OFFLINE')]),
    'function 1 gets 200 ms': (MODEL, [(WIRE, 'limit=function==2 && enabled?3000u:1000u;', 'limit=function==2 && enabled?3000u:200u;')]),
    'a sleeping chip is not woken': (MODEL, [(CHIP, '    if (r==MW_TIMEOUT) { wake(t); r=t->enable(t->io.context,1,1); }\n', '')]),
    'the end of a connection is not waited for': (MODEL, [(FULLMAC, 'while(!r && f->leaving && now(f)-start<LINK_DOWN_MS)', 'while(!r && f->leaving && 0)')]),
    'the end of a connection is waited for too long': (MODEL, [(FULLMAC, '#define LINK_DOWN_MS 500u', '#define LINK_DOWN_MS 5000u')]),
    'a refused disconnection is a fault': (MODEL, [(FULLMAC, 'f->leaving=0; if(r && r!=MW_FIRMWARE) return r;', 'f->leaving=0; if(r) return r;')]),
    'the keys stay': (MODEL, [(FULLMAC, 'for(i=0;i<4 && f->keyed;i++)', 'for(i=0;i<4 && 0;i++)')]),
    'the keys are taken back without need': (MODEL, [(FULLMAC, 'for(i=0;i<4 && f->keyed;i++)', 'for(i=0;i<4;i++)')]),
    'a reset does not end the search': (MODEL, [(FULLMAC, 'TRY(scan_abort(f,MW_OFFLINE)); TRY(mw_disconnect(f));', 'TRY(mw_disconnect(f));')]),
    'a search of 30 seconds goes on in the chip': (MODEL, [(FULLMAC, '{ r=scan_abort(f,MW_TIMEOUT); if(r) return r; }', 'scan_end(f,MW_TIMEOUT);')]),
    'switched off, the radio stays on': (MODEL, [(FULLMAC, '    return control(f,on?WLC_UP:WLC_DOWN,1,value,sizeof(value));', '    return on?control(f,WLC_UP,1,value,sizeof(value)):MW_OK;')]),
    'switched off, the connection stays': (MODEL, [(FULLMAC, '    if(!on) TRY(mw_idle(f));\n', '')]),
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
    test, edits = DEFECTS[name]
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-defect-') as tmp:
        work = Path(tmp)
        if test is MODEL:               # needs no linked driver
            root, net = build.connect.start_fix.tree(work, True), work / 'net'
            subprocess.run(['git', 'apply', '--whitespace=error', build.connect.PATCH], cwd=root, check=True)
            build.patch(root)
            spoil(edits)(root)
        else:
            try:
                root, _, _ = build.link(work, True, spoil(edits))
            except SystemExit as why:
                lines = [x.strip() for x in str(why).splitlines() if x.strip()]
                return name, None, lines[-1]
            net = work / 'out/net'
        env = dict(os.environ, MOCHA_WIFI_BUILD_ROOT=str(net), PYTHONDONTWRITEBYTECODE='1')
        done = subprocess.run([sys.executable, '-B', *test], cwd=root, env=env, capture_output=True, text=True, timeout=300)
        told = (re.findall(r'"failed_check": "(.*)"', done.stdout) or re.findall(r'^AssertionError: (.+)', done.stderr, re.M) or
                re.findall(r'^  File .*\n    (?:.*(?=assert ))?(.+)', done.stderr, re.M))        # or the line of the test that stopped it
        return name, Path(test[0]).stem + ' ' * (len(test) > 1) + ' '.join(test[1:]) if done.returncode else '', (told or [''])[-1][:130]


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
