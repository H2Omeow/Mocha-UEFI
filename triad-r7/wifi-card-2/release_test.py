#!/usr/bin/python3 -B
"""Does Windows 15035 take the signed files themselves, before they go onto the card? Asked in QEMU, host only.

Two guests side by side, with the original 15035 ARM32 PE in test-signing mode and the card's own entries, INF and CAT:
  host   the signed host driver on a device without hardware (../wifi-card-1/store_test.py): it must be loaded and start
  chain  case F of ../wifi-start-fix/chain_test.py with the signed function 2 and function 1 drivers of the release: they
         must start on the made-up chip, and Windows' own WLAN service must find the two made-up networks, also after
         function 1 was off and on and after the radio was off and on. The host driver there is the test build with the
         made-up chip in it, because the real one needs the tablet's registers.
         Here the registry has, before the first start, the card's own entries of the filter drivers that the card's Windows
         has bound to function 1 since 2026-12-25 15:40: nwifi, and wfplwfs.sys of the firewall. wfplwfs.sys brings two
         filters and gives up if one of them is not there, so both are; Windows binds only the lower one to a WLAN adapter.
         (Put on one after another in a running PE, wfplwfs.sys never finishes its start, also without our drivers.)
--write creates release-test.json once; --verify runs again and compares. About seven minutes.
"""
import argparse
import concurrent.futures
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from zipfile import ZipFile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
SIGNED = json.loads((HERE / 'sign-receipt.json').read_text())
RESULT = HERE / 'release-test.json'
FIREWALL = {'System32/drivers/wfplwfs.sys': '1e0538618319af69241f80fd89bca63e3ff553ed477353dbbbae498adc5009b0',
            'INF/wfplwfs.inf': 'b77aea7eed1e86e025e994d67112bfef15178a2b30fb3782c054b44fee8c4942'}
LOWER, UPPER = '{3BFD7820-D65C-4C1B-9FEA-983A019639EA}', '{B70D6460-3635-4D42-B866-B8AB1A24454C}'       # its two filters, as the card's registry calls them
FILTERS = 'Control\\Network\\{4D36E974-E325-11CE-BFC1-08002BE10318}', 'Control\\NetworkSetup2\\Filters'
LOOK = 'net start wlansvc >> INFO.TXT 2>&1\nwlanlook >> INFO.TXT 2>&1\n'
LOOK_WHEN_READY = '''for /l %%i in (1,1,30) do (
  wlanlook > LOOK.TXT 2>&1
  find "asked=0x00000000" LOOK.TXT >nul && goto :ready
  ping -n 3 127.0.0.1 >nul 2>&1
)
:ready
type LOOK.TXT >> INFO.TXT
'''                                                             # nwifi has already started the service; it answers first and is ready to search some seconds later
NETCFG = 'netcfg -v -l X:\\Windows\\INF\\netnwifi.inf -c s -i ms_nativewifip >> INFO.TXT 2>&1\n'


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = sys.modules[name] = importlib.util.module_from_spec(spec)        # by this name its worker processes find it
    spec.loader.exec_module(mod)
    return mod


def host(work):
    store = load('mocha_wifi_store_test', TRIAD / 'wifi-card-1/store_test.py')
    store.SIGNED = SIGNED
    store.CASES = {'host-now': (store.HOST, SIGNED['drivers']['mochawifi.sys']['sha256'])}
    exe = store.tool(work)
    store.tables.build_fw.HERE = work
    source = store.tables.firmware_source((store.tables.desk.WIFI_OUT / 'SDC1.aml').read_bytes())
    store.tables.build_fw.build(work, 'wifi', source)
    case, image = store.prepare(('host-now', work, exe))
    load('mocha_wifi_chain_test', TRIAD / 'wifi-start-fix/chain_test.py').slot()
    seen = store.ask((case, work, image, work / 'fw-wifi/u-boot.bin'))[1]
    ok = (seen['found'] == 'yes' and seen['service'].lower() == 'mochawifi' and seen['inf'] == 'oem4.inf' and seen['problem'] == '0x00000000')
    return dict(answer=seen, checks={'Windows gives the device to the signed host driver, loads it and starts it': ok})


