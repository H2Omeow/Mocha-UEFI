"""Stage console-v2 changes in a temporary v1 source tree. No shared tree edits."""
from pathlib import Path
import hashlib
import importlib.util
import shutil

HERE = Path(__file__).resolve().parent
V1 = HERE.parent / 'audio-host-path-field'

def pinned(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError('Changed v1 source: ' + str(path))

pinned(V1 / 'overlay.py', '3813cc431f908e9f298ea4727bf68e871fc9b68c378fa1a59d708d1d75b91cb1')
spec = importlib.util.spec_from_file_location('mocha_console_v1_overlay', V1 / 'overlay.py')
legacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(legacy)
once = legacy.once


def amend(media):
    header = media.parent / 'audio-host-path-field/menu.h'
    pinned(header, 'f0016d041a9f6ccf4cbe3b9b8415d71626bbd63cc557c93d19122fb605868d37')
    # Reuse the exact native-exit, transcript and pinned-file checks from v1.
    checks, _ = header.read_text().split('static BOOL hp_capture(void) {')
    (header.parent / 'v1-checks.h').write_text(checks)
    shutil.copyfile(HERE / 'menu.h', header)

    path = media / 'triad.c'
    text = path.read_text()
    begin, end = 'static Result run(', 'static void native('
    shared = text[text.index(begin):text.index(end)]
    timed = once(shared, begin, 'static Result run_with_wait(')
    timed = once(timed, 'DWORD ms,HANDLE dest){Result', 'DWORD ms,HANDLE dest,DWORD (__stdcall *wait_fn)(HANDLE,DWORD)){Result')
    timed = once(timed, 'DWORD w=WaitForSingleObject(pi.process,ms);', 'DWORD w=wait_fn(pi.process,ms);')
    timed += '''static Result run(const char *tag,LPCWSTR exe,LPCWSTR args,DWORD ms,HANDLE dest){
 return run_with_wait(tag,exe,args,ms,dest,WaitForSingleObject);
}
'''
    text = once(text, shared, '#ifdef HAVE_AUDIO_HOST_PATH\n' + timed + '#else\n' + shared + '#endif\n')
    text = once(text, '  9 Host path (read only) |', r'\r\n9 Host path (console v2) |')
    msg, = [s for s in text.splitlines() if 'Menu 7 reopens it; Console returns here.' in s]
    old = msg + '\n log_ui_open(TRUE);'
    intro = r' both("Console v2. Menu 7 opens RAM logs; menu 9 prints here.\r\n");'
    text = once(text, old, '#ifdef HAVE_AUDIO_HOST_PATH\n' + intro + '\n#else\n' + old + '\n#endif')
    sub, = [s for s in text.splitlines() if s.startswith('#define DETAILS_PROMPT') and '6 trial reports' in s]
    text = once(text, sub, '#ifdef HAVE_AUDIO_HOST_PATH\n' + sub.replace('  0 back', '  9 Host path  0 back') + '\n#else\n' + sub + '\n#endif')
    text = once(text, ' default:break;}}\nvoid mainCRTStartup', "#ifdef HAVE_AUDIO_HOST_PATH\n case '9':hp_field_run();break;\n#endif\n default:break;}}\nvoid mainCRTStartup")
    old = "int k=key();if(k==-2)break;if(k=='1')cpu();"
    text = once(text, old, r'''int k=key();if(k==-2){
#ifdef HAVE_AUDIO_HOST_PATH
 both("Console input ended or could not be read. Menu stopped.\r\n");
#endif
 break;}if(k=='1')cpu();''')
    path.write_text(text)
    return media


def stage(root):
    return amend(legacy.stage(root))


def loader(root, existing):
    # compile_loader resolves triad.c when called, after we patch the staged copy.
    compile_loader = legacy.loader(root, existing)
    amend(root / 'triad-r7/media')
    return compile_loader
