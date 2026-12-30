#!/usr/bin/python3 -B
"""Build mochaum.dll, the Direct3D half of the Windows driver for the Tegra K1's GK20A. Host only: signs nothing, writes no card.

The compiler for the GPU's programs, the driver for its 3D class and the Direct3D 10 front end are Mesa 24.3.4 (MIT), from
.deps/mesa-24.3.4, which stays as it was released. mesa.patch holds what is changed in it; um/ is our own part.

--work DIR   keeps the intermediate files there and compiles again only what changed.
--write      puts the results in build/windows-triad-r7/gpu-direct3d-10 and creates receipt.json, once each.
--verify     builds everything again and compares with both.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MESA = ROOT / '.deps/mesa-24.3.4/src-tree'
KIT = ROOT / '.deps/wdk-rs5'
SDK = ROOT / '.deps/sdk-rs5-um'
LLVM = ROOT / 'desktop/.build/tools/usr'
OUT = ROOT / 'build/windows-triad-r7/gpu-direct3d-10'
SHIPPED = ('mochaum.dll', 'mochad3d.exe', 'mochaum.map')
RECEIPT = HERE / 'receipt.json'
WORKERS = 6

TARGET = '--target=thumbv7-pc-windows-msvc'
FLAGS = [TARGET, '-fms-extensions', '-fms-compatibility-version=19.15', '-O2', '-ffunction-sections', '-fdata-sections',
         '-fno-math-errno', '-fno-strict-aliasing', '-fno-exceptions', '-w', '-Werror=implicit-function-declaration',
         '-Werror=return-type', '-Werror=incompatible-pointer-types', '-Werror=int-conversion',
         '-D_ARM_=1', '-D_WIN32_WINNT=0x0A00', '-DWINVER=0x0A00', '-DNTDDI_VERSION=0x0A000003',
         '-D_ARM_WINAPI_PARTITION_DESKTOP_SDK_AVAILABLE=1', '-DD3D_UMD_INTERFACE_VERSION=0x700A',
         '-D_WINDOWS', '-DWIN32_LEAN_AND_MEAN', '-DVC_EXTRALEAN', '-DNOMINMAX', '-D_USE_MATH_DEFINES',
         '-D_CRT_SECURE_NO_WARNINGS', '-D_CRT_SECURE_NO_DEPRECATE', '-D_CRT_NONSTDC_NO_WARNINGS', '-D_SCL_SECURE_NO_WARNINGS',
         '-D_ALLOW_KEYWORD_MACROS', '-D_HAS_EXCEPTIONS=0', '-DNDEBUG',
         '-DWINDOWS_NO_FUTEX', '-DNO_FORMAT_ASM', '-DHAVE_QSORT_S=1', '-D__STDC_CONSTANT_MACROS', '-D__STDC_FORMAT_MACROS', '-D__STDC_LIMIT_MACROS',
         '-DPACKAGE_VERSION="24.3.4"', '-DPACKAGE_BUGREPORT=""', '-DMESA_DEBUG=0', '-DBUILT_WITH_ASAN=0', '-DTHREAD_SANITIZER=0',
         '-DLLVM_AVAILABLE=0', '-DDRAW_LLVM_AVAILABLE=0', '-DGALLIVM_USE_ORCJIT=0', '-DAMD_LLVM_AVAILABLE=0',
         '-DHAVE_STRUCT_TIMESPEC', '-DUSE_GCC_ATOMIC_BUILTINS', '-DGALLIUM_NOUVEAU', '-DHAVE_OPENGL=0', '-DHAVE_OPENGL_ES_1=0', '-DHAVE_OPENGL_ES_2=0',
         *(f'-DHAVE___BUILTIN_{b}' for b in ('BSWAP32 BSWAP64 CLZ CLZLL CTZ EXPECT FFS FFSLL POPCOUNT POPCOUNTLL TYPES_COMPATIBLE_P '
                                             'UNREACHABLE').split()),
         *(f'-DHAVE_FUNC_ATTRIBUTE_{a}' for a in 'CONST FLATTEN MALLOC PURE UNUSED WARN_UNUSED_RESULT'.split())]
C = ['-std=gnu11']
CXX = ['-std=c++17', '-fno-rtti', '-fno-threadsafe-statics']

# ---------------------------------------------------------------------------------------- what of Mesa is compiled

UTIL = '''bitscan blob crc32 dag disk_cache double fast_idiv_by_const half_float hash_table helpers u_idalloc log memstream mesa-sha1
mesa-blake3 os_time os_file os_misc u_process rwlock sha1/sha1 ralloc rand_xor rb_tree register_allocate rgtc set
simple_mtx slab softfloat sparse_array string_buffer strtod u_atomic u_call_once u_dynarray u_hash_table u_queue u_thread u_vector
u_math u_mm u_debug u_cpu_detect u_printf u_worklist vma cnd_monotonic thread_sched blake3/blake3 blake3/blake3_dispatch
blake3/blake3_portable format/u_format format/u_format_bptc format/u_format_etc format/u_format_fxt1 format/u_format_latc
format/u_format_other format/u_format_rgtc format/u_format_s3tc format/u_format_yuv format/u_format_zs'''
GALLIUM = '''cso_cache/cso_cache cso_cache/cso_context cso_cache/cso_hash indices/u_primconvert tgsi/tgsi_aa_point tgsi/tgsi_build
tgsi/tgsi_dump tgsi/tgsi_dynamic_indexing tgsi/tgsi_from_mesa tgsi/tgsi_info tgsi/tgsi_iterate tgsi/tgsi_lowering tgsi/tgsi_parse
tgsi/tgsi_sanity tgsi/tgsi_scan tgsi/tgsi_strings tgsi/tgsi_text tgsi/tgsi_transform tgsi/tgsi_ureg tgsi/tgsi_util
translate/translate translate/translate_cache translate/translate_generic util/u_bitmask util/u_blitter util/u_cache
util/u_debug_describe util/u_debug_refcnt util/u_draw util/u_draw_quad util/u_dump_defines util/u_dump_state util/u_framebuffer
util/u_gen_mipmap util/u_handle_table util/u_helpers util/u_index_modify util/u_prim util/u_prim_restart util/u_resource
util/u_sample_positions util/u_sampler util/u_screen util/u_simple_shaders util/u_split_draw util/u_suballoc util/u_surface
util/u_texture util/u_threaded_context util/u_tile util/u_transfer util/u_transfer_helper util/u_upload_mgr util/u_vbuf util/u_vertex_state_cache
nir/tgsi_to_nir nir/nir_draw_helpers'''
NOUVEAU = '''nouveau_buffer nouveau_fence nouveau_heap nouveau_mm nouveau_screen nv50/nv50_compute nv50/nv50_context
nv50/nv50_formats nv50/nv50_miptree nv50/nv50_program nv50/nv50_push nv50/nv50_query nv50/nv50_query_hw nv50/nv50_query_hw_metric
nv50/nv50_query_hw_sm nv50/nv50_resource nv50/nv50_screen nv50/nv50_shader_state nv50/nv50_state nv50/nv50_state_validate
nv50/nv50_surface nv50/nv50_tex nv50/nv50_transfer nv50/nv50_vbo
nvc0/qmda0c0 nvc0/qmdc0c0 nvc0/qmdc3c0 nvc0/nvc0_compute nvc0/nvc0_context nvc0/nvc0_formats nvc0/nvc0_miptree nvc0/nvc0_program
nvc0/nvc0_query nvc0/nvc0_query_hw nvc0/nvc0_query_hw_metric nvc0/nvc0_query_hw_sm nvc0/nvc0_query_sw nvc0/nvc0_resource
nvc0/nvc0_screen nvc0/nvc0_shader_state nvc0/nvc0_state nvc0/nvc0_state_validate nvc0/nvc0_surface nvc0/nvc0_tex
nvc0/nvc0_transfer nvc0/nvc0_vbo nvc0/nvc0_vbo_translate nvc0/nve4_compute'''
CODEGEN = '''nv50_ir nv50_ir_bb nv50_ir_build_util nv50_ir_emit_nv50 nv50_ir_from_nir nv50_ir_graph nv50_ir_lowering_helper
nv50_ir_lowering_nv50 nv50_ir_peephole nv50_ir_print nv50_ir_ra nv50_ir_serialize nv50_ir_ssa nv50_ir_target nv50_ir_target_nv50
nv50_ir_util nv50_ir_emit_gv100 nv50_ir_emit_gk110 nv50_ir_emit_gm107 nv50_ir_emit_nvc0 nv50_ir_lowering_gv100
nv50_ir_lowering_gm107 nv50_ir_lowering_nvc0 nv50_ir_target_gv100 nv50_ir_target_gm107 nv50_ir_target_nvc0'''
FRONT = '''Device.cpp Draw.cpp Format.cpp InputAssembly.cpp OutputMerger.cpp Query.cpp
Rasterizer.cpp Resource.cpp Shader.cpp ShaderDump.cpp ShaderParse.c ShaderTGSI.c'''

NOT_NIR = set()


def mesa_sources(tree):
    out = []
    add = lambda folder, names, ext='.c': out.extend(folder + '/' + (n if n.endswith(('.c', '.cpp')) else n + ext) for n in names.split())
    add('src/util', UTIL)
    add('src/c11/impl', 'time threads_win32')
    add('src/compiler', 'glsl_types shader_enums')
    out += sorted(f'src/compiler/nir/{f.name}' for f in (tree / 'src/compiler/nir').glob('*.c') if f.stem not in NOT_NIR)
    add('src/gallium/auxiliary', GALLIUM)
    add('src/gallium/drivers/nouveau', NOUVEAU)
    add('src/nouveau/codegen', CODEGEN, '.cpp')
    add('src/gallium/frontends/d3d10umd', FRONT)
    return out


CLASSES = 'cl902d cl9039 cl906f cl9097 cl90b5 cl90c0 cla040 cla0b5 cla097 cla140 cla297 clb097 clb0c0 clb197 clb1c0 clc097 clc1b5 ' \
          'cla0c0 clc0c0 clc397 clc3c0 clc597 clc5c0 clc697 clc6c0 clc797 clc7c0'.split()
# output, program, arguments ('>' = the program writes to its standard output)
GENERATED = [
    ('util/format/u_format_gen.h', 'util/format/u_format_table.py', ['util/format/u_format.yaml', '--enums'], '>'),
    ('util/format/u_format_pack.h', 'util/format/u_format_table.py', ['util/format/u_format.yaml', '--header'], '>'),
    ('util/format/u_format_table.c', 'util/format/u_format_table.py', ['util/format/u_format.yaml'], '>'),
    ('util/format_srgb.c', 'util/format_srgb.py', [], '>'),
    ('gallium/auxiliary/indices/u_indices_gen.c', 'gallium/auxiliary/indices/u_indices_gen.py', ['@'], ''),
    ('compiler/builtin_types.h', 'compiler/builtin_types_h.py', ['@'], ''),
    ('compiler/builtin_types.c', 'compiler/builtin_types_c.py', ['@'], ''),
    ('compiler/ir_expression_operation.h', 'compiler/glsl/ir_expression_operation.py', ['enum'], '>'),
    ('compiler/nir/nir_builder_opcodes.h', 'compiler/nir/nir_builder_opcodes_h.py', [], '>'),
    ('compiler/nir/nir_constant_expressions.c', 'compiler/nir/nir_constant_expressions.py', [], '>'),
    ('compiler/nir/nir_opcodes.h', 'compiler/nir/nir_opcodes_h.py', [], '>'),
    ('compiler/nir/nir_opcodes.c', 'compiler/nir/nir_opcodes_c.py', [], '>'),
    ('compiler/nir/nir_opt_algebraic.c', 'compiler/nir/nir_opt_algebraic.py', ['--out', '@'], ''),
    ('compiler/nir/nir_intrinsics.h', 'compiler/nir/nir_intrinsics_h.py', ['--outdir', '@@'], ''),
    ('compiler/nir/nir_intrinsics_indices.h', 'compiler/nir/nir_intrinsics_indices_h.py', ['--outdir', '@@'], ''),
    ('compiler/nir/nir_intrinsics.c', 'compiler/nir/nir_intrinsics_c.py', ['--outdir', '@@'], ''),
    *((f'nouveau/headers/nv_push_{c}.h', 'nouveau/headers/class_parser.py',
       ['--in-h', f'nouveau/headers/nvidia/classes/{c}.h', '--out-h', '@', '--out-c', '@c'], '') for c in CLASSES),
]


def need(ok, message):
    if not ok:
        raise SystemExit('FAIL: ' + message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def tool(name, *args, cwd=None, check=True):
    env = dict(os.environ, LD_LIBRARY_PATH=f"{LLVM / 'lib/x86_64-linux-gnu'}:{LLVM / 'lib/llvm-18/lib'}")
    done = subprocess.run([str(LLVM / 'bin' / name), *map(str, args)], env=env, cwd=cwd, capture_output=True, text=True)
    if check and done.returncode:
        raise SystemExit(f'FAIL: {name}: {done.stderr[-6000:]}{done.stdout[-3000:]}')
    return done


def put(path, data):
    """Writes only what is different, so that nothing is compiled twice for nothing."""
    if not path.exists() or path.read_bytes() != data:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def patched():
    """The files that mesa.patch changes, as they are afterwards."""
    patch = HERE / 'mesa.patch'
    if not patch.exists() or not patch.stat().st_size:
        return {}
    names = [l.split()[1][2:] for l in patch.read_text().splitlines() if l.startswith('+++ ')]
    with tempfile.TemporaryDirectory() as t:
        for n in names:
            if (MESA / n).exists():
                (Path(t) / n).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(MESA / n, Path(t) / n)
        done = subprocess.run(['patch', '-p1', '-s', '--no-backup-if-mismatch', '-i', str(patch)], cwd=t, capture_output=True, text=True)
        need(not done.returncode, 'mesa.patch: ' + done.stdout + done.stderr)
        return {n: (Path(t) / n).read_bytes() for n in names}


def prepare(work):
    """tree/: Mesa as it is compiled; gen/: what its programs make."""
    tree, gen = work / 'tree', work / 'gen'
    new = patched()
    keep = set()
    for f in sorted(p for d in ('include', 'src') for p in (MESA / d).rglob('*') if p.is_file()):
        n = str(f.relative_to(MESA))
        keep.add(n)
        if n not in new:
            put(tree / n, f.read_bytes())
    for n, data in new.items():
        put(tree / n, data)
    env = dict(os.environ, PYTHONPATH=':'.join(str(tree / 'src' / d) for d in ('util/format', 'compiler/nir', 'compiler')),
               PYTHONDONTWRITEBYTECODE='1', PYTHONHASHSEED='0')

    def make(job):
        output, program, args, stdout = job
        to, src = gen / 'src' / output, tree / 'src'
        to.parent.mkdir(parents=True, exist_ok=True)
        inputs = [src / program, *(src / a for a in args if '/' in a), *sorted((src / program).parent.glob('*.py'))]
        stamp = to.with_suffix(to.suffix + '.stamp')
        mark = sha(b''.join(p.read_bytes() for p in inputs) + repr(args).encode())
        if stamp.exists() and stamp.read_text() == mark and to.exists():
            return
        swap = {'@': str(to), '@@': str(to.parent), '@c': str(to.with_suffix('.c'))}
        done = subprocess.run([sys.executable, str(src / program), *(swap.get(a, str(src / a) if '/' in a else a) for a in args)],
                              env=env, capture_output=True)
        need(not done.returncode, f'{program}: {done.stderr.decode()[-3000:]}')
        if stdout:
            put(to, done.stdout)
        need(to.exists(), f'{program} made no {output}')
        stamp.write_text(mark)

    with ThreadPoolExecutor(WORKERS) as pool:
        list(pool.map(make, GENERATED))
    return tree, gen


def headers():
    return [SDK / 'vc', KIT / 'VC/14.15.26726/include', SDK / 'ucrt', SDK / 'um', KIT / 'Include/10.0.17763.0/shared']


def overlay(work):
    """The kit's headers include each other without minding upper and lower case."""
    path = work / 'case.json'
    extra = {'d3dkmthk.h': KIT / 'Include/10.0.17763.0/km/d3dkmthk.h'}
    listing = lambda d: [{'type': 'file', 'name': f.name, 'external-contents': str(f)} for f in sorted(d.iterdir()) if f.is_file()] + \
        ([{'type': 'file', 'name': n, 'external-contents': str(f)} for n, f in extra.items()] if d == SDK / 'um' else [])
    put(path, json.dumps({'version': 0, 'case-sensitive': False, 'roots': [
        {'type': 'directory', 'name': str(d), 'contents': listing(d)} for d in headers()]}).encode())
    return ['-nostdinc', '-ivfsoverlay', str(path)] + [x for d in headers() for x in ('-isystem', str(d))]


