#!/usr/bin/python3 -B
"""Sign mochadisp.sys of ../display-modes-3 with a fresh one-release local development leaf. Host only: writes no card.

  sign.py --issue     ONLY after the owner has said "签名并写卡": sign once, write sign-receipt.json
  sign.py --verify    check the signed file and its input against sign-receipt.json again

The work is done by ../gpu-card-1/sign.py, which is not changed; here are only the other inputs. The key is only in memory, and no
certificate goes into any store: Windows takes the file only in test-signing mode, which the card has. The Direct3D half and the test
program run as ordinary programs and need no signature.
"""
import importlib.util
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
spec = importlib.util.spec_from_file_location('mocha_gpu_card_1_sign', TRIAD / 'gpu-card-1/sign.py')
gpu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gpu)
GPU_SHA = '5870a184d5ce33f98f8856ac83d88e69031333f0feb2f0835ec9a2530321b641'

gpu.__doc__ = __doc__
gpu.NAME, gpu.LABEL = 'mochadisp.sys', 'display-3'
gpu.DRIVER = TRIAD / 'display-modes-3'
gpu.UNSIGNED = ROOT / 'build/windows-triad-r7/display-modes-3' / gpu.NAME
gpu.RELEASE = ROOT / 'build/windows-triad-r7/gpu-card-3-release' / gpu.LABEL
gpu.CERT, gpu.RECEIPT = 'Mocha-Display-3-15035-LOCAL-DEV.cer', HERE / 'sign-receipt.json'
shared_describe = gpu.describe


def unsigned():
    """The file of build.py --write, which test/check.py was about."""
    built, checks = (json.loads((gpu.DRIVER / n).read_text()) for n in ('receipt.json', 'checks.json'))
    sha = gpu.digest(gpu.UNSIGNED)
    gpu.need(built['files'][gpu.NAME]['sha256'] == checks['driver'] == sha, 'not the file that was checked')
    return gpu.UNSIGNED.read_bytes(), sha


def describe():
    return dict(shared_describe(), sign_py_sha256=gpu.digest(__file__), shared_gpu_sign_py_sha256=GPU_SHA)


gpu.unsigned, gpu.describe = unsigned, describe

if __name__ == '__main__':
    gpu.need(gpu.digest(gpu.__file__) == GPU_SHA, 'unexpected ../gpu-card-1/sign.py')
    gpu.main()
