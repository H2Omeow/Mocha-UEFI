#!/usr/bin/python3 -B
"""Run the two programs in the original 15035 PE with four processors (QEMU, ../qemu-halext-timer/run.py's machine). Host only.

vm.py A32TEST.EXE A32FP.EXE OUT: the logs and what the guest said go into the new folder OUT. Takes about six minutes.
"""
import json
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'qemu-halext-timer'))
import run as lab                                               # noqa: E402

SCRIPT = r'''@echo off
wpeinit
set "D="
for %%d in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do if exist %%d:\MOCHACI.TAG set "D=%%d:"
if not defined D goto :off
cd /d "%D%\"
ver > INFO.TXT
>> INFO.TXT echo processors %NUMBER_OF_PROCESSORS%
a32fp.exe
>> INFO.TXT echo a32fp exit %errorlevel%
a32test.exe
>> INFO.TXT echo a32test exit %errorlevel%
echo FINISHED>DONE.TXT
:off
wpeutil shutdown
'''


def patient(connection, plain=lab.Monitor):
    connection.settimeout(120)                                  # the machine answers late when this computer has much else to do
    return plain(connection)


def main():
    test, fp, out = map(Path, sys.argv[1:4])
    out.mkdir(parents=True)
    lab.GUEST, lab.Monitor = SCRIPT, patient
    with tempfile.TemporaryDirectory(dir='/dev/shm', prefix='mocha-a32-') as t:
        work = Path(t) / 'guest'
        work.mkdir()
        image, _ = lab.prepare(work, False)
        volume = str(image) + '@@1048576'
        for exe, name in ((test, 'a32test.exe'), (fp, 'a32fp.exe')):
            lab.run('mcopy', '-i', volume, exe, '::/' + name)
        seen = lab.guest(work, image, lab.HERE / 'fw-ctl4/u-boot.bin', 4, False, 1500, out)
        for name in ('a32test.log', 'a32fp.log'):
            r = lab.run('mcopy', '-i', volume, '::/' + name, '-', check=False)
            if r.returncode == 0:
                (out / name).write_bytes(r.stdout)
    seen = {k: seen[k] for k in ('end', 'seconds', 'done', 'info')}
    (out / 'result.json').write_text(json.dumps(dict(seen, a32test_sha256=lab.sha(test), a32fp_sha256=lab.sha(fp)), indent=1) + '\n')
    print(json.dumps(seen, indent=1))


if __name__ == '__main__':
    main()