INCLUDES = '''include include/winddk src src/util src/util/format src/compiler src/compiler/nir src/gallium/include src/gallium/auxiliary src/gallium/drivers
src/gallium/drivers/nouveau src/gallium/drivers/nouveau/nvc0 src/gallium/winsys src/nouveau src/nouveau/headers
src/nouveau/headers/nvidia/classes src/nouveau/codegen src/gallium/winsys/nouveau/drm src/nouveau/drm src/gallium/frontends/d3d10umd src/mapi src/mesa'''.split()


def fresh(obj, mark):
    """Is obj still what this command makes of the files that it was made of?"""
    note = obj.with_suffix('.json')
    if not obj.exists() or not note.exists():
        return False
    old = json.loads(note.read_text())
    return old['mark'] == mark and all(os.path.exists(f) and os.stat(f).st_mtime_ns == t for f, t in old['files'])


def compile_one(job):
    work, source, obj, flags = job
    mark = sha(repr((str(source), flags)).encode())
    if fresh(obj, mark):
        return None
    obj.parent.mkdir(parents=True, exist_ok=True)
    dep = obj.with_suffix('.d')
    done = tool('clang-18', *flags, '-MD', '-MF', dep, '-c', source, '-o', obj, cwd=work, check=False)
    if done.returncode:
        lines = done.stderr.splitlines()
        at = [i for i, l in enumerate(lines) if ' error: ' in l]
        return f'{len(at)} in {source}: ' + ' | '.join(lines[i] for i in at[:3])
    files = [f for f in dep.read_text().replace('\\\n', ' ').replace('\\ ', '\0').split()[1:]]
    files = [f.replace('\0', ' ') for f in files]
    files = [f if os.path.isabs(f) else str(work / f) for f in files]
    obj.with_suffix('.json').write_text(json.dumps({'mark': mark, 'files': [(f, os.stat(f).st_mtime_ns) for f in files if os.path.exists(f)]}))
    return None


