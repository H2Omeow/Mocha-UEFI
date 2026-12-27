#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0+
import os
from pathlib import Path
import subprocess
import tempfile

here = Path(__file__).resolve().parent
overlay = here.parent / 'overlay'
with tempfile.TemporaryDirectory(prefix='mtch-host-') as work:
    exe = Path(work) / 'host'
    subprocess.run([os.environ.get('CC', 'cc'), '-std=c11', '-Wall', '-Wextra', '-Werror', '-O2',
                    '-DCONFIG_MOCHA_TOUCH_ACPI_SOURCE', '-I' + str(here / 'stubs'), '-I' + str(overlay),
                    '-I' + str(here.parents[1] / 'touch-platform'), here / 'host.c',
                    overlay / 'mocha_touch.c', overlay / 'mocha_touch_map.c', '-o', exe], check=True)
    for mode in ('state', 'mxt', 'good', 'missing', 'first', 'zero_va', 'bootfail', 'type', 'attr', 'ambiguous', 'collision', 'mutated', 'count'):
        subprocess.run([exe, mode], check=True)
