#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0+
"""Run the Mocha register-to-HID regression on the host, one simulated boot per panel."""
import os
from pathlib import Path
import subprocess
import tempfile


TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent.parent
PLATFORM = ROOT / 'touch-platform'
EFI = ROOT / 'touch-efi'
VHF = ROOT / 'touch/vhf'


def main():
    with tempfile.TemporaryDirectory(prefix='mocha-touch-report-') as work:
        exe = Path(work) / 'report-chain'
        includes = [EFI / 'overlay', EFI / 'tests/stubs', PLATFORM, TESTS / 'include', VHF]
        sources = [TESTS / 'test_report_chain.c', TESTS / 'test_decoder.c', TESTS / 'test_packet_io.c',
                   PLATFORM / 'mocha_touch_packet.c', ROOT / 'touch/mocha_touch_decoder.c',
                   EFI / 'overlay/mocha_touch.c', ROOT / 'touch-win32/contact.c', VHF / 'report.c']
        subprocess.run([os.environ.get('CC', 'cc'), '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                        '-fsanitize=undefined', '-fno-sanitize-recover=undefined',
                        '-DMOCHA_TOUCH_HOST_TEST', '-DMOCHA_TOUCH_INTEGRATION', '-DMOCHA_TOUCH_REPORT_CHAIN',
                        *['-I' + str(path) for path in includes], *sources, '-o', exe], check=True)
        for panel in ('s7040-f12', 'mxt1664t-native', 'mxt1066t-hid'):
            subprocess.run([exe, panel], check=True)


if __name__ == '__main__':
    main()
