#!/usr/bin/env python3
"""Verify fresh raw replay, ZIP-member parity and fail-closed input handling."""
import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
import warnings
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MEMBER = 'MochaPnP.exe'


def require(ok, why):
    if not ok:
        raise ValueError(why)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def run(*args, rejected=''):
    proc = subprocess.run([sys.executable, '-B', str(HERE / 'replay.py'), *map(str, args)],
                          capture_output=True, check=False)
    if rejected:
        require(proc.returncode != 0 and rejected.encode() in proc.stderr, proc.stderr.decode())
    else:
        require(proc.returncode == 0, proc.stderr.decode())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', type=Path, required=True, help='path to the frozen raw executable')
    parser.add_argument('--out', type=Path, help='NEW receipt path; default is stdout')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='inputs-', dir=HERE) as work:
        td = Path(work)
        # Preserve original basename so the input provenance compares byte for byte.
        require(args.exe.name == MEMBER, 'this comparison expects the canonical raw filename')
        repeat = td / 'raw-repeat.json'
        run('--exe', args.exe, '--out', repeat)
        ref = (HERE / 'raw.json').read_bytes()
        require(repeat.read_bytes() == ref, 'raw report does not reproduce identically')
        raw_before = args.exe.read_bytes()
        fixture = td / 'synthetic-delivery.zip'
        with zipfile.ZipFile(fixture, 'x') as z:
            z.writestr(zipfile.ZipInfo(MEMBER, date_time=(1980, 1, 1, 0, 0, 0)), raw_before)
        member_result = td / 'zip.json'
        run('--exe', fixture, '--member', MEMBER, '--out', member_result)
        delivered = json.loads(member_result.read_bytes())
        raw = json.loads(ref)
        provenance = delivered.pop('input')
        raw.pop('input')
        require(delivered == raw and provenance == {'kind': 'zip-member', 'archive': fixture.name,
                'archive_sha256': sha(fixture.read_bytes()), 'member': MEMBER}, 'member replay differs')
        target = td / 'negative.json'
        checks = []
        def rejected(label, *flags, why):
            run(*flags, '--out', target, rejected=why)
            require(not target.exists(), 'rejected input wrote a report')
            checks.append(label)
        rejected('missing_member', '--exe', fixture, '--member', 'absent.exe', why='exactly one member')
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            with zipfile.ZipFile(fixture, 'a') as z:
                z.writestr(zipfile.ZipInfo(MEMBER, date_time=(1980, 1, 1, 0, 0, 0)), raw_before)
        rejected('duplicate_member', '--exe', fixture, '--member', MEMBER, why='exactly one member')
        wrong = bytearray(raw_before)
        wrong[-1] ^= 1
        altered = td / 'changed.exe'
        altered.write_bytes(wrong)
        rejected('changed_raw_same_size', '--exe', altered, why='refusing bytes')
        bad_zip = td / 'changed-member.zip'
        with zipfile.ZipFile(bad_zip, 'x') as z:
            z.writestr(MEMBER, wrong)
        rejected('changed_member_same_size', '--exe', bad_zip, '--member', MEMBER, why='refusing bytes')
        # Refuse to overwrite a known-good report, including a second successful full replay.
        run('--exe', args.exe, '--out', repeat, rejected='FileExistsError')
        require(repeat.read_bytes() == ref and raw_before == args.exe.read_bytes(), 'input/report changed')
        receipt = {'raw_report_bit_identical': True, 'raw_report_sha256': sha(ref),
                   'exe_bytes': len(raw_before), 'exe_sha256': sha(raw_before),
                   'synthetic_zip_member_runs_match_raw_except_input_provenance': True,
                   'synthetic_fixture_provenance': provenance,
                   'fail_closed_before_execution_by_pinned_input_reader': checks,
                   'existing_output_not_overwritten': True,
                   'boundary': 'Temporary synthetic ZIP reader control only, not the final desktop ZIP or a Windows test.'}
    text = json.dumps(receipt, indent=2) + '\n'
    if args.out:
        with args.out.open('x', encoding='utf-8', newline='\n') as f:
            f.write(text)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
