#!/usr/bin/python3
"""Build and sign an ARMNT WDM load witness. Keep private material only in scratch."""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'touch-platform'))
from verify_wdk import INCLUDES, KIT, verified_inputs


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def win(path):
    return 'Z:' + str(path).replace('/', chr(92))


def certificate(scratch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    identity = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Mocha disposable WDM test')])
    # The historical guest RTC and the host signing tool both check validity.
    start = dt.datetime(2017, 2, 28, tzinfo=dt.timezone.utc)
    end = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)
    cert = (x509.CertificateBuilder().subject_name(identity).issuer_name(identity)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(start).not_valid_after(end)
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
            .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CODE_SIGNING]), False)
            .sign(key, hashes.SHA256()))
    password = secrets.token_hex(20).encode('ascii')
    encryption = (serialization.PrivateFormat.PKCS12.encryption_builder().kdf_rounds(4000)
                  .key_cert_algorithm(pkcs12.PBES.PBESv1SHA1And3KeyTripleDESCBC)
                  .hmac_hash(hashes.SHA1()).build(password))
    pfx = scratch / 'witness.pfx'
    pfx.write_bytes(pkcs12.serialize_key_and_certificates(b'Mocha disposable test', key, cert, None, encryption))
    return cert, pfx, password


def build(output):
    verified_inputs()
    output.mkdir(parents=True, exist_ok=False)
    tool = ROOT / '.deps/wdk-rs5-catalog/x64/signtool.exe'
    if digest(tool) != 'f450fbe2244566c3eb2d20b61f18a57d2ac63d25dbef6f8209aae49eadee33dd':
        raise ValueError('unexpected SignTool executable')
    vc = KIT / 'VC/14.15.26726/bin/Hostx64'
    with tempfile.TemporaryDirectory(prefix='mocha-wdm-sign-', dir='/tmp') as temp:
        work = Path(temp)
        kit = work / 'kit'
        kit.symlink_to(KIT, target_is_directory=True)
        (work / 'probe.c').symlink_to(HERE / 'probe.c')
        xdg = work / 'xdg'
        (xdg / 'applications').mkdir(parents=True)
        env = dict(os.environ, WINEPREFIX=str(work / 'wine'), WINEARCH='win64', WINEDEBUG='-all',
                   WINEPATH=win(vc / 'arm') + ';' + win(vc / 'x64'), WINEESYNC='0',
                   WINEDLLOVERRIDES='mscoree,mshtml,winemenubuilder.exe=', VSLANG='1033',
                   XDG_DATA_HOME=str(xdg), XDG_CACHE_HOME=str(work / 'cache'))
        def invoke(*args):
            return subprocess.run([str(a) for a in args], cwd=work, env=env, check=False,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=100)
        try:
            flags = ['/nologo', '/c', '/TC', '/kernel', '/GS', '/guard:cf', '/Gy', '/O1', '/D_ARM_=1',
                     '/D_WIN32_WINNT=0x0A00', '/DNTDDI_VERSION=0x0A000002', '/DNDEBUG']
            cl = invoke('wine', vc/'arm/cl.exe', *flags, *['/I' + win(kit / p) for p in INCLUDES],
                        '/Foprobe.obj', 'probe.c')
            if cl.returncode:
                raise RuntimeError(cl.stdout.decode(errors='replace'))
            link = invoke('wine', vc/'arm/link.exe', '/nologo', '/machine:arm', '/driver', '/subsystem:native,10.0',
                          '/entry:GsDriverEntry', '/nodefaultlib', '/opt:ref', '/dynamicbase', '/nxcompat',
                          '/guard:cf', '/integritycheck', '/Brepro', '/out:probe.sys', 'probe.obj',
                          '/libpath:' + win(kit / 'Lib/10.0.17763.0/km/arm'), 'ntoskrnl.lib',
                          'hal.lib', 'bufferoverflowfastfailk.lib', 'cfg_support_v1.lib', 'libcntpr.lib')
            if link.returncode:
                raise RuntimeError(link.stdout.decode(errors='replace'))
            image = work / 'probe.sys'
            unsigned = digest(image)
            cert, pfx, password = certificate(work)
            (output / 'test.cer').write_bytes(cert.public_bytes(serialization.Encoding.DER))
            (work / 'public.pem').write_bytes(cert.public_bytes(serialization.Encoding.PEM))
            sign = invoke('wine', tool, 'sign', '/v', '/fd', 'SHA256', '/f', win(pfx), '/p',
                          password.decode('ascii'), 'probe.sys')
            (output / 'signtool.txt').write_bytes(sign.stdout)
            if sign.returncode:
                raise RuntimeError('SignTool exited %d: %s' % (sign.returncode, sign.stdout.decode(errors='replace')))
            ossl = ROOT / '.deps/windows-tools/sysroot/usr/bin/osslsigncode'
            check = invoke(ossl, 'verify', '-CAfile', work / 'public.pem', '-in', image)
            (output / 'authenticode.txt').write_bytes(check.stdout)
            if check.returncode:
                raise RuntimeError(check.stdout.decode(errors='replace'))
            shutil.copyfile(image, output / 'probe.sys')
            result = {'unsigned_sha256': unsigned, 'signed_sha256': digest(image), 'test_cer_sha256': digest(output / 'test.cer'),
                      'signtool_sha256': digest(tool), 'signature': 'SHA256 Authenticode, disposable self-signed RSA-2048',
                      'timestamp': None, 'source_sha256': digest(HERE / 'probe.c')}
            (output / 'build.json').write_text(json.dumps(result, indent=2) + chr(10))
            print(json.dumps(result), flush=True)
        finally:
            subprocess.run(['wineserver', '-k'], env=env, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('new_directory', type=Path)
    build(p.parse_args().new_directory.resolve())