def compile_all(work, sources, extra=()):
    kit = overlay(work)
    inc = [x for i in INCLUDES for root in ('tree', 'gen') if (work / root / i).is_dir() for x in ('-I', f'{root}/{i}')] + \
        ['-include', 'arguments.h', '-I', str(HERE / 'um/compat'), '-I', str(HERE / 'um'), '-I', str(HERE.parent / 'gpu-windows-driver-4')]
    jobs = []
    for s in sources:
        own = Path(s).is_absolute()
        obj = work / 'obj' / ((Path(s).name if own else s) + '.obj')
        base = FLAGS + (CXX if str(s).endswith('.cpp') else C)
        jobs.append((work, s, obj, [*base, *extra, *inc, *kit]))
    with ThreadPoolExecutor(WORKERS) as pool:
        errors = [e for e in pool.map(compile_one, jobs) if e]
    return [j[2] for j in jobs], errors


def sources(tree, gen):
    made = [f'gen/src/{o}' for o, *_ in GENERATED if o.endswith('.c')]
    return [f'tree/{s}' for s in mesa_sources(tree)] + made + sorted(str(f) for f in (HERE / 'um').glob('*.c*'))


def imports(work, names):
    """Import libraries for the parts of Windows that this list names."""
    libs = []
    dll = None
    wanted = {}
    for line in names.read_text().splitlines():
        line = line.split('#')[0].strip()
        if line.endswith(':'):
            dll = wanted.setdefault(line[:-1], [])
        elif line:
            dll += line.split()
    for name, functions in wanted.items():
        text = work / 'lib' / names.parent.name / (name + '.def')
        put(text, ('LIBRARY ' + name + '\nEXPORTS\n' + ''.join(f'  {f}\n' for f in sorted(set(functions)))).encode())
        lib = text.with_suffix('.lib')
        tool('lld-link-18', '/lib', '/machine:arm', f'/def:{text}', f'/out:{lib}')
        libs.append(lib)
    return libs


