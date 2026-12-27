#!/usr/bin/python3 -B
"""Sign SdhciEmmc.sys of ../emmc-1 with a fresh one-release local development leaf. Host only: writes no card.

  sign.py --issue     ONLY after the owner has said "签名并写卡": sign once, write sign-receipt.json
  sign.py --verify    check the signed file and its input against sign-receipt.json again
  sign.py --ready     signs nothing: is everything there that --issue needs?

The work is done by ../gpu-card-1/sign.py, which is not changed; here are only the other inputs. The key is only in memory, and no
certificate goes into any store: Windows takes the file only in test-signing mode, which the card has. The ACPI table needs no signature.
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
gpu.NAME, gpu.LABEL = 'SdhciEmmc.sys', 'emmc-1'
gpu.DRIVER = TRIAD / 'emmc-1'
gpu.UNSIGNED = ROOT / 'build/windows-triad-r7/emmc-1' / gpu.NAME
gpu.RELEASE = ROOT / 'build/windows-triad-r7/emmc-card-1-release' / gpu.LABEL
gpu.CERT, gpu.RECEIPT = 'Mocha-eMMC-15035-LOCAL-DEV.cer', HERE / 'sign-receipt.json'


class Json:
    """The shared program also asks the receipt of the driver for its latch, which this driver does not have."""
    dumps = staticmethod(json.dumps)

    @staticmethod
    def loads(text):
        d = json.loads(text)
        return dict(d, latch=None) if 'src_sha256' in d else d


gpu.json = Json
shared_describe = gpu.describe


def unsigned():
    """The file of build.py --write, which check.py and defects.py were about."""
    built, checks, defects = (json.loads((gpu.DRIVER / n).read_text()) for n in ('receipt.json', 'checks.json', 'defects.json'))
    sha = gpu.digest(gpu.UNSIGNED)
    gpu.need(built['files'][gpu.NAME]['sha256'] == checks['files_sha256'][gpu.NAME] == sha, 'not the file that was checked')
    gpu.need(built['src_sha256'] == defects['src_sha256'], 'the defects were tried on other sources')
    return gpu.UNSIGNED.read_bytes(), sha


def describe():
    d = dict(shared_describe(), sign_py_sha256=gpu.digest(__file__), shared_gpu_sign_py_sha256=GPU_SHA)
    d.pop('latch')
    return d


gpu.unsigned, gpu.describe = unsigned, describe

if __name__ == '__main__':
    gpu.need(gpu.digest(gpu.__file__) == GPU_SHA, 'unexpected ../gpu-card-1/sign.py')
    if sys.argv[1:] == ['--ready']:
        import package
        gpu.need(gpu.digest(gpu.base.__file__) == gpu.BASE_SHA and gpu.digest(gpu.base.PACKER) == gpu.base.PACKER_SHA, 'unexpected shared signing code')
        gpu.need(not gpu.RELEASE.exists() and not gpu.RECEIPT.exists(), 'this release was already issued')
        data, sha = unsigned()
        package.check_sys(gpu.NAME, data)
        print('ready to sign, not signed:', gpu.NAME, sha)
    else:
        gpu.main()
