#!/usr/bin/python3
"""Offline host replay of the touch keyboard and staged launcher dispatch (not Windows)."""
import hashlib
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
import overlay

HERE = Path(__file__).resolve().parent
KB = HERE.parents[1] / 'windows-desktop/touch-pe/keyboard.c'
KB_SHA = '37e3d91f2e2aa3d69e2530835200edf51eccd94e20b7d22bec3fe6ea01cb0e9f'
CC = 'cc'
FEATURES = ('HAVE_AUDIO_FIELD', 'HAVE_AUDIO_REFRESH_TRIAL', 'HAVE_AUDIO_PRESENCE',
            'HAVE_AUDIO_HOST_PATH', 'HAVE_GPU', 'HAVE_SPKDIAG')


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('host adaptation context changed: ' + old)
    return text.replace(old, new)


def host_headers(work, root):
    # Only the host pointer width and calling convention differ. Keep WCHAR,
    # INPUT_RECORD and all fields used by the keyboard's console writes exact.
    sdk = (root / 'desktop/win32.h').read_text()
    sdk = replace_once(sdk, 'ULONG, UINT_PTR, WPARAM, SIZE_T;',
                       'ULONG; typedef uintptr_t UINT_PTR, WPARAM; typedef size_t SIZE_T;')
    sdk = replace_once(sdk, 'INT, LONG_PTR, LPARAM, LRESULT;',
                       'INT; typedef intptr_t LONG_PTR, LPARAM, LRESULT;')
    sdk = replace_once(sdk, '#define NULL ((void *)0)', '#ifndef NULL\n#define NULL ((void *)0)\n#endif')
    sdk = '\n'.join(s for s in sdk.splitlines() if not s.startswith('_Static_assert') or
                    'sizeof(WCHAR)' in s or 'sizeof(WIN32_FIND_DATAW)' in s)
    (work / 'dispatch_sdk.h').write_text('#include <stdint.h>\n#include <stddef.h>\n'
                                         '#define __stdcall\n#define __declspec(x)\n' + sdk + '\n')
    kb = KB.read_bytes()
    if hashlib.sha256(kb).hexdigest() != KB_SHA:
        raise ValueError('keyboard source changed; review host test ABI first')
    kb = replace_once(kb.decode(), '#include "../../desktop/win32.h"', '#include "dispatch_sdk.h"')
    # The POINTER_INFO offsets depend on pointer width. GetPointerInfo is faked
    # on the host; the two separate input-record size assertions stay enabled.
    kb = '\n'.join(s for s in kb.splitlines() if not (s.startswith('_Static_assert') and 'MtPointerInfo' in s))
    (work / 'dispatch_keyboard.c').write_text(kb + '\n')


# Extract function definitions from already-preprocessed C. Ignore braces inside
# literals. Nothing in these function bodies is rewritten or reimplemented.
TOKENS = re.compile(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[{}]''')


def function(source, name):
    matches = list(re.finditer(r'^(?:static )?(?:unsigned|int|void) ' + name +
                               r'\([^()\n]*\)\s*\{', source, flags=re.MULTILINE))
    if len(matches) != 1:
        raise ValueError(f'expected one definition of {name}, found {len(matches)}')
    start = matches[0].start()
    depth = 1
    for token in TOKENS.finditer(source, matches[0].end()):
        depth += (token[0] == '{') - (token[0] == '}')
        if depth == 0:
            return source[start:token.end()]
    raise ValueError('unterminated function: ' + name)


def run(work, version, stage):
    work.mkdir()
    root = work / 'stage'
    media = stage(root)
    # Only preprocessed control flow is replayed. The hash group and probe/file
    # operations are fakes; there is deliberately no executable in this fixture.
    (media / 'pins.h').write_text(''.join(f'#define {f} 1\n' for f in FEATURES))
    source = subprocess.check_output([CC, '-E', '-P', str(media / 'triad.c')], text=True)
    names = ['emit', 'length', 'put', 'screen', 'both', 'number', 'key']
    if version == 2:
        names += ['hp_explain']
    names += ['hp_field_run', 'details', 'mainCRTStartup']
    (work / 'dispatch_launcher.h').write_text('\n'.join(function(source, n) for n in names) + '\n')
    host_headers(work, root)
    exe = work / 'dispatch'
    subprocess.run([CC, '-std=c11', '-O1', '-g', '-fshort-wchar', '-ffunction-sections',
                    '-fdata-sections', '-Wl,--gc-sections', '-fno-omit-frame-pointer', '-no-pie',
                    '-fsanitize=address,undefined', '-Wall', '-Wextra', '-Werror',
                    '-Wno-misleading-indentation', '-Wno-unused-function', '-DVERSION=' + str(version),
                    '-I', str(work), str(HERE / 'test_dispatch.c'), '-o', str(exe)], check=True)
    for case in ('touch9', 'details9', 'malformed', 'legacy', 'eof', 'read_error'):
        subprocess.run([exe, case], check=True)
    print(f'PASS v{version}: actual touch input, staged startup, key(), main and Details dispatch, '
          'legacy routes, malformed inputs and read termination', flush=True)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='mocha-console-dispatch-') as tmp:
        run(Path(tmp) / 'v1', 1, overlay.legacy.stage)
        run(Path(tmp) / 'v2', 2, overlay.stage)
    print('PASS v1 comparison: no console output from input to capture; v2 acknowledges before guard, '
          'logs after guard and starts at the console.')