def chain(work):
    test = load('mocha_wifi_chain_test', TRIAD / 'wifi-start-fix/chain_test.py')
    test.NWIFI.update(FIREWALL)
    test.need(test.GUEST.count(NETCFG) == test.GUEST.count(LOOK) == 1, 'chain_test.py changed')
    test.GUEST = test.GUEST.replace(NETCFG, '').replace(LOOK, LOOK_WHEN_READY)
    built, entries = test.signed_files, test.register

    def register(system, drivers, packages):
        """Also the filter drivers, as they are on the card: the three components and the service of the firewall's filter."""
        entries(system, drivers, packages)
        hivex, node, graft = test.lab.hivex_module(), test.lab.hive_node, test.store.graft
        card, full, pe = (hivex.Hivex(str(p), write=p == system) for p in (test.store.CARD_SYSTEM, work / 'FULL-SYSTEM', system))
        now = [pe.value_value(v)[1] for v in pe.node_values(node(pe, 'Select')) if pe.value_key(v) == 'Current'][0]
        control = 'ControlSet%03d\\' % int.from_bytes(now[:4], 'little')
        for source, name, keys in ((card, FILTERS[0], (LOWER, UPPER, test.FILTER)), (card, FILTERS[1], (LOWER, UPPER, test.FILTER)), (full, 'Services', ('WfpLwfs',))):
            top = node(pe, control + name)
            for key in keys:
                test.need(top and pe.node_get_child(top, key) is None, 'the PE has this entry already: ' + key)
                graft(source, node(source, f'ControlSet001\\{name}\\{key}'), pe, pe.node_add_child(top, key))
        pe.commit(str(system))
    test.register = register

    def release(*args):
        files, raw = built(*args)
        for name, want in FIREWALL.items():                     # as Microsoft signed it, not signed again like nwifi
            files[name] = test.lab.run('wimlib-imagex', 'extract', test.lab.MEDIA / 'sources/install.wim', '1', '/Windows/' + name, '--to-stdout').stdout
            test.need(test.sha(files[name]) == want, 'not the file of 15035: ' + name)
        with ZipFile(ROOT / SIGNED['directory'] / SIGNED['archive']) as z:
            for name, driver in (('f2-new', 'MochaSdio.sys'), ('f1-new', 'MochaWlan.sys')):
                want, data = SIGNED['drivers'][driver], z.read(SIGNED['drivers'][driver]['member'])
                test.need(test.sha(data) == want['sha256'] and raw[name] == want['unsigned_sha256'], 'not the signed form of the tested file: ' + driver)
                files[name] = data
        return files, raw
    test.signed_files = release
    seen, _, _ = test.test(work, ['F'])
    checks = test.judge(seen)
    lists = [re.findall(r'-(\{[0-9A-F-]{36}\})-', line.upper()) for line in seen['F']['info'] if ' FilterList ' in line]       # one line for each adapter
    checks['F: function 1 has the same two filters as on the card, in the same order: the lower one of wfplwfs.sys, nwifi'] = [LOWER, test.FILTER] in lists
    return dict(answer=test.stable(seen), checks=checks)


def part(name):
    """In a process of its own: both tests change the same helpers."""
    done = subprocess.run([sys.executable, '-B', __file__, '--part', name], capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f'FAIL: {name}: {(done.stderr or done.stdout)[-2500:]}')
    return json.loads(done.stdout.splitlines()[-1])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    mode.add_argument('--part', choices=('host', 'chain'), help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.part:
        with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-release-') as tmp:
            print(json.dumps(globals()[args.part](Path(tmp)), ensure_ascii=False))
        return
    if args.write and RESULT.exists():
        raise SystemExit('FAIL: release-test.json exists already')
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        jobs = {pool.submit(part, name): name for name in ('host', 'chain')}
        parts = {}
        for job in concurrent.futures.as_completed(jobs):
            try:
                parts[jobs[job]] = job.result()
                print(jobs[job], 'finished', flush=True)
            except SystemExit as e:
                print(e, flush=True)
    if len(parts) < 2:
        raise SystemExit('FAIL: not both parts finished')
    host_part, chain_part = parts['host'], parts['chain']
    result = dict(label='离线 / QEMU', release=SIGNED['release'], archive_sha256=SIGNED['archive_sha256'], sign_receipt_sha256=sha(HERE / 'sign-receipt.json'),
                  signed_drivers_sha256={n: d['sha256'] for n, d in SIGNED['drivers'].items()}, checks={**host_part['checks'], **chain_part['checks']},
                  answers=dict(host=host_part['answer'], chain=chain_part['answer']),
                  sources={p.relative_to(ROOT).as_posix(): sha(p) for p in (Path(__file__).resolve(), TRIAD / 'wifi-card-1/store_test.py', TRIAD / 'wifi-start-fix/chain_test.py',
                                                                            TRIAD / 'wifi-start-fix/chip.py', TRIAD / 'wifi-start-fix/chip_model.c')})
    for text, ok in result['checks'].items():
        print('ok  ' if ok else 'NOT ', text)
    if not all(result['checks'].values()):
        print(json.dumps(result['answers'], indent=1)[:6000])
        raise SystemExit('FAIL: not as expected')
    if args.write:
        RESULT.write_text(json.dumps(result, indent=1, ensure_ascii=False) + '\n')
    elif json.loads(RESULT.read_text()) != result:
        raise SystemExit('FAIL: release-test.json differs from this run')
    print('OK')


if __name__ == '__main__':
    main()
