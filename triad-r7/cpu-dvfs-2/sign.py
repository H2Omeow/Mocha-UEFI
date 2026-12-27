#!/usr/bin/python3 -B
"""Sign the second mochacpu.sys with a fresh one-release local development leaf. Host only: writes no card.

  sign.py --issue     ONLY after the owner has said "签名并写卡" for this step: sign once, write sign-receipt.json
  sign.py --verify    check the signed file and its input against sign-receipt.json again
  sign.py --ready     signs nothing: is everything there that --issue needs?

The work is done by ../cpu-dvfs-1/sign.py and ../gpu-card-1/sign.py, which are not changed; here are only the other inputs.
"""
import hashlib
import importlib.util
from pathlib import Path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
FIRST, FIRST_SHA = HERE.parent / 'cpu-dvfs-1/sign.py', '0b622b8cc6308560a670554f8c0b1af83d3cfa6af0ab408abbbeb442d8340335'
if hashlib.sha256(FIRST.read_bytes()).hexdigest() != FIRST_SHA:
    raise SystemExit('FAIL: unexpected ../cpu-dvfs-1/sign.py')
spec = importlib.util.spec_from_file_location('mocha_cpu_1_sign', FIRST)
one = importlib.util.module_from_spec(spec)
spec.loader.exec_module(one)
gpu, first_describe = one.gpu, one.describe

gpu.__doc__ = __doc__
one.HERE = gpu.DRIVER = HERE
gpu.LABEL = 'cpu-2'
gpu.UNSIGNED = one.ROOT / 'build/windows-triad-r7/cpu-dvfs-2' / gpu.NAME
gpu.RELEASE = one.ROOT / 'build/windows-triad-r7/cpu-dvfs-2-release' / gpu.LABEL
gpu.RECEIPT = HERE / 'sign-receipt.json'
gpu.describe = lambda: dict(first_describe(), sign_py_sha256=gpu.digest(__file__), first_sign_py_sha256=FIRST_SHA)

if __name__ == '__main__':
    gpu.need(gpu.digest(gpu.__file__) == one.GPU_SHA, 'unexpected ../gpu-card-1/sign.py')
    if sys.argv[1:] == ['--ready']:
        import package
        gpu.need(gpu.digest(gpu.base.__file__) == gpu.BASE_SHA and gpu.digest(gpu.base.PACKER) == gpu.base.PACKER_SHA, 'unexpected shared signing code')
        gpu.need(not gpu.RELEASE.exists() and not gpu.RECEIPT.exists(), 'this release was already issued')
        data, sha = one.unsigned()
        package.check_sys(gpu.NAME, data)
        print('ready to sign, not signed:', gpu.NAME, sha)
    else:
        gpu.main()
