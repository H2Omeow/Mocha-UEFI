"""guest.py VARIANT...: Windows 15035 with function 1 of conn/trace/VARIANT.sys joins the made-up network. Reuses the stage of wfp/. Two guests at most."""
import os, pickle, re, shutil, subprocess, sys, tempfile, concurrent.futures as cf; sys.dont_write_bytecode = True
from pathlib import Path
C = Path(__file__).resolve().parent; W = C.parent / 'wfp'; sys.path[:0] = [str(C), str(W)]
import chip2                                                                        # noqa: E402  (first: it changes chip.HERE)
argv, sys.argv = sys.argv, sys.argv[:1] + [a for a in sys.argv[1:] if a.startswith('--') or a.isdigit()]
import trial2 as T                                                                  # noqa: E402
sys.argv = argv; t = T.t; T.KEEP = ()
SLEEP = lambda s: f'ping -n {s + 1} 127.0.0.1 >nul 2>&1\n'
SAY = lambda text: f'echo STEP {text} >> INFO.TXT\n'; DO = lambda c: c + ' >> INFO.TXT 2>&1\n'
NET = DO('ipconfig /all') + DO('ping -n 4 192.168.49.1')
CHIP = 'reg query HKLM\\SYSTEM\\MochaChipModel /v Count >> INFO.TXT 2>&1\n'
NOTES = 'reg query %K%\\Enum\\SD /s >> INFO.TXT 2>&1\n'
FIRST = T.WAIT.replace('@', 'a') + DO('net start wlansvc') + SLEEP(6) + DO('wlanlook') + SAY('join') + DO('wlanjoin g') + SLEEP(8) + SAY('net') + NET + DO('wlanjoin s') + CHIP
RADIO = SAY('radio off') + DO('wlanlook off') + SLEEP(3) + DO('wlanlook') + SAY('radio on') + DO('wlanlook on') + SLEEP(25) + DO('wlanlook') + DO('wlanjoin s') + NET + CHIP
OTHERS = SAY('leave') + DO('wlanjoin d') + SAY('wrong') + DO('wlanjoin b') + SAY('open') + DO('wlanjoin o') + SLEEP(8) + NET
AGAIN = lambda i: SAY(f'join again {i}') + DO('wlanjoin d') + SLEEP(2) + DO('wlanjoin g') + SLEEP(6) + DO('wlanjoin s') + DO('ping -n 2 192.168.49.1')
V = dict(many=FIRST + ''.join(map(AGAIN, range(1, 7))) + CHIP, conn=FIRST + RADIO + OTHERS, short=FIRST + RADIO, first=FIRST, quick=T.WAIT.replace('@', 'a') + DO('net start wlansvc') + SLEEP(6) + DO('wlanlook') + SAY('open') + DO('wlanjoin o') + SLEEP(6) + NET + CHIP)
# name: (driver in trace/, script, switches of the made-up chip)
RUNS = dict(many=('final', 'many', ()), final=('final', 'conn', ()), first=('final', 'first', ()), sall=('all', 'quick', ('-DSLOW_RETURN',)), slast=('last', 'quick', ('-DSLOW_RETURN',)), sfinal=('final', 'quick', ('-DSLOW_RETURN',)), frames=('lastf', 'first', ()), full=('full', 'conn', ()), quick=('all', 'quick', ()), fullquick=('full', 'quick', ()), lastquick=('last', 'quick', ()), oldgroup=('final', 'first', ('-DMODEL_GROUP_TKIP',)), last=('last', 'conn', ()), board=('now', 'first', ('-DMODEL_CLOCK_STAYS',)), linkonly=('final', 'short', ('-DMODEL_LINK_ONLY',)),
            slow=('final', 'short', ('-DMODEL_SLOW_CLOCK=3000',)))
