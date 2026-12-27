#!/usr/bin/python3
"""Build the local-channel AUSTATE against the System32 from the photographed Mocha RAM image."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ORIGIN = HERE.parent / 'audio-state-origin'
ROOT = HERE.parents[1]
FIELD = ROOT / 'build/windows-triad-r7/ram-passive-audio-state-origin-1'
IMAGE = FIELD / 'mocha-triad-passive-audio-state-origin-1.img'
IMAGE_SHA = '3eefe8e6a428d170bb2ad2c4df307fd993be7b22662f1fd1c31b03f42930970b'
MEDIA_SHA = '8b16167849843a9bebe10ad3b4e2d5e4d0bf17b8713361dfb0a7e594b0e1f00f'
WIM_SHA = 'c2e1b28d067d9f5e04259a5951035bbaeed9c6c21790d06a4a5c9769ec4aa07e'
OLD_BUILD = 'c2c1598fd2a60ba312581bd0c12f0149277b83ac9a88cc903b06c4370a8b9f36'
EXE = 'AUSTATE.EXE'
NEW_IMPORTS = {'EvtOpenChannelConfig', 'EvtGetChannelConfigProperty'}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def pinned_json(path, expected):
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == expected, 'Unexpected receipt ' + str(path))
    return json.loads(data)


def load_origin():
    receipt = pinned_json(ORIGIN / 'build.json', OLD_BUILD)
    for name, pin in receipt['sources'].items():
        require(sha(ROOT / name) == pin, 'Archived reader input changed: ' + name)
    sys.path.insert(0, str(ORIGIN))
    try:
        spec = importlib.util.spec_from_file_location('mocha_frozen_reader_build', ORIGIN / 'build.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(ORIGIN))
    return module, receipt


def stage_history(folder):
    """Reuse the frozen renderer, SCM reader and enumeration loop verbatim."""
    folder.mkdir()
    old = (ORIGIN / 'history.c').read_text()
    before, decl, remainder = old.partition('static const WCHAR log_path[] = ')
    require(decl and remainder.count('static const WCHAR channel[]') == 1, 'Missing file-source declaration')
    old = before + remainder.split('\n', 1)[1]
    entry = 'enum ae_history_result ae_history(const WCHAR *id, struct ae_counts *counts) {'
    before, anchor, body = old.partition(entry)
    head, start, rest = body.partition('    DWORD attributes = GetFileAttributesW(log_path);')
    discarded, end, tail = rest.partition('    user = EvtCreateRenderContext(')
    require(anchor and start and end and 'EvtQueryFilePath | EvtQueryReverseDirection' in discarded,
            'Archived source-opening block differs')
    new = (before + '#include "channel.h"\n\n' + anchor + head +
           '    status = open_audio_channel(&log);\n    if (status != AE_COMPLETE) return status;\n' +
           '    status = AE_QUERY_FAILED;\n' + end + tail)
    path = folder / 'history.c'
    path.write_text(new)
    shutil.copyfile(ORIGIN / 'history.h', folder / 'history.h')
    shutil.copyfile(HERE / 'channel.h', folder / 'channel.h')
    return path


def build(work):
    base, old = load_origin()
    media, compute = base.media, base.compute
    proof = pinned_json(FIELD / 'verification.json', MEDIA_SHA)
    require(proof['sha256'] == IMAGE_SHA == sha(IMAGE) and proof['wim_sha256'] == WIM_SHA and
            proof['reader_build_receipt_sha256'] == OLD_BUILD, 'Wrong photographed media')
    offset = proof['layout']['disk_offset'] + proof['gpt_edges']['esp_start_byte']
    wim = work / 'field.wim'
    media['copy_wim'](str(IMAGE) + '@@' + str(offset), wim)
    index = media['wim_index'](wim)
    require(sha(wim) == WIM_SHA and (index['index'], index['architecture'], index['build']) == (1, 'ARM', '15035'),
            'Wrong field WIM')
    providers = media['WinREProviders'](work / 'providers', wim, media['ref'].names(wim))
    allow = {dll: set(names) for dll, names in old['imports'].items()}
    allow['wevtapi.dll'].update(NEW_IMPORTS)
    libs = []
    for dll, wanted in sorted(allow.items()):
        require(wanted <= providers.exports(dll).keys(), 'Missing field exports in ' + dll)
        df, lib = work / (dll + '.def'), work / (dll + '.lib')
        df.write_text('LIBRARY ' + dll + '\nEXPORTS\n' + '\n'.join(sorted(wanted)) + '\n', encoding='ascii')
        subprocess.run([compute.LINK, '/lib', '/machine:arm', '/def:' + str(df), '/out:' + str(lib)],
                       check=True, stdout=subprocess.DEVNULL)
        libs.append(lib)
    require(sha(compute.SDK) == compute.SDK_SHA, 'Unexpected SDK')
    include = compute.verified_sdk(compute.SDK)
    staged = stage_history(work / 'src')
    # Only this private module instance sees the staged translation unit.
    base.SOURCES = [staged if p == ORIGIN / 'history.c' else p for p in base.SOURCES]
    require(base.SOURCES.count(staged) == 1, 'Missing staged source')
    image = base.compile_program(work / 'first', libs, include)
    repeat = base.compile_program(work / 'second', libs, include)
    require(image.read_bytes() == repeat.read_bytes(), 'Independent links differ')
    info = media['audit_app'](image, providers)
    require({k: set(v) for k, v in info['imports'].items()} == allow, 'Wrong named imports')
    hashes = {name: sha(path) for name, path in sorted(providers.files.items())}
    require(hashes == old['provider_sha256'], 'Field provider differs from original reader')
    new = {str(path.relative_to(ROOT)): sha(path) for path in (HERE / 'build.py', HERE / 'channel.h')}
    info.update(image=EXE, symbols_rva=base.linked_symbols(image), source_image_sha256=IMAGE_SHA,
                wim_sha256=WIM_SHA, wim_index=index, provider_sha256=hashes, original_build_sha256=OLD_BUILD,
                reproducible_build_sha256=[sha(image), sha(repeat)], sdk_sha256=compute.SDK_SHA,
                sources=old['sources'] | new, staged_history_sha256=sha(staged), signed=False,
                device_run=False, playback=False)
    return image, info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--record-new', action='store_true')
    args = parser.parse_args()
    dst, receipt = HERE / EXE, HERE / 'build.json'
    with tempfile.TemporaryDirectory(prefix='mocha-local-channel-') as tmp:
        image, info = build(Path(tmp))
        raw = (json.dumps(info, indent=2, sort_keys=True) + '\n').encode()
        if args.record_new:
            require(not dst.exists() and not receipt.exists(), 'Reader already recorded')
            with dst.open('xb') as f:
                f.write(image.read_bytes())
            with receipt.open('xb') as f:
                f.write(raw)
        else:
            require(dst.read_bytes() == image.read_bytes() and receipt.read_bytes() == raw,
                    'Independent reader or receipt differs')
    print(EXE, info['bytes'], 'bytes', info['sha256'], 'receipt', hashlib.sha256(raw).hexdigest())


if __name__ == '__main__':
    main()