def link(work, objects, bare=False):
    put(work / 'objects.rsp', ''.join(f'"{o}"\n' for o in objects).encode())
    out = work / 'mochaum.dll'
    done = tool('lld-link-18', '/dll', '/machine:arm', '/nodefaultlib', '/entry:mocha_dll_main', '/subsystem:windows,10.0',
                '/osversion:10.0', '/dynamicbase', '/nxcompat', '/opt:ref', '/opt:icf', '/Brepro', '/errorlimit:0', '/incremental:no',
                '/export:OpenAdapter10', '/export:OpenAdapter10_2', f'/map:{work / "mochaum.map"}', f'/out:{out}',
                f'@{work / "objects.rsp"}', *imports(work, HERE / 'um/imports.txt'), *([] if bare else [KIT / 'Lib/10.0.17763.0/km/arm/libcntpr.lib']), check=False)
    return out, done


def program(work):
    """The test program."""
    objects, errors = compile_all(work, sorted(str(f) for f in (HERE / 'test').glob('*.c')))
    if errors:
        return None, errors
    out = work / 'mochad3d.exe'
    done = tool('lld-link-18', '/machine:arm', '/nodefaultlib', '/entry:start', '/subsystem:console,10.0', '/osversion:10.0', '/dynamicbase',
                '/nxcompat', '/opt:ref', '/Brepro', '/errorlimit:0', '/incremental:no', f'/out:{out}', *objects, work / 'obj/crt.c.obj',
                *imports(work, HERE / 'test/imports.txt'), KIT / 'Lib/10.0.17763.0/km/arm/libcntpr.lib', check=False)
    return out, [] if not done.returncode else [done.stderr]


