#!/usr/bin/python3 -B
"""Do the tests notice when one repair is missing? Host only.

Takes one repair at a time out of the patched tree (or spoils it), builds the drivers and runs the project's tests on them. Every
spoiled driver has to be refused, by the build's own check of the linked code or by a test. Prints who noticed, and what.

defects.py [WORD...]     all, or those whose name contains one of the words; about two and a half minutes for all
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
_spec = importlib.util.spec_from_file_location('wifi_connect_build', HERE / 'build.py')
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)
_spec = importlib.util.spec_from_file_location('wifi_start_fix_check', HERE.parent / 'wifi-start-fix/check.py')
start_check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(start_check)

ADAPTER, OIDS, STATION, FULLMAC, IO = 'wifi-ndis/adapter.c', 'wifi-ndis/oids.c', 'wifi-ndis/station.c', 'wifi/fullmac.c', 'wifi/sdbus_io.c'
DEFECTS = {     # name: test, then the places (file, what is there, what is there instead)
    'R1 a reset forgets the networks': ('power', [(OIDS, 's->observedN=0;DOT11_STATUS_INDICATION', 's->bssN=s->visibleN=s->observedN=0;DOT11_STATUS_INDICATION')]),
    'R2 no search of its own': ('ndis_regression', [(STATION, 'if(!candidate&&!s->sought){', 'if(!candidate&&!s->sought&&!s){')]),
    'R3 no beacon in the report': ('ndis_regression', [(STATION, 'if(s->peer.ieLen){ULONG off', 'if(0){ULONG off')]),
    'R4 a switch of one byte is back': ('model', [(FULLMAC, '    TRY(num(f,"wpa_auth",0,j->security?0x80:0));', '    { mw_u8 on=1; TRY(var(f,"wsec_restrict",1,&on,1,0)); }\n    TRY(num(f,"wpa_auth",0,j->security?0x80:0));')]),
    'R7 no IPv6 multicast list': ('ndis_regression', [(OIDS, 'case OID_802_3_MULTICAST_LIST:case OID_DOT11_MULTICAST_LIST:if', 'case OID_DOT11_MULTICAST_LIST:if')]),
    'R8 a chip that does not start is left alone': ('power', [(ADAPTER, ' mw_win_close(&s->bus);\n if (s->restarts < STA_RESTARTS) {', ' mw_win_close(&s->bus);\n if (0) {')]),
    'R8 one failed start counts twice': ('power', [(ADAPTER, ' s->fault = 0;\n mw_stop(s->fm, TRUE);\n mw_win_close(&s->bus);\n', '')]),
    'R9 no record': ('ndis_regression', [(ADAPTER, 'if(!s->removed)keep_trail(s,FALSE);', '')]),
    'R9 a router address in the record': ('ndis_regression', [(STATION, 'StaTrail(TRAIL_CHOSEN,best->channel,', 'StaTrail(TRAIL_CHOSEN,*(ULONG*)best->mac,')]),
    'R10 the link event is no success': ('model', [(FULLMAC, '(status==3 || (flags&1))', '(status==3)')]),
    'R11 the cipher defaults stay as they were': ('ndis_regression', [(OIDS, 'StaCiphers(c,val);break;', 'c->auth=val;break;')]),
    'R12 management frames in the filter are refused': ('ndis_regression', [(OIDS, 'if(val&~(STA_FILTERS|STA_MANAGEMENT))', 'if(val&~STA_FILTERS)')]),
    'R13 no connection during a search': ('ndis_regression', [(OIDS, 'if(s->joining||s->linked)return NDIS_STATUS_INVALID_STATE;if(!c->ssid.length', 'if(s->scanning||s->joining||s->linked)return NDIS_STATUS_INVALID_STATE;if(!c->ssid.length')]),
    'R13 the connection does not wait for the search': ('ndis_regression', [(STATION, 'if(s->joinCmd&&!s->scanning)', 'if(s->joinCmd)')]),
    'R14 requests pass a closed gate': ('sdbus_abort', [(IO, 'b->gate && ExAcquireRundownProtection(&b->gate->run)', 'b->gate'), (IO, 'ExReleaseRundownProtection(&b->gate->run); return r;', 'UNREFERENCED_PARAMETER(b); return r;')]),
    'R14 shutdown does not wait for the last request': ('power', [(ADAPTER, 'if(action==NdisShutdownPowerOff&&s->thread&&', 'if(action==NdisShutdownPowerOff&&!s&&')]),
    'R14 the shutdown wait has no end': ('power', [(ADAPTER, 'if(s->removed)KeSetEvent(&s->quiet,IO_NO_INCREMENT,FALSE);', '')]),
    'R15 the port stays closed': ('ndis_regression', [(OIDS, 'else if(mw_set_port(s->fm,1)==MW_OK)s->authorized=TRUE;', '')]),
    'R16 a key does not wait': ('ndis_regression', [(STATION, 'if(sta_eapol(e,len))s->owed=KeQueryInterruptTime()+STA_ANSWER;', '')]),
    'R16 a key follows the answer at once': ('ndis_regression', [(STATION, 's->owed=KeQueryInterruptTime()+STA_ON_AIR;', 's->owed=0;')]),
    'R18 TKIP: check keys in another order': ('model', [(FULLMAC, 'copy(key+24,k->mic,16);', '{ copy(key+24,k->mic+8,8); copy(key+32,k->mic,8); }')]),
    'R18 TKIP: not asked for': ('model', [(FULLMAC, 'j->security==MW_WPA2_CCMP_TKIP?6:', 'j->security==MW_WPA2_CCMP_TKIP?4:')]),
    'R18 TKIP: a key for the wrong kind of network': ('model', [(FULLMAC, '(k->tkip!=0)==(k->pairwise || f->security!=MW_WPA2_CCMP_TKIP)', '0')]),
    'R18 TKIP: Windows is told CCMP': ('ndis_regression', [(STATION, 'p->MulticastCipher=s->group;', 'p->MulticastCipher=DOT11_CIPHER_ALGO_CCMP;')]),
    'R18 TKIP: a wrong check value is not told': ('ndis_regression', [(FULLMAC, 'f->cb.mic(f->cb.context,!!(flags&4));', '(void)flags;')]),
    'R19 the channel is not passed on': ('ndis_regression', [(STATION, 'j.channel=s->peer.channel;', '')]),
    'R19 the channel in the wrong numbering': ('model', [(FULLMAC, 'if(f->ioctl_version==1) return band', 'if(f->ioctl_version==3) return band')]),
    'R19 no way back to command 26': ('model', [(FULLMAC, 'if(r!=MW_FIRMWARE) return r;\n    copy(p+36', 'return r;\n    copy(p+36')]),
    'R20 a key the firmware does not have cannot be deleted': ('ndis_regression', [(OIDS, 'if(rc==MW_FIRMWARE&&key->remove)rc=MW_OK;', '')]),
    'R20 no key can be deleted after the link': ('ndis_regression', [(OIDS, 'if(!s->linked&&key->remove)return NDIS_STATUS_SUCCESS;', '')]),
    "R20 another router's key cannot be deleted": ('ndis_regression', [(OIDS, 'if(v.bDelete&&!EQ(v.PeerMacAddr,s->peer.mac,6)){io->read=h+arr.uNumOfBytes;return NDIS_STATUS_SUCCESS;}', 'if(!EQ(v.PeerMacAddr,s->peer.mac,6))return NDIS_STATUS_INVALID_DATA;')]),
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
        if test == 'model':             # needs no linked driver
            root, net = build.start_fix.tree(work, True), work / 'net'
            subprocess.run(['git', 'apply', '--whitespace=error', build.PATCH], cwd=root, check=True)
            spoil(edits)(root)
        else:
            try:
                root, _, _ = build.link(work, True, spoil(edits))
            except SystemExit as why:
                lines = [x.strip() for x in str(why).splitlines() if x.strip()]
                if not any(x.startswith('AssertionError') for x in lines): return name, None, lines[-1]
                return name, 'build', next(x for x in reversed(lines) if x.startswith('assert'))[:110]
            net = work / 'out/net'
        env = dict(os.environ, MOCHA_WIFI_BUILD_ROOT=str(net), PYTHONDONTWRITEBYTECODE='1')
        done = subprocess.run([sys.executable, '-B', *start_check.TESTS[test]], cwd=root, env=env, capture_output=True, text=True)
        told = (re.findall(r'"failed_check": "(.*)"', done.stdout) or re.findall(r'^AssertionError: (.+)', done.stderr, re.M) or
                re.findall(r'^  File .*\n    (?:.*(?=assert ))?(.+)', done.stderr, re.M))        # or the line of the test that stopped it
        return name, test if done.returncode else '', (told or [''])[-1][:110]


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
