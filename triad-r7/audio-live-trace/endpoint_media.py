#!/usr/bin/python3 -B
"""Read back, publish or verify the endpoint-correlated R7 RAM image on the host.

Supply the separately prepared launcher and its reviewed SHA-256. Verification
also requires an independent full image SHA-256. Only regular files are used.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
BUILD = HERE.parents[1] / 'build/windows-triad-r7'
LAUNCHER = BUILD / 'audio-live-endpoint-launcher-1'
SCHEMA = 'mocha-audio-endpoint-launcher/1'
LIVE_LAUNCHER = 'a1c8eb83bce3e877860a29e64031931c695b73f737c4f4c4e13e158bfed02c14'
ARCHIVE = {
    'media.py': '383e8b1cfbd709dd83079846880299058699ed5f7513c74e76d9be4f1f1a24e1',
    'media_guard.py': 'c47cad7b76a2f70f8e9f5437db86e29e61fc7d7488816a9d0b5dc2255dd8b7b1',
}


def archived_media():
    # The earlier release verifies these exact source bytes in its receipt.
    # Load a private module so its output names and callbacks stay local.
    for name, pin in ARCHIVE.items():
        path = HERE / name
        if path.resolve(strict=True) != path or hashlib.sha256(path.read_bytes()).hexdigest() != pin:
            raise ValueError('Changed live-1 packaging helper: ' + name)
    spec = importlib.util.spec_from_file_location('endpoint_live_media', HERE / 'media.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    live = archived_media()
    live.__doc__ = __doc__
    live.OUT = BUILD / 'ram-passive-audio-endpoint-1'
    live.NAME = 'mocha-triad-passive-audio-endpoint-1.img'
    read_launcher, read_image = live.launcher_input, live.inspect
    wrapper = Path(__file__).resolve()
    packaging_sources = ARCHIVE | {wrapper.name: live.sha(wrapper)}
    manifest_sha = None

    def launcher_input(path, expected):
        nonlocal manifest_sha
        raw = read_launcher(path, expected)
        data = live.unaliased(LAUNCHER / 'build.json').read_bytes()
        manifest = json.loads(data)
        live.require(manifest['schema'] == SCHEMA and manifest['new_sha256'] == expected != LIVE_LAUNCHER and
                     manifest['reproducible_build_sha256'] == [expected, expected] and
                     manifest['old_sha256'] == live.guard.OLD_MENU and
                     manifest['original_wim_sha256'] == live.FIELD_WIM and
                     manifest['coff']['defines'] == ['MOCHA_ENDPOINT_JOIN'] and
                     manifest['coff']['launcher_functions'] == ['ml_board_report', 'ml_line'],
                     'Input does not match the prepared endpoint launcher')
        manifest_sha = live.digest(data)
        return raw

    def inspect(path, expected_image, src, raw, native, work):
        report = read_image(path, expected_image, src, raw, native, work)
        live.require(manifest_sha and report['packaging_source_sha256'] == ARCHIVE and
                     live.sha(wrapper) == packaging_sources[wrapper.name], 'Endpoint packaging inputs changed during readback')
        report['format'] = 'mocha-passive-audio-endpoint-1'
        report['packaging_source_sha256'] = packaging_sources
        report['launcher_build_manifest_sha256'] = manifest_sha
        return report

    live.launcher_input = launcher_input
    live.inspect = inspect   # used by both staged publication and independent readback
    live.main()


if __name__ == '__main__':
    main()
