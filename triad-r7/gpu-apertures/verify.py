#!/usr/bin/python3
"""Build both WDDM components and replay the mapping lifecycle, offline and temporary."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
PREV = HERE.parent / 'gpu-start-resources'
sys.path.insert(0, str(PREV))
import check as build

API = ('MochaGpuAcquireApertures', 'MochaGpuGetApertureViews', 'MochaGpuReleaseApertures')
BSP = build.ROOT / 'gpu-r6/board/references'
PIN = '8e2ed51f321777d3e1f21d9d72effaa9420ddd4e'
FILES = ('drivers/gpu/nvgpu/gk20a/gk20a.c', 'drivers/gpu/nvgpu/gk20a/platform_gk20a_tegra.c',
         'arch/arm/mach-tegra/iomap.h', 'arch/arm/boot/dts/tegra124-soc.dtsi')


def board_source(aml):
    tree = json.loads((BSP / 'tree.json').read_bytes())
    build.need(tree['sha'] == PIN and not tree['truncated'], 'wrong board tree')
    entries = {e['path']:e for e in tree['tree'] if e['type'] == 'blob'}
    src = []; records = {}
    for f in FILES:
        b = (BSP / 'kernel' / f).read_bytes(); e = entries[f]
        blob = hashlib.sha1(b'blob ' + str(len(b)).encode() + bytes(1) + b).hexdigest()
        build.need(e['size'] == len(b) and e['sha'] == blob, 'wrong board file: '+f)
        src.append(b.decode()); records[f] = blob
    driver, platform, iomap, dts = src
    probe = driver.split('static int gk20a_init_support(struct platform_device *dev)')[1].split('static int gk20a_init_client')[0]
    build.need(probe.index('g->regs = gk20a_ioremap_resource(dev, GK20A_BAR0_IORESOURCE_MEM') <
               probe.index('g->bar1 = gk20a_ioremap_resource(dev, GK20A_BAR1_IORESOURCE_MEM') and
               all(x in driver for x in ('platform_get_resource(dev, IORESOURCE_MEM, i)',
               'devm_request_and_ioremap(&dev->dev, r)', 'iounmap(g->regs)', 'iounmap(g->bar1)')),
               'board probe or lifetime changed')
    for i, (base, length) in enumerate(aml['memory']):
        build.need(length == 16 * 1024**2 and f'0x{base:08x} 0x01000000' in dts and
                   re.search(rf'#define +TEGRA_GK20A_BAR{i}_BASE +0x{base:08x}\b', iomap) and
                   re.search(rf'#define +TEGRA_GK20A_BAR{i}_SIZE +SZ_16M\b', iomap) and
                   f'.end   = TEGRA_GK20A_BAR{i}_BASE + TEGRA_GK20A_BAR{i}_SIZE - 1' in platform,
                   'published resource disagrees with BSP aperture '+str(i))
    build.need('/* Used on ASIM only */' in platform, 'simulator-only mapping not identified')
    return {'commit':PIN, 'git_blobs':records}


def compile_pair(w):
    s0 = PREV / 'start_resources.c'; h0 = PREV / 'start_resources.h'; s1 = HERE / 'apertures.c'
    a = build.compile_unit(w, s0, 'resources.obj', [s0, h0]); b = build.compile_unit(w, s1, 'apertures.obj',
        [s1, HERE / 'apertures.h', h0])
    build.link_replay(w, ['resources.obj','apertures.obj'], API)
    imports = build.audit(w, 'resources.obj', API)
    build.audit(w, 'apertures.obj', API, [b'MochaGpuCollectStartResources'])
    return {**a,**b}, imports


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--json', action='store_true', help='full source and ABI report to stdout')
    args = ap.parse_args()
    from aperture_replay import run
    with tempfile.TemporaryDirectory(prefix='mocha-apertures-') as d:
        w = Path(d); aml = build.board(w); bsp = board_source(aml)
        kit, imports = compile_pair(w); target = build.check_target(imports, None)
        other = w / 'again'; other.mkdir(); compile_pair(other)
        for f in ('resources.obj','apertures.obj','replay.dll'):
            build.need((w / f).read_bytes() == (other / f).read_bytes(), 'not reproducible: '+f)
        obj = (w / 'apertures.obj').read_bytes(); tests = run(w / 'replay.dll', aml)
        report = {'board':aml,'bsp':bsp,'wdk':build.VER,'kit_inputs':kit, 'target_kernel':target,
                  'imports':imports, 'apertures_obj':{'machine':'ARMNT','bytes':len(obj),'sha256':build.sha(obj)},
                  'builds_identical':True,'tests':tests,'windows_ran':False,'mapped_real_hardware':False,
                  'sources':{p.name: build.sha(p.read_bytes()) for p in [HERE / 'apertures.c', HERE / 'apertures.h',
                  HERE / 'verify.py', HERE / 'aperture_replay.py', PREV / 'start_resources.c', PREV / 'start_resources.h',
                  PREV / 'check.py', PREV / 'replay.py']}}
        print(json.dumps(report if args.json else {k:report[k] for k in ('apertures_obj','builds_identical','tests')},indent=2))


if __name__ == '__main__':
    main()
