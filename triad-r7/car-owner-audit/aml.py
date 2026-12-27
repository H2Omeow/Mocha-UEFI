#!/usr/bin/python3
"""Exercise only the archived SD method in ACPICA's host-memory region simulator."""
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
HELPER = HERE.parent/'gpu-pwr-resource/wire.py'
ACPIEXEC = ROOT/'.deps/acpica/usr/bin/acpiexec'
PROBE = ROOT/'build/mocha15035-storage/pio-1m/board-pe-details/init-control/region_probe.asl'
PRIOR = HERE.parent/'gpu-pwr-resource/receipt.json'
PINS = {HELPER:'642497090a5a8d3ae0f51656bb06c7ed3644a0571cc5da40c15fa42f78279685',
        ACPIEXEC:'1b6ef99994dd9bcace5aa570eb37e499a3fea6e388f1566f7fa4225884fe7bf6',
        PROBE:'a02afc67dd40d9c392038c491e84432e28a7011947d52d28fe3844c6fb03c2cc',
        PRIOR:'a89640a294a97d19285a5ecf34898118a40761ab8a0520735a96c2ae4a2dbed8'}
METHOD = r'\_SB.SDC3.MCKH'
SD_SOURCE = 0x600061bc
ACCESS = re.compile(r'^AcpiExec: SystemMemory (Read|Write)\s*:\s*Val ([0-9A-Fa-f]+) Addr ([0-9A-Fa-f]+) BitWidth ([0-9A-Fa-f]+) \[REGION: BaseAddr ([0-9A-Fa-f]+) Len ([0-9A-Fa-f]+)\]$', re.M)
VERSION = 'AML Execution/Debug Utility version 20230628'


def need(v, why):
    if not v:
        raise ValueError(why)


def pinned(path, expected):
    data = path.read_bytes()
    need(sha256(data).hexdigest() == expected, 'changed frozen input: '+str(path))
    return data


def execute(cwd, args, commands, verbose):
    flags = ['-di', '-to', '30'] + (['-vr'] if verbose else [])
    result = subprocess.run([ACPIEXEC, *flags, '-b', ';'.join(commands), *args], cwd=cwd,
                            env={'LC_ALL':'C','TZ':'UTC'}, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=60, check=True)
    text = result.stdout.decode('ascii')
    need(VERSION in text and '2 ACPI AML tables successfully acquired and loaded' in text and
         'ACPI: No outstanding allocations' in text and 'ACPI Error' not in text and 'failed with' not in text,
         'interpreter rejected the fixture: '+text[-800:])
    return text


def returned(text, name):
    block = re.search(r'^Evaluating '+re.escape(name)+r'\s*$\n(.*?)^Evaluation of '+re.escape(name)+
                      r' returned object [^\n]*\n\s*\[Integer\] = ([0-9a-fA-F]+)', text, re.M|re.S)
    need(block is not None, 'missing method return: '+name+' '+text[-380:])
    return block.group(1), int(block.group(2),16)


def observation(text, name, ops, word):
    block, value = returned(text, name)
    rows = [(op,*(int(x,16) for x in fields)) for op,*fields in ACCESS.findall(block)]
    need(rows == [(op,word,SD_SOURCE,32,SD_SOURCE,4) for op in ops]
         and block.count('AcpiExec:') == len(rows), 'unexpected acquired addresses/values: '+repr(rows))
    return value


