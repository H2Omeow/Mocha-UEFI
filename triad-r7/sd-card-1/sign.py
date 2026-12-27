#!/usr/bin/python3 -B
"""Sign mochasd3.sys of ../sd-speed-1 with a fresh one-release local development leaf. Host only: writes no card.

  sign.py --issue     ONLY after the owner has said that the driver goes on the card: sign once, write sign-receipt.json
  sign.py --verify    check the signed file and its input against sign-receipt.json again

The work is done by ../gpu-card-1/sign.py, which is not changed; here are only the other inputs. The key is only in memory, and no
certificate goes into any store: Windows takes the file only in test-signing mode, which the card has. The driver on the card so far
carries a signature of the same kind, from a leaf that is its own issuer.
"""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
spec = importlib.util.spec_from_file_location('mocha_gpu_card_1_sign', TRIAD / 'gpu-card-1/sign.py')
gpu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gpu)
GPU_SHA = '5870a184d5ce33f98f8856ac83d88e69031333f0feb2f0835ec9a2530321b641'

gpu.__doc__ = __doc__
gpu.NAME, gpu.LABEL = 'mochasd3.sys', 'sd-speed-1'
gpu.DRIVER = TRIAD / 'sd-speed-1'
gpu.UNSIGNED = ROOT / 'build/windows-triad-r7/sd-speed-1' / gpu.NAME
gpu.RELEASE = ROOT / 'build/windows-triad-r7/sd-card-1-release' / gpu.LABEL
gpu.CERT, gpu.RECEIPT = 'Mocha-SD-Speed-1-15035-LOCAL-DEV.cer', HERE / 'sign-receipt.json'


def unsigned():
    """The file of build.py --write, which check.py was about."""
    built, checks = (json.loads((gpu.DRIVER / n).read_text()) for n in ('receipt.json', 'check.json'))
    sha = gpu.digest(gpu.UNSIGNED)
    gpu.need(built['sha256'] == checks['driver_sha256'] == sha, 'not the file that was checked')
    return gpu.UNSIGNED.read_bytes(), sha


gpu.unsigned = unsigned


def describe():
    """As the shared one, but this driver has no latch file."""
    need, digest = gpu.need, gpu.digest
    import package
    data, sha = unsigned()
    der, signed = (gpu.RELEASE / gpu.CERT).read_bytes(), (gpu.RELEASE / gpu.NAME).read_bytes()
    pins = dict(line.split('  ')[::-1] for line in (gpu.RELEASE / 'SHA256SUMS').read_text().splitlines())
    need(pins == {n: digest(gpu.RELEASE / n) for n in (gpu.NAME, gpu.CERT)}, 'the release differs from SHA256SUMS')
    image = package.sip_hash(data, package.check_sys(gpu.NAME, data), 'sha256').hex()
    need(image == package.sip_hash(signed, package.check_sys(gpu.NAME, signed), 'sha256').hex(), 'the image changed during signing')
    with tempfile.TemporaryDirectory() as tmp:
        pem, copy = Path(tmp) / 'leaf.pem', Path(tmp) / gpu.NAME
        pem.write_bytes(package.x509.load_der_x509_certificate(der).public_bytes(package.serialization.Encoding.PEM))
        copy.write_bytes(signed)
        r = subprocess.run([package.SG, 'verify', '-ignore-cdp', '-CAfile', str(pem), '-time', str(int(package.GUEST_CLOCK.timestamp())),
                            '-require-leaf-hash', 'SHA256:' + package.sha(der), '-in', str(copy)], capture_output=True, text=True)
        need(r.returncode == 0, 'the signature does not verify: ' + (r.stdout + r.stderr)[-600:])
    return dict(label='离线', release=gpu.LABEL, directory=gpu.RELEASE.relative_to(ROOT).as_posix(),
                certificate=dict(package.cert_info(der, gpu.LABEL), file=gpu.CERT),
                drivers={gpu.NAME: dict(sha256=pins[gpu.NAME], unsigned_sha256=sha, image_hash_before_and_after_signing=image,
                                        **gpu.base.only_signed(data, signed))},
                shared_packer_sha256=gpu.base.PACKER_SHA, shared_sign_py_sha256=gpu.BASE_SHA, shared_gpu_sign_py_sha256=GPU_SHA, sign_py_sha256=digest(__file__),
                limits='Self-signed local development leaf; the private key existed only in memory during signing. Windows accepts '
                       'the file only in test-signing mode. The certificate is not to be added to any store of the card.')


gpu.describe = describe

if __name__ == '__main__':
    gpu.need(gpu.digest(gpu.__file__) == GPU_SHA, 'unexpected ../gpu-card-1/sign.py')
    gpu.main()
