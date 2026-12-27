#!/usr/bin/python3 -B
"""A transfer on the TF card hangs: what does Windows 15035 do? Asked in QEMU, host only.

Each case starts a private copy of the original 15035 ARM32 PE with four processors (bench.py). The host driver lies in
it where the card has it; the card is a blank one of the same size. cardio.c uses that card one step after the other,
and this script disturbs each step from outside, in the middle of a transfer:
  lose   the SD host forgets the transfer (a reset of its data line only), so its end never comes. The card itself stays
         in the middle of it and answers no other command until it is taken out and put in again, which happens afterwards
  last   every block arrives, but the interrupt that says so is lost
  mute   the clock to the card is off, so the next command is never answered, and nobody says so
  pull   the card leaves the slot; after 'lose' 3 s later, while the request hangs. It comes back after the step
  swap   as 'lose', but afterwards another card comes instead
  gap    after 'lose', the card leaves the slot when Windows has given the request up and its recovery has not yet begun:
         the debugger holds the processor at the first instruction of the recovery and lets the others run for 0.5 s
Cases:
  A B C  the driver on the card now, with its own signature: a read hangs, a write hangs, a command is never answered.
         Windows must crash
  D      the driver repaired only as the wireless host was: the read is survived, the gap must crash
  E      the repaired driver, all of this one after the other: Windows must live, report the errors, find the card
         again each time and end with an ordinary shutdown, and the data must be right
  F G    another fault, which this repair is not about: the card is pulled in the middle of a write, with the driver on
         the card now (F) and with the repaired one (G). The write comes back once, as it should. 1 s later Windows sends
         it again, and sdport.sys, which knows already that the card is out, finishes it more than once by itself and
         never shows it to the driver. Both must crash alike
After a crash the calls on the stack and the record that sdport.sys keeps of its own work tell who finished what. The same
record is read after each step that Windows has survived: no request may have come back twice. Because of F and G, E pulls
a card only in reads; Windows has then removed the disk before it would send the read again.
While Windows looks at a card that is new in the slot, sdport.sys can lose count of its own commands, with any driver
(README.md, section 6). Then its only request is on the list of the free ones and on that of the active ones at once, and
Windows crashes with 0x139; or it does not start the card at all. Such a guest tells nothing about a transfer that
hangs. It is started afresh, at most twice, and all that was seen of it is kept under "started_afresh".
--write creates vm-test.json once; --verify runs again and compares. --try E runs some and prints everything.
"""
import argparse
from array import array
import concurrent.futures
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time

import pefile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bench                                                    # noqa: E402
build = bench.load('mocha_sd_reset_build', HERE / 'build.py')   # the driver's own build.py has the name build
sys.path.insert(0, str(bench.ROOT / 'windows-desktop/avwifi-package'))
from package import signer                                      # noqa: E402
need, sha, SDHC = bench.need, bench.sha, bench.SDHC
RESULT = HERE / 'vm-test.json'
CASES = {'E': ('fixed', 'n', 'r last', 'w last', 'r pull', 'r lose pull', 'r lose', 'r lose gap', 'r mute', 'w lose swap', 'n'),
         'D': ('half', 'n', 'r lose', 'r lose gap'), 'A': ('card', 'n', 'r lose'), 'B': ('card', 'n', 'w lose'), 'C': ('card', 'n', 'r mute'),
         'F': ('card', 'n', 'w pull'), 'G': ('fixed', 'n', 'w pull')}
LIMIT = 900                                                     # seconds for one guest; E takes 390
CARD, KEPT, KEPT_PIECES, STEP, PIECE = 0xf000, 0x10000, 4, 0x100000, 2048       # sectors, as in cardio.c
SIZES = (1, 8, 128, PIECE)
RECOVERY = 0x9e10                                               # sdport.sys 15035: the work item that begins with the reset of the lines
STATUS, GIVEN_UP = 0x54, 0x90                                   # in a request of sdport: its status, and the mark that the recovery is on its way
BY_RECOVERY = {'sdport+0x2f40', 'sdport+0x9ecc'}                # on the stack while the recovery finishes a request: IofCompleteRequest returns to the first, that routine to the second
BY_START = {'sdport+0x326a', 'sdport+0x1e20'}                   # IofCompleteRequest returns to one of these when sdport finishes a request which it could not even start
GUEST = r'''@echo off
wpeinit
set "D="
for %%d in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do if exist %%d:\MOCHACI.TAG set "D=%%d:"
if not defined D goto :off
cd /d "%D%\"
reg query HKLM\SYSTEM\CurrentControlSet\Control /v SystemStartOptions > INFO.TXT
cardio @STEPS@ >> INFO.TXT
echo DOWN>DONE.TXT
:off
wpeutil shutdown
ping -n 1000 127.0.0.1 >nul 2>&1
exit
'''


