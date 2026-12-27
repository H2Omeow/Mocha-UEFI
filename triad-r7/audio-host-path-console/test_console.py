#!/usr/bin/python3
"""Host-built v2 launcher with modeled Win32 boundaries; optionally replay actual ARMNT stdout."""
import argparse
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import overlay

HERE = Path(__file__).resolve().parent
NATIVE = HERE.parent / 'audio-host-path-replay'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--native', action='store_true')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-console-') as t:
        work = Path(t)
        media = overlay.stage(work/'tree')
        source = (media/'triad.c').read_text()
        def interval(a, b):
            begin = source.index(a)
            return source[begin:source.index(b,begin+len(a))]
        (work/'io.inc').write_text(interval('static void emit(', 'static WCHAR lower('))
        (work/'run.inc').write_text(interval('static Result run_with_wait(', 'static Result run('))
        binary = work/'console'
        subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-g','-O1','-no-pie',
                        '-fsanitize=address,undefined','-fno-omit-frame-pointer','-I',work,
                        '-I',media.parent/'audio-host-path-field',HERE/'test_console.c','-o',binary],check=True)
        count = 0
        def check(scenario, rc, ticks, reason, data):
            nonlocal count
            try:
                subprocess.run([binary,scenario,str(rc),str(ticks),reason],input=data,check=True)
            except subprocess.CalledProcessError as e:
                raise ValueError((scenario,rc,ticks,reason)) from e
            count += 1
        sample = (b'EP index=0 state=NOTPRESENT owner=BOARD basis=test\r\n'
                  b'  PCM-capability-64 HR=0x00000000 supported=FALSE\r\n'
                  b'  PCM-stereo-48000-104 HR=0x00000000 supported=TRUE\r\n'
                  b'  path_result=FORMAT_PAIR_SAMPLED\r\nAUPATH FORMAT_PAIR_SAMPLED rc=20\r\n')
        check('base',20,0,'ok',sample)
        check('base',20,5,'ok',sample)
        for rc, tail in ((21,'INCOMPLETE'),(22,'REFUSED'),(23,'TIMEOUT')):
            check('base',rc,4,'ok',f'Native detail.\r\nAUPATH {tail} rc={rc}\r\n'.encode())
        for case, rc, stage in (
            ('guard',20,'ram_guard'),('dirs',20,'log_directories'),('stale',20,'new_report win32=80'),
            ('links',20,'new_report_identity'),('hash',20,'reader_hash'),('inherit',20,'reader_launch_or_exit'),
            ('create',20,'reader_launch_or_exit'),('exit_error',20,'reader_launch_or_exit'),('wait',20,'reader_wait win32=6'),
            ('deadline',23,'reader_deadline'),('clear',20,'clear_inherit win32=6'),('oversize',20,'report_identity_or_size'),
            ('seek',20,'report_seek win32=87'),('read_error',20,'report_read'),('read_short',20,'report_read'),
            ('base',24,'unexpected_exit'),('base',21,'report_transcript'),('footer',20,'report_footer')):
            check(case,rc,1,'STOP stage='+stage,sample)
        for size in (2049, 384*1024+128):
            fill = size-len(sample)-2
            check('base',20,0,'ok',b'x'*fill+b'\r\n'+sample)
        native_count = 0
        if args.native:
            sys.path.insert(0,str(NATIVE))
            reader = runpy.run_path(str(NATIVE/'check.py'))
            def replay(image, case, rc, data):
                nonlocal native_count
                check('base',rc,1,'ok',data)
                check('base',21 if rc==20 else 20,1,'STOP stage=report_transcript',data)
                if rc==20:
                    for label in (b'  PCM-capability-64 ', b'  PCM-stereo-48000-104 '):
                        row, = (s for s in data.splitlines(keepends=True) if s.startswith(label))
                        for new in (b'',row+row,row.replace(b'0x00000000',b'0x80004005')):
                            check('base',rc,1,'STOP stage=report_transcript',data.replace(row,new,1))
                    check('base',rc,1,'STOP stage=report_transcript',data.replace(b'  path_result=FORMAT_PAIR_SAMPLED\r\n',b''))
                native_count += 1
            result = reader['measure'](replay)
            assert result==json.loads((NATIVE/'receipt.json').read_text()) and native_count==12
        print(f'PASS {count} two-selection console cases; {native_count} actual reader outputs; Win32/file/wait modeled, no device.')

if __name__=='__main__':
    main()
