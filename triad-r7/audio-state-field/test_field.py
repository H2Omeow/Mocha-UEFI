#!/usr/bin/python3 -B
"""Run the staged menu against modeled host I/O, with optional actual ARMNT stdout replay."""
import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
import overlay

HERE = Path(__file__).resolve().parent
NATIVE = HERE.parent / 'audio-state-origin'
V2 = HERE.parent / 'audio-host-path-console'
DISPATCH = overlay.checked(V2 / 'test_dispatch.py', 'dc490b9c8f13fba35962b29043074a29e0b4dffa0c949ad1643e5c240bc0db6e')
FIXTURE = overlay.checked(V2 / 'test_dispatch.c', '7247c2fec3c5ac538fce80972ae322448f1fcc7507987d5b6d8af63bd4f77fce')
FLAGS = ['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-g', '-O1', '-no-pie',
         '-fsanitize=address,undefined', '-fno-omit-frame-pointer']


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def section(text, start, stop):
    begin = text.index(start)
    return text[begin:text.index(stop, begin + len(start))]


def keyboard(work, media):
    # Reuse the frozen v2 touch keyboard, modeled APIs, expected legacy routes
    # and the complete original startup/keyboard dispatcher. Add input sequences
    # and a capture boundary for Details 8. Capture itself is exercised below.
    harness = load('frozen_dispatch', DISPATCH)
    (media / 'pins.h').write_text(''.join(f'#define {f} 1\n' for f in harness.FEATURES))
    expanded = subprocess.check_output(['cc', '-E', '-P', media / 'triad.c'], text=True)
    funcs = ('emit', 'length', 'put', 'screen', 'both', 'number', 'key', 'hp_explain',
             'hp_field_run', 'state_field_run', 'details', 'mainCRTStartup')
    (work / 'dispatch_launcher.h').write_text('\n'.join(harness.function(expanded, n) for n in funcs) + '\n')
    harness.host_headers(work, work / 'tree')
    fixture = FIXTURE.read_text()
    insert = '    else if (!strcmp(scenario,"malformed")) {'
    fixture = overlay.once(fixture, insert, '''    else if (!strcmp(scenario,"details8") || !strcmp(scenario,"bad8")) {
        const char *sequence[]={"4","8","8","7","4","8","1","4","0"};
        const char *malformed[]={"4","88","4","8 ","4","08","4","0"};
        const char **keys=!strcmp(scenario,"bad8") ? malformed : sequence;
        unsigned size=!strcmp(scenario,"bad8") ? COUNT(malformed) : COUNT(sequence);
        for (unsigned i=0;i<size;++i) type_line(keys[i]);
    }
''' + insert)
    fixture = overlay.once(fixture, '#include "dispatch_launcher.h"', r'''static const char *state_stage;
static BOOL state_used, state_has_error;
static DWORD state_count, state_error;
static unsigned state_captures, state_committed;
static BYTE state_report[128];
static void state_capture(void) {
    assert(!state_captures && strstr(visible+screen_mark,"[Details 8] Accepted.") &&
           strstr(saved+saved_mark,"[Details 8] Accepted."));
    ++state_captures;
    const char *test="synthetic verified transcript\r\n";
    state_count=(DWORD)strlen(test); memcpy(state_report,test,state_count); state_committed=1;
}
#include "dispatch_launcher.h"''')
    fixture = overlay.once(fixture, 'assert(captures==expect && checks==1+expect);', '''unsigned state=!strcmp(scenario,"details8");
    assert(captures==expect && checks==1+expect+2*state && state_captures==state);
    assert(occurrences(visible,"[Details 8] Accepted.")==state && occurrences(saved,"[Details 8] Accepted.")==state);
    assert(occurrences(visible,"[Details 8] Same attempt.")==state && occurrences(saved,"[Details 8] Same attempt.")==state);
    assert(occurrences(visible,"synthetic verified transcript")==2*state && !strstr(saved,"synthetic verified transcript"));
    if (state) assert(occurrences(visible,"8 Audio state origin  9 Host path  0 back")==3 &&
                      occurrences(visible,"Number + Enter:")>=6);''')
    fixture = overlay.once(fixture, 'viewers==startup_views+(!strcmp(scenario,"legacy"))',
                           'viewers==startup_views+(!strcmp(scenario,"legacy"))+state')
    fixture = overlay.once(fixture, '?"123ISLNFR5678":""', '?"123ISLNFR5678":(state?"871":"" )')
    c = work / 'dispatch.c'
    c.write_text(fixture)
    exe = work / 'dispatch'
    subprocess.run(FLAGS + ['-fshort-wchar', '-ffunction-sections', '-fdata-sections', '-Wl,--gc-sections',
                   '-Wno-misleading-indentation', '-Wno-unused-function', '-DVERSION=2', '-I', work, c, '-o', exe], check=True)
    cases = ('touch9', 'details9', 'legacy', 'malformed', 'eof', 'read_error', 'details8', 'bad8')
    for name in cases:
        subprocess.run([exe, name], check=True)
    print(f'PASS {len(cases)} keyboard/dispatch cases including Details 8, return, redispatch and the original startup.', flush=True)