def pattern(card, sector, sectors):
    """What cardio.c writes there."""
    return array('I', (((s + (card << 24)) * 0x9e3779b1 ^ i * 0x01000193) & 0xffffffff for s in range(sector, sector + sectors) for i in range(128))).tobytes()


def blank_card(path, number):
    with path.open('xb') as f:                                  # sparse
        f.truncate(bench.CARD_BYTES)
        f.seek(CARD * 512)
        f.write(number.to_bytes(4, 'little'))
        f.seek(KEPT * 512)
        f.write(pattern(number, KEPT, KEPT_PIECES * PIECE))


def on_card(path, number, step):
    """The pieces of a step 'n' that really are on the card, read from its file."""
    good = 0
    with path.open('rb') as f:
        for i in range(12):
            at, many = STEP * step + i * PIECE, SIZES[i % 4]
            f.seek(at * 512)
            good += f.read(many * 512) == pattern(number, at, many)
    return good


def catch(m, step, moving):
    """Stop the machine while this step has a transfer under way with many blocks left, or between two commands of it."""
    until = time.monotonic() + 90
    while time.monotonic() < until:
        m.call('stop')
        blocks, sector, present, status = m.register(4) >> 16, m.register(8), m.register(0x24), m.register(0x30)
        if STEP * step <= sector < STEP * (step + 1) and not status and (present & 0x300 and 64 < blocks < 2000 if moving else not present & 0x307):
            return dict(step=step, sector=hex(sector), blocks_left=blocks)
        m.call('cont')
        time.sleep(.004)
    raise RuntimeError(f'step {step}: no chance to disturb it: sector {sector:#x}, {blocks} blocks left, present {present:#x}, status {status:#x}')


def disturb(m, step, how):
    seen = dict(catch(m, step, 'mute' not in how), how=' '.join(how), at=m.seconds())
    with m.still() as gdb:
        if 'mute' in how:
            seen['clock'] = m.register(0x2c, 'h')
            gdb.write(SDHC + 0x2c, bytes(2))
        if 'last' in how:
            gdb.write(SDHC + 0x34, (m.register(0x34) & ~2).to_bytes(4, 'little'))      # sdport's recovery switches it on again
        if 'lose' in how:
            gdb.write(SDHC + 0x2f, b'\4')
        if how == ['pull']:
            m.pull(gdb)
        if 'gap' in how:
            held, regs = gdb.run_to(m.module('sdport.sys') + RECOVERY)
            look = lambda: [hex(m.word(regs[1] + STATUS)), m.word(regs[1] + GIVEN_UP) & 0xff]
            seen['request_when_the_recovery_begins'] = look()
            m.pull(gdb)
            gdb.run_others(held, .5)                                                    # less than the 1 s after which Windows sends a failed request again
            seen['request_after_the_pull'] = look()
    if how == ['lose', 'pull']:
        time.sleep(3)
        with m.still() as gdb:
            m.pull(gdb)
    return seen


def repair(m, how, seen, node):
    """After the step has ended. Which card is in the slot now?"""
    if 'mute' in how:
        with m.still() as gdb:
            gdb.write(SDHC + 0x2c, seen['clock'].to_bytes(2, 'little'))
    if how in (['lose'], ['lose', 'swap']):
        with m.still() as gdb:
            m.pull(gdb)
    if set(how) & {'lose', 'pull'}:
        time.sleep(3)
        node = 'card2' if 'swap' in how else node
        m.insert(node)
    return node


