#!/usr/bin/env python3
"""Compile and run only the host SCM mocks. Do not retain the executable."""
import os
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
if __name__ == '__main__':
    with tempfile.TemporaryDirectory(dir=HERE, prefix='.scm-test-') as work:
        exe = Path(work) / 'test_scm'
        subprocess.run([os.environ.get('CC', 'cc'), '-std=c11', '-Wall', '-Wextra', '-Werror',
                        '-pedantic', '-O2', HERE / 'test_scm.c', '-o', exe], check=True)
        subprocess.run([exe], check=True)
