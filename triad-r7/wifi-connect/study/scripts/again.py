"""again.py save NAME: runs guest.py's NAME up to its end, then keeps the whole machine (memory, devices, disk) in /var/tmp/mocha-wifi-saved-NAME.
again.py run NAME COUNT [KEEP]: starts COUNT copies of it, two at a time; every copy goes on to the shutdown. KEEP crashes keep their memory."""
import os, re, shutil, socket, subprocess, sys, tempfile, time, concurrent.futures as cf; sys.dont_write_bytecode = True
from pathlib import Path
C = Path(__file__).resolve().parent; sys.path.insert(0, str(C)); import guest as G; T, t = G.T, G.t; lab = t.lab
QEMU = C.parent / 'qfix/qemu-system-arm'      # keeps the secure bank of the processor's registers in a saved machine
class Popen(subprocess.Popen):
    def __init__(self, a, *k, **kw): super().__init__([QEMU, *a[1:]] if isinstance(a, (list, tuple)) and str(a[0]).endswith('/qemu-system-arm') else a, *k, **kw)
subprocess.Popen = Popen
home = lambda name: Path('/var/tmp/mocha-wifi-saved-' + name)
READY = 'echo READY > READY.TXT\nping -n 9 127.0.0.1 >nul 2>&1\n'
class Save(T.Mon):
    began = 0; name = ''
    def call(self, what, **a):
        r = super().call(what, **a)
        if what == 'query-status' and r.get('running') and time.time() - Save.began > 100:
            for _ in range(9):
                if b'READY' in t.RUN('mcopy', '-i', str(Save.image) + '@@1048576', '::/READY.TXT', '-', check=False).stdout: return self.save(r)
                time.sleep(1)
        return r
    def save(self, r):
        q, d = super(T.Mon, self), home(Save.name); shutil.rmtree(d, ignore_errors=True); d.mkdir(); self.sock.settimeout(120); super().call('stop')
        q.call('migrate-set-parameters', **{'max-bandwidth': 4 << 30}); q.call('migrate', uri=f'exec:cat > {d}/state')
        while (m := q.call('query-migrate')).get('status') not in ('completed', 'failed'): time.sleep(.5)
        subprocess.run(['cp', '--sparse=always', Save.image, d / 'disk.raw'], check=True); print('saved', m.get('status'), (d / 'state').stat().st_size >> 20, 'MiB', flush=True)
        return dict(r, running=False, status='saved')
def save(name):
    whole = G.script_text; G.script_text = lambda s: (lambda x: x[:x.index('\n:down\n')] + '\n' + READY + x[x.index('\n:down\n'):])(whole(s)); Save.name, Save.began = name, time.time(); t.Watch = Save; T.Mon.tag = 'conn-' + name
    ask = t.ask
    def asked(args): Save.image = args[2]; Save.began = time.time(); return ask(args)
    t.ask = asked
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-conn-') as top: print(*G.one(name, top, G.tool(Path(top))), flush=True)
def args(folder, state):
    lib = lab.ROOT / '.deps/qemu/sysroot/usr'; park = lab.HERE / 'park-boot.bin'
    return [lab.HERE / 'qemu-system-arm', '-L', lib / 'share/qemu', '-name', 'HAL extension timer lab', '-machine', 'virt,gic-version=2,highmem=off,secure=on,tegra30-timer=on', '-cpu', 'cortex-a15', '-accel', 'tcg', '-m', '2048', '-smp', '4', '-nodefaults', '-nic', 'none',
        '-monitor', 'none', '-display', 'none', '-action', 'reboot=shutdown,shutdown=pause', '-rtc', 'base=' + t.store.CLOCK + ',clock=vm', '-S', '-qmp', 'unix:ctl,server=on,wait=off', '-serial', 'file:serial.log', '-device', 'bochs-display,romfile=,addr=1', '-device', 'usb-ehci,id=ehci,addr=2',
        '-device', 'usb-kbd,id=keyboard,bus=ehci.0,port=1,usb_version=2', '-drive', f'file={folder}/disk.raw,format=raw,id=ntpe,if=none,cache=writeback', '-device', 'usb-storage,bus=ehci.0,port=3,id=ntpeusb,drive=ntpe,serial=NTPELOG,removable=off',
        '-device', f'loader,file={T.st["image"]},addr=0x40200000,cpu-num=0,force-raw=on', '-device', f'loader,file={park},addr=0xbff00000,cpu-num=1,force-raw=on', *sum((['-device', f'loader,addr=0xbff00000,cpu-num={n}'] for n in (2, 3)), []), '-incoming', f'exec:cat {state}'], \
        dict(os.environ, LD_LIBRARY_PATH=f'{lib}/lib/x86_64-linux-gnu:{lib}/lib', TMPDIR=str(folder))
def one(name, number, keep, limit=150):
    d = home(name); T.Mon.tag = f'again-{name}-{number}'; T.KEEP = (T.Mon.tag,) if keep else (); t.Watch.kernel = t.Watch.stop_code = t.Watch.stop_words = None
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-again-') as top:
        top = Path(top); subprocess.run(['cp', '--sparse=always', d / 'disk.raw', top / 'disk.raw'], check=True); t.slot(); began = time.time(); a, env = args(top, d / 'state')
        with open(top / 'qemu.log', 'wb') as log: vm = subprocess.Popen(a, cwd=top, stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env)
        try:
            with socket.socket(socket.AF_UNIX) as sock:
                while True:
                    try: sock.connect(str(top / 'ctl')); break
                    except (FileNotFoundError, ConnectionRefusedError):
                        if vm.poll() is not None: return number, 'did not start', (top / 'qemu.log').read_text()[-600:]
                        time.sleep(.1)
                sock.settimeout(90); mon = T.Mon(sock); q = super(T.Mon, mon)
                while (m := lab.Monitor.call(mon, 'query-migrate')).get('status') not in ('completed', 'failed'): time.sleep(.3)
                lab.Monitor.call(mon, 'cont'); loaded = round(time.time() - began); end = 'time is up'
                while time.time() - began < limit:
                    time.sleep(1.5); s = mon.call('query-status')
                    if not s.get('running'): end = s.get('status'); break
                mon.call('human-monitor-command', **{'command-line': 'info status'}) if False else None
                return number, end, t.Watch.stop_code, t.Watch.stop_words, f'loaded {loaded} s, whole {round(time.time() - began)} s'
        finally: vm.kill(); vm.wait()
if __name__ == '__main__':
    if sys.argv[1] == 'save': save(sys.argv[2])
    else:
        name, count, keep = sys.argv[2], int(sys.argv[3]), int((sys.argv[4:] or ['1'])[0]); ends = {}
        with cf.ProcessPoolExecutor(2, max_tasks_per_child=1, mp_context=__import__('multiprocessing').get_context('spawn')) as pool:
            for j in cf.as_completed([pool.submit(one, name, i, i < keep) for i in range(count)]): r = j.result(); ends[r[1]] = ends.get(r[1], 0) + 1; print(*r, flush=True)
        print('ends:', ends)