def play(folder, case, image, fw, stamp, say):
    """One guest from start to end."""
    plan, node, disturbed, repaired = [x.split() for x in CASES[case][1:]], 'card1', {}, set()
    for number in (1, 2):
        blank_card(folder / f'card{number}.raw', number)
    m = bench.Machine(folder, image, fw, {'card1': 'card1.raw', 'card2': 'card2.raw'})
    out, told = dict(crash=None, end='timeout', lines=[]), 0
    try:
        while m.seconds() < LIMIT:
            crash = m.crashed()
            lines = [x for x in m.file('INFO.TXT').decode('ascii', 'replace').splitlines() if x.strip()]
            for line in lines[told:]:
                say(case, line.strip())
            told = len(lines)
            ended, back = (sum(x.startswith(word) for x in lines) for word in ('STEP ', 'BACK '))
            found = [x for x in lines if x.startswith('FOUND')]
            if found and 'card=0' in found[0] and not crash:
                m.call('stop')
                out.update(end='no card', port_log=m.port_log(256))
                break
            if crash:
                out.update(crash=crash, end='crash', crash_after=round(m.seconds() - max((d['at'] for d in disturbed.values()), default=0), 1))
                if crash[:2] == ['0x139', '0x3'] and (ended > back or not found) and m.on_both_lists():
                    out.update(end='sdport.sys lost count', port_log=m.port_log(256))
                    say(case, 'crash', crash)
                    break
                out.update(calls=m.calls(), port_log=m.port_log())
                say(case, 'crash', crash)
                out['blue'] = blue_screen(m, folder / 'crash.png')
                break
            state = m.call('query-status')
            if not state['running']:
                out['end'] = state['status']
                break
            now = max(ended, back + 1)
            if found and now <= len(plan) and (how := plan[now - 1][1:]):
                if ended == back and now not in disturbed:
                    if 'loaded' not in out:
                        base = m.module('mochasd3.sys')
                        out['loaded'] = m.word(base + m.word(base + 60) + 8) == stamp
                    disturbed[now] = disturb(m, now, how)
                    say(case, 'disturbed', json.dumps(disturbed[now]))
                elif ended > back and now not in repaired:
                    repaired.add(now)
                    m.call('stop')
                    out.setdefault('requests', {})[str(now)] = [x for x in m.port_log(256) if x[:4] in ('IfRe', 'IfCo', 'ErRe')]
                    m.call('cont')
                    node = repair(m, how, disturbed[now], node)
                    say(case, 'now in the slot:', node)
            time.sleep(.5)
        if out['end'] == 'timeout':
            m.picture(folder / 'last.png')
    finally:
        m.close()
    out.update(seconds=m.seconds(), done=m.file('DONE.TXT').decode('ascii', 'replace').strip(), disturbed=list(disturbed.values()),
               lines=[x.strip() for x in m.file('INFO.TXT').decode('ascii', 'replace').splitlines() if x.strip()])
    cards = [1] * len(plan)
    for i, step in enumerate(plan):
        if 'swap' in step:
            cards[i + 1:] = [2] * (len(plan) - i - 1)
    out['on_card'] = {str(i + 1): on_card(folder / f'card{cards[i]}.raw', cards[i], i + 1) for i, step in enumerate(plan) if step == ['n'] and not (out['crash'] and i)}
    out['commands'] = sum('sdhci_send_command' in x for x in (folder / 'trace.log').read_text(errors='replace').splitlines())
    return out


def blue_screen(m, path):
    """Wait until Windows has drawn it, and keep a picture."""
    from PIL import Image
    for _ in range(25):
        time.sleep(3)
        m.picture(path)
        with Image.open(path) as f:
            count, (r, g, b) = max(f.convert('RGB').resize((160, 120)).getcolors(20000))
        if b > 150 > r and count > 9600:
            return True
    return False


def one(args):
    case, work, files, exe, fw, keep, began = args
    driver, afresh = files[CASES[case][0]], []
    say = lambda *a: print(f'[{time.time() - began:5.0f} s]', *a, flush=True)
    steps = ''.join(x[0] for x in CASES[case][1:])
    while True:
        folder = work / f'{case}{len(afresh) or ""}'
        image = bench.prepare(folder, driver, files['inf'], files['cat'], [exe], GUEST.replace('@STEPS@', steps))
        say(case, 'starts')
        out = play(folder, case, image, fw, pefile.PE(data=driver, fast_load=True).FILE_HEADER.TimeDateStamp, say)
        say(case, 'ended after', out['seconds'], 's:', out['end'], out['crash'] or '')
        if keep:
            (keep / f'{folder.name}.json').write_text(json.dumps(out, indent=1))
            for name in ('crash.png', 'last.png', 'trace.log', 'serial.log'):
                if (folder / name).exists():
                    shutil.copy(folder / name, keep / f'{folder.name}-{name}')
        shutil.rmtree(folder)
        if out['end'] not in ('no card', 'sdport.sys lost count') or len(afresh) == 2:
            return case, dict(out, started_afresh=afresh)
        afresh.append(out)


def back_twice(log):
    """The requests that sdport.sys has given back (IfCo) once more without having got them anew (IfRe), by its own record."""
    back, twice = set(), []
    for tag, irp, *_ in map(str.split, log):
        if tag == 'IfRe':
            back.discard(irp)
        elif tag == 'IfCo':
            twice += [irp] if irp in back else []
            back.add(irp)
    return twice