def capture(work, media, native):
    source = (media / 'triad.c').read_text()
    (work / 'io.inc').write_text(section(source, 'static void emit(', 'static WCHAR lower('))
    (work / 'run.inc').write_text(section(source, 'static Result run_with_wait(', 'static Result run('))
    data = (media.parent / 'audio-refresh/log-ui/data.h').read_text()
    names = section(data, 'static UINT lu_len(', '/* Pin both directory components')
    (work / 'names.inc').write_text(names)
    checks = (media.parent / 'audio-host-path-field/v1-checks.h').read_text()
    (work / 'file-info.inc').write_text(checks[checks.index('static BOOL hp_info('):])
    exe = work / 'capture'
    subprocess.run(FLAGS + ['-Wno-unused-function', '-I', work, '-I', media.parent / HERE.name,
                   HERE / 'test_capture.c', '-o', exe], check=True)
    count = 0

    def check(case, rc, waits, message, stdout):
        nonlocal count
        try:
            subprocess.run([exe, case, str(rc), str(waits), message], input=stdout, check=True)
        except subprocess.CalledProcessError as exc:
            raise ValueError((case, rc, waits, message)) from exc
        count += 1

    body = (b'board_render_id=synthetic\r\npublic_GetState=0x00000004\r\nregistry_DeviceState=0x00000004\r\n'
            b'event65=SCANNED scanned=0 matched=0 shown=0 (newest first)\r\n')
    tail = b'AUSTATE SNAPSHOT_ONLY rc=20\r\n'
    sample = body + tail
    check('base', 20, 0, 'ok', sample)
    check('base', 20, 5, 'ok', sample)
    for rc, label in ((21, 'INCOMPLETE'), (22, 'REFUSED'), (23, 'TIMEOUT')):
        check('base', rc, 3, 'ok', f'Synthetic detail.\r\nAUSTATE {label} rc={rc}\r\n'.encode())
    for case, stage in {
        'guard': 'ram_guard', 'dirs': 'log_directories', 'absent': 'reader_open win32=2',
        'reader_links': 'reader_hash', 'reader_reparse': 'reader_hash', 'hash': 'reader_hash',
        'links': 'new_report_identity', 'log_reparse': 'new_report_identity', 'stale': 'new_report win32=80',
        'inherit': 'reader_launch_or_exit', 'create': 'reader_launch_or_exit', 'exit_error': 'reader_launch_or_exit',
        'wait': 'reader_wait win32=6', 'deadline': 'reader_deadline', 'clear': 'clear_inherit win32=6',
        'oversize': 'report_identity_or_size', 'size_high': 'report_identity_or_size', 'seek': 'report_seek win32=87',
        'read': 'report_read', 'short_read': 'report_read', 'footer': 'report_footer',
    }.items():
        check(case, 20, 1, 'STOP stage=' + stage, sample)
    check('base', 99, 0, 'STOP stage=unexpected_exit', sample)
    check('base', 21, 0, 'STOP stage=report_transcript', sample)
    for changed in (tail, sample[:-1], sample[:-2], sample.replace(b'\r\n', b'\n', 1), b'bad\0\r\n' + sample,
                    b'\x1b[2J\r\n' + sample, body + b'AUSTATE TIMEOUT rc=23\r\n' + tail,
                    body + b'[triad] native_exit=20\r\n' + tail, sample + b'extra\r\n'):
        check('base', 20, 0, 'STOP stage=report_transcript', changed)
    for size in (2049, 384 * 1024 + 128):
        check('base', 20, 0, 'ok', b'x' * (size - len(sample) - 2) + b'\r\n' + sample)
    if native:
        import build
        path = overlay.checked(NATIVE / build.READER, build.READER_SHA)
        receipt = overlay.checked(NATIVE / 'build.json', build.READER_RECEIPT)
        sys.path.insert(0, str(NATIVE))
        native_process = load('austate_transcript_replay', NATIVE / 'test_process.py')
        rows = native_process.transcripts(path.read_bytes(), json.loads(receipt.read_bytes()))
        if set(rc for rc, data in rows.values()) != {20, 21, 22, 23}:
            raise ValueError('Native case matrix did not exercise all four terminal codes')
        for case, (rc, data) in rows.items():
            try:
                check('base', rc, 1, 'ok', data)
                check('base', 21 if rc == 20 else 20, 1, 'STOP stage=report_transcript', data)
            except ValueError as exc:
                raise ValueError('Native stdout case ' + case) from exc
        print(f'PASS {len(rows)} modeled ARMNT reader stdout streams through the field launcher.', flush=True)
    print(f'PASS {count} capture cases, each dispatched twice with modeled Win32 boundaries.', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--native', action='store_true', help='include the reader owner\'s ARMNT process replay')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-state-field-') as temp:
        work = Path(temp)
        media = overlay.stage(work / 'tree')
        keyboard(work, media)
        capture(work, media, args.native)


if __name__ == '__main__':
    main()