def build(work, errors=20, bare=False):
    """Both images; says what is wrong and stops if anything is."""
    work.mkdir(parents=True, exist_ok=True)
    tree, gen = prepare(work)
    objects, bad = compile_all(work, sources(tree, gen))
    for e in bad[:errors]:
        print(e[:1500])
    print(len(objects), 'files,', len(bad), 'with errors')
    if bad:
        raise SystemExit(1)
    out, done = link(work, objects, bare)
    missing = sorted({l.split('undefined symbol: ')[1] for l in done.stderr.splitlines() if 'undefined symbol: ' in l})
    print('\n'.join(l for l in done.stderr.splitlines() if 'error' in l and 'undefined symbol' not in l)[:3000])
    print(len(missing), 'missing:', ' '.join(missing))
    if missing and len(missing) < 12:
        print(done.stderr[:3000])
    if done.returncode:
        raise SystemExit(1)
    print(out, out.stat().st_size)
    out, bad = program(work)
    for e in bad:
        print(e[:6000])
    if bad:
        raise SystemExit(1)
    print(out, out.stat().st_size)
    return len(objects)


def content(path):
    """The linker writes symbols that share an address in no fixed order."""
    return sorted(path.read_text().splitlines()) if path.suffix == '.map' else path.read_bytes()