def sdport_alone(out):
    """Did sdport.sys finish a request twice that it could not even start, as in F and G? The last thing it noted is then the start of
    a request, without any command for it. Before that it had given back the pulled request, once, with an error."""
    calls, log = set(out.get('calls', [])), [x.split() for x in out.get('port_log', [])]
    starts = [i for i, x in enumerate(log) if x[0] == 'IfRe']
    if not (out['crash'] and starts and calls & BY_START and not BY_RECOVERY <= calls):
        return False
    before, after = log[:starts[-1]], log[starts[-1] + 1:]
    back = [x for x in before if x[0] == 'IfCo']
    return not any(x[0] in ('CMDb', 'CMDd', 'TRAN') for x in after) and len(back) == 1 and back[0][2] != '00000000'


def fields(line):
    return dict(x.split('=', 1) for x in line.split() if '=' in x)


def judge(case, out):
    """The questions this test was made for."""
    who, *plan = CASES[case]
    step = {x.split()[1]: fields(x) for x in out['lines'] if x.startswith('STEP ')}
    back = {x.split()[1]: fields(x) for x in out['lines'] if x.startswith('BACK ')}
    checks = {}
    ask = lambda text, ok: checks.__setitem__(f'{case}: {text}', bool(ok))
    ask('test signing is on, and the driver that Windows has loaded is this one', any('TESTSIGNING' in x for x in out['lines']) and out.get('loaded'))
    ask('before anything is disturbed, all reads and writes are right, and the data is on the card', (step.get('1', {}).get('good'), step.get('1', {}).get('of')) == ('12', '12')
        and out['on_card'].get('1') == 12 and back.get('1', {}).get('same') == '4')
    # 0x44 MULTIPLE_IRP_COMPLETE_REQUESTS. Or, when the request is freed already: KeInsertQueueApc reads the lock of its thread, which is gone
    twice = bool(out['crash']) and (out['crash'][0] == '0x44' or (out['crash'][0], out['crash'][1], out['crash'][4]) == ('0xa', '0x2c', 'nt+0x56785'))
    # Steps that ended with an error: the answers in the record are those of the disturbed request and of its repetitions
    once = lambda i: (log := out.get('requests', {}).get(i)) and any(x.startswith('IfCo') and x.split()[2] != '00000000' for x in log) and not back_twice(log)
    if case in 'ABC':
        ask('Windows crashes about 10 s after the disturbance, because a request is finished twice', twice and 9 < out['crash_after'] < 18)
    if case in 'ABCD':
        ask('it is the same request both times, and the second time the recovery of sdport.sys finishes it', BY_RECOVERY <= set(out.get('calls', [])) and back_twice(out.get('port_log', [])))
    if case in 'FG':
        ask('Windows crashes at once, because a request is finished twice', twice and out['crash_after'] < 5)
        ask('the pulled write itself came back once; it is the next request, which sdport.sys finishes again by itself without showing it to the driver', sdport_alone(out))
    if case == 'D':
        ask('a hanging read is survived and reported as an error, and no request came back twice', step.get('2', {}).get('error', '0') != '0' and once('2'))
        ask('the card is found again after it was out', (back.get('2', {}).get('card'), back.get('2', {}).get('same')) == ('1', '4'))
        ask('a pull between timeout and recovery crashes Windows, because the request is finished twice', twice and 'gap' in out['disturbed'][-1]['how'])
    if case == 'E':
        ask('Windows went through all steps and shut down in the normal way', out['end'] == 'shutdown' and out['done'] == 'DOWN' and out['lines'][-1] == 'END' and len(step) == len(back) == len(plan))
        for i, how in enumerate(plan, 1):
            s, b, i = step.get(str(i), {}), back.get(str(i), {}), str(i)
            ms, error = int(s.get('ms', -1)), s.get('error')
            card = '2' if i == str(len(plan)) or 'swap' in how else '1'
            if how == 'n' and i != '1':
                ask(f'step {i}: after all this, reads and writes on the new card are right, and the data is on it', (s.get('good'), s.get('of')) == ('12', '12') and out['on_card'].get(i) == 12)
            if 'last' in how:
                ask(f'step {i} ({how}): after 10 s Windows repeats the transfer by itself, and nobody sees an error', error == '0' and s.get('stopped') == '1' and 9000 < ms < 20000)
            if 'pull' in how:
                ask(f'step {i} ({how}): the transfer ends with an error at once', error not in ('0', None) and ms < 9000)
            if how in ('r lose', 'r lose gap', 'w lose swap'):
                ask(f'step {i} ({how}): the transfer ends with an error', error not in ('0', None) and 9000 < ms < 40000)
            if 'mute' in how:
                ask(f'step {i} ({how}): the transfer ends with an error', error not in ('0', None) and 900 < ms < 90000)      # Windows tries again and again, 10 s each time
            if how != 'n' and 'last' not in how:
                ask(f'step {i} ({how}): by the record of sdport.sys, the request came back with an error, and none came back twice', once(i))
            ask(f'step {i} ({how}): card {card} is there afterwards, with the right content', (b.get('card'), b.get('same'), b.get('error')) == (card, '4', '0'))
    return checks