def run(work: Path) -> dict:
    sources = {p:pinned(p,h) for p,h in PINS.items()}
    prior = json.loads(sources[PRIOR])
    wire = SimpleNamespace(**runpy.run_path(str(HELPER)))
    inputs = {p:wire.pinned(p) for p in wire.PINS}
    clock = json.loads(inputs[wire.CLOCK])['native']; pll = clock['root']; gpu = clock['clock']
    need((pll['car_offset'],gpu['car_offset'],clock['consumers']['lookup']['pwr']) == (0xa0,0x67c,'pll_p_out5')
         and pll['accepted_fixed_hz'] == [204000000,216000000,408000000], 'wrong clock reference')
    seeds = (0,1,2,4,6,0xff,0x1fffff06,0x20000006,0xe0000006)
    with TemporaryDirectory(prefix='sd-clock-method-',dir=work) as tmp:
        scratch = Path(tmp)
        boards = wire.frozen(scratch, inputs)
        need(boards==prior['wire']['evidence'], 'reconstructed boards differ from prior byte-for-byte verification')
        probe = wire.compile_asl(scratch/'host-only',sources[PROBE]); probe_file = scratch/'host-only/wire.aml'
        result = {}
        for label in ('original','split'):
            dsdt = scratch/(label+'-dsl')/'wire.aml'
            need(sha256(dsdt.read_bytes()).hexdigest()==boards[label]['dsdt_sha256'], 'wrong interpreter input')
            args = [dsdt,probe_file]
            text = execute(scratch,args,['evaluate SWEE 0','evaluate SWEE 1'],False)
            sweep = [int(n,16) for n in re.findall(r'^\s*\[Integer\] = ([A-Fa-f0-9]+)$',text,re.M)]
            need(sweep == [2048,0], 'all-source sweep or deliberately wrong expectation did not discriminate')
            cases = []
            for seed in seeds:
                trace = execute(scratch,args,[f'evaluate TCLK 0x{seed:x}','evaluate '+METHOD],True)
                expected = 0 if seed>>29 else 816000000//((seed&255)+2)
                seeded = observation(trace,r'\TCLK',['Write','Read'],seed)
                actual = observation(trace,METHOD,['Read'],seed)
                need(seeded == actual == expected, f'{label} MCKH disagrees for {seed:#x}')
                cases.append(dict(seed_word=hex(seed),sd_report_hz=actual))
            result[label] = dict(dsdt_sha256=boards[label]['dsdt_sha256'],sweep_cases=sweep[0],
                                 first_mismatch_wrong_oracle=sweep[1],witnesses=cases,
                                 accesses_per_direct_call=[dict(op='read',address=hex(SD_SOURCE),bits=32)])
    need(result['original']['witnesses']==result['split']['witnesses'], 'SD behavior changed with AUD0 split')
    report = next(r['sd_report_hz'] for r in result['original']['witnesses'] if r['seed_word']=='0x6')
    comparisons = {}
    for name in ('default_12','override_204','override_216','off'):
        state = pll['cases'][name]; hz = state['configured_hz']; on = state['root_on']
        comparisons[name] = dict(pllp_base_word=hex(state['base_word']), model_pllp_hz=hz, model_pllp_on=on,
                                 sd_source_word='0x6', aml_report_hz=report,
                                 modeled_sd_configured_hz=hz*2//8, frequency_measured=False)
    need(report==102000000 and comparisons['override_204']['modeled_sd_configured_hz']==51000000 and
         comparisons['override_216']['modeled_sd_configured_hz']==54000000 and not comparisons['off']['model_pllp_on'],
         'parent assumption controls no longer discriminate')
    return dict(tables=result, method=METHOD, probe_sha256=sha256(probe).hexdigest(),
                source_pins={str(p.relative_to(ROOT)):v for p,v in PINS.items()},
                sd_source_address=hex(SD_SOURCE),pllp_base_address=hex(0x60006000+pll['car_offset']),
                gpu_pwr_address=hex(0x60006000+gpu['car_offset']), parent_comparisons=comparisons,
                host_simulation=True, hardware_io=False,
                scope='Packaged AML reads only the SD divider/source word. Parent cases come from a separately '
                      'verified native model, not injected or measured on the board. This method is not a GPU provider.')


if __name__ == '__main__':
    with TemporaryDirectory() as scratch:
        print(json.dumps(run(Path(scratch)),indent=2,sort_keys=True))