def tool(d):
    env = dict(os.environ, LD_LIBRARY_PATH=os.pathsep.join(str(t.store.LLVM / p) for p in ('lib/x86_64-linux-gnu', 'lib/llvm-18/lib')))
    go = lambda *a: subprocess.run([str(x) for x in a], env=env, cwd=d, check=True)
    for src in (C / 'wlanjoin.c', t.HERE / 'wlanlook.c'):
        go(t.store.LLVM / 'bin/clang-18', '--target=thumbv7-pc-windows-msvc', '-Os', '-ffreestanding', '-fno-stack-protector', '-fshort-wchar', '-Wno-inconsistent-dllimport', '-c', src, '-o', src.stem + '.obj')
    for dll, names in (('kernel32', 'GetStdHandle GetCommandLineW WriteFile ExitProcess Sleep GetTickCount'), ('wlanapi', 'WlanOpenHandle WlanEnumInterfaces WlanQueryInterface WlanSetProfile WlanConnect WlanDisconnect WlanRegisterNotification WlanScan WlanGetAvailableNetworkList WlanGetNetworkBssList WlanSetInterface')):
        (d / f'{dll}.def').write_text(f'LIBRARY {dll}.dll\nEXPORTS\n' + ''.join(f' {n}\n' for n in names.split())); go(t.store.LLVM / 'bin/lld-link-18', '/lib', '/machine:arm', f'/def:{dll}.def', f'/out:{dll}.lib')
    for name in ('wlanjoin', 'wlanlook'): go(t.store.LLVM / 'bin/lld-link-18', '/machine:arm', '/subsystem:console,10.00', '/entry:start', '/nodefaultlib', '/dynamicbase', '/nxcompat', '/ignore:4217', f'/out:{name}.exe', name + '.obj', 'wlanapi.lib', 'kernel32.lib')
    return {n: (d / (n + '.exe')).read_bytes() for n in ('wlanjoin', 'wlanlook')}
def host(name, flags):
    out = C / ('host-' + name); chip2.EXTRA[:] = flags; shutil.rmtree(out, ignore_errors=True); code, _ = chip2.chip.firmware(*(next((W / 'stage/new/out').rglob('MochaWlan.' + x)) for x in ('sys', 'map')))
    return chip2.chip.test_host(C / ('slowhost/tree' if '-DSLOW_RETURN' in flags else 'now/tree'), code, out)[0]
def script_text(script):
    g = T.G; head, tail = g[:g.index('if @CASE@==D call :filter')], g[g.index('\n:down\n') + 1:g.index('\n:look\nfor')]
    return head + V[script] + NOTES + 'reg query HKLM\\SYSTEM\\MochaChipModel >> INFO.TXT 2>&1\n' + tail + '\n'
def one(name, top, tools):
    driver, script, flags = RUNS[name]; w = Path(top) / name; w.mkdir(); T.ONLY = False; T.Mon.tag = 'conn-' + name; T.KEEP = (T.Mon.tag,) if name not in ('board',) else ()
    for x in ('sdstat.exe', 'FULL-SYSTEM'): shutil.copyfile(T.S / x, w / x)
    (w / 'wlanlook.exe').write_bytes(tools['wlanlook']); files = {'System32/wlanjoin.exe': tools['wlanjoin'], 'host-new': host(name, flags)}
    files = dict(T.st['files'], **files); t.SERVICE['System32/wlanjoin.exe'] = ''
    with t.signer('QEMU-CHAIN-TEST-ONLY', w) as (_, sign):
        files['f1-new'] = sign('driver.sys', (C / 'trace' / f'{driver}.sys').read_bytes()); f2 = C / 'trace' / f'{driver}-f2.sys'
        if f2.exists(): files['f2-new'] = sign('driver.sys', f2.read_bytes())
        files['host-new'] = sign('driver.sys', files['host-new'])
    t.register = T.preset
    t.GUEST = script_text(script)
    case, image = t.prepare(('F', w, files, 40)); case, s = t.ask(('F', w, image, Path(T.st['image']), LIMIT))
    (C / f'{name}.txt').write_text('\n'.join(s['info'])); shutil.copyfile(w / 'F/out/SETUP.LOG', C / f'{name}.setup.log')
    return name, s['done'], s['end'], s['seconds'], s['stop_code'], s['stop_words']
LIMIT = 900
if __name__ == '__main__':
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-conn-') as top:
        tools = tool(Path(top)); print('tools ready', flush=True)
        with cf.ProcessPoolExecutor(2) as pool:
            for j in cf.as_completed([pool.submit(one, n, top, tools) for n in argv[1:]]): print(*j.result(), flush=True)