def test(work, cases, keep, at_once):
    began = time.time()
    receipt = json.loads(build.RECEIPT.read_text())
    need({n: sha((build.OUT / n).read_bytes()) for n in receipt['files']} == receipt['files'], 'the drivers are not those in receipt.json')
    need((sha(bench.QEMU.read_bytes()), sha(bench.CARD_SYSTEM.read_bytes())) == (bench.QEMU_SHA, bench.CARD_SYSTEM_SHA), 'not the QEMU or not the copy of the card\'s registry')
    files = {'card': (build.OUT / 'card/mochasd3.sys').read_bytes(), 'inf': (build.OUT / 'card/MOCHASD3.INF').read_bytes(), 'cat': (build.OUT / 'card/mochasd3.cat').read_bytes()}
    with signer('QEMU-SD-RESET-TEST', work) as (_, sign):
        for name, path in (('fixed', 'mochasd3.sys'), ('half', 'control/half.sys')):
            files[name] = sign('driver.sys', (build.OUT / path).read_bytes())
    (work / 'tools').mkdir()
    exe = bench.program(work / 'tools', HERE / 'cardio.c')
    fw, source_sha = bench.firmware(work)
    print(f'[{time.time() - began:5.0f} s] firmware built', flush=True)
    with concurrent.futures.ProcessPoolExecutor(at_once) as pool:
        seen = dict(pool.map(one, [(c, work, files, exe, fw, keep, began) for c in CASES if c in cases]))
    return seen, dict(firmware_sha256=sha(fw.read_bytes()), firmware_acpi_source_sha256=source_sha)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    mode.add_argument('--try', dest='trial', nargs='+', choices=CASES, metavar='CASE')
    ap.add_argument('--keep', type=Path, help='a folder that exists, for the pictures, the logs and all that was seen')
    ap.add_argument('--at-once', type=int, choices=(1, 2, 3), default=1, help='how many guests at a time; one takes up to 2.4 GB, and other work on this computer uses guests as well')
    args = ap.parse_args()
    need(not (args.write and RESULT.exists()), 'vm-test.json exists already')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-sd-reset-vm-') as tmp:
        seen, made = test(Path(tmp), args.trial or list(CASES), args.keep, args.at_once)
    checks = {text: ok for case, out in sorted(seen.items()) for text, ok in judge(case, out).items()}
    if args.trial:
        print(json.dumps(seen, indent=1))
    for text, ok in checks.items():
        print('ok  ' if ok else 'NOT ', text)
    for case, out in sorted(seen.items()):
        for lost in out['started_afresh']:
            print(f'{case} was started afresh:', lost['end'], *(lost['crash'] or [])[:2])
    if args.trial:
        return
    need(all(checks.values()), 'not as expected')
    receipt = json.loads(build.RECEIPT.read_text())
    result = dict(label='QEMU', guest='Microsoft 15035 ARM32 PE, boot.wim index 2', pe_sha256=bench.lab.PE_SHA, processors=4, qemu_sha256=bench.QEMU_SHA, **made,
                  cases={c: dict(driver=v[0], steps=list(v[1:])) for c, v in sorted(CASES.items())}, checks=checks,
                  drivers_sha256={'card': receipt['files']['card/mochasd3.sys'], 'half (unsigned)': receipt['files']['control/half.sys'], 'fixed (unsigned)': receipt['files']['mochasd3.sys']},
                  sources_sha256={p.name: sha(p.read_bytes()) for p in (Path(__file__), HERE / 'bench.py', HERE / 'cardio.c')})
    if args.write:
        RESULT.write_text(json.dumps(dict(result, seen=seen), indent=2, ensure_ascii=False) + '\n')
    else:
        before = json.loads(RESULT.read_text())
        before.pop('seen')                                       # times and numbers of commands differ from run to run
        need(before == result, 'vm-test.json differs from this run')
    print('OK')


if __name__ == '__main__':
    main()