def describe(path):
    import pefile
    pe = pefile.PE(str(path), fast_load=True)
    pe.parse_data_directories(directories=[0, 1])
    d = dict(sha256=sha(path.read_bytes()), bytes=path.stat().st_size,
             imports={e.dll.decode().lower(): sorted(i.name.decode() for i in e.imports) for e in pe.DIRECTORY_ENTRY_IMPORT})
    if hasattr(pe, 'DIRECTORY_ENTRY_EXPORT'):
        d['exports'] = sorted(e.name.decode() for e in pe.DIRECTORY_ENTRY_EXPORT.symbols)
    return d


def together(files, root):
    """One sum for many files: names and contents"""
    return dict(files=len(files), sha256=sha(''.join(f'{f.relative_to(root)} {sha(f.read_bytes())}\n' for f in sorted(files)).encode()))


def receipt(work, count):
    """Everything that goes in, and what comes out."""
    ours = [f for d in ('um', 'test') for f in sorted((HERE / d).rglob('*')) if f.is_file() and '__pycache__' not in f.parts]
    return dict(label='离线', what='unsigned Direct3D 10 half of the Windows driver for GK20A, and its test program', signed=False, on_card=False, on_board=False,
                files={**{n: describe(work / n) for n in SHIPPED if not n.endswith('.map')},
                       'mochaum.map': dict(sorted_lines_sha256=sha('\n'.join(content(work / 'mochaum.map')).encode()))},
                compiled_files=count, mesa='24.3.4', mesa_patch_sha256=sha((HERE / 'mesa.patch').read_bytes()),
                mesa_as_compiled=together([f for f in (work / 'tree').rglob('*') if f.is_file()], work / 'tree'),
                microsoft_headers=together([f for f in SDK.rglob('*') if f.is_file()], SDK),
                sources_sha256={str(f.relative_to(HERE)): sha(f.read_bytes()) for f in ours},
                tools_sha256={n: sha((LLVM / 'bin' / n).read_bytes()) for n in ('clang-18', 'lld-link-18')}, build_py_sha256=sha(Path(__file__).read_bytes()))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--work', type=Path)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    p.add_argument('--errors', type=int, default=20)
    p.add_argument('--bare', action='store_true', help='link without the library of the kit, to see what it would lend')
    a = p.parse_args()
    if a.work:
        build(a.work.resolve(), a.errors, a.bare)
        return
    if a.write:
        need(not OUT.exists() and not RECEIPT.exists(), 'output or receipt exists already')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-direct3d-build-') as tmp:
        work = Path(tmp)
        now = json.loads(json.dumps(receipt(work, build(work))))
        if a.write:
            OUT.mkdir(parents=True)
            for n in SHIPPED:
                (OUT / n).write_bytes((work / n).read_bytes())
            RECEIPT.write_text(json.dumps(now, indent=1, ensure_ascii=False) + '\n')
            print('written:', *(f'{n} {now["files"][n]["sha256"]}' for n in SHIPPED[:2]))
            return
        old = json.loads(RECEIPT.read_text())
        need(now == old, 'the receipt does not fit any more: ' + ', '.join(k for k in now if now[k] != old.get(k)))
        for n in SHIPPED:
            need(content(work / n) == content(OUT / n), n + ' differs')
    print('PASS: built again, same files and same receipt')


if __name__ == '__main__':
    main()
