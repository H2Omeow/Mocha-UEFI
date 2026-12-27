#!/usr/bin/python3 -B
"""What step 8 gives the GK20A: step 7 unchanged, and in front of its command one job for the copy engine.

Host only. This script starts from the C text that step 7 builds
(../gpu-first-command/stock_sequence.py: the stock kernel's functions, cut out of the pinned
sources word for word, compiled with the host compiler and run against registers that only
record). It adds what a program would hand to that kernel: pages to copy from and to, which
the stock code maps, and one list of commands, which the stock code submits in front of its
own "job done" command. No device is touched.

The stock kernel has no copy command, programs bring it. Here it is put together by functions
of two drivers for the same GPU, cut out word for word too:
  - the copies by nouveau v4.9 (nve0_bo_move_init and nve0_bo_move_copy, class a0b5);
  - the marks between them by NVIDIA's newer nvgpu (add_sema_cmd), as in step 7, but without
    the two words that raise an interrupt.
Chosen here, by no driver: which pages, that the last eight are mapped backwards, and three
numbers of the second copy, whose lines are shorter than a page (COPIES).

Checked besides: the register stores are those of step 7; the command says the same as the
one NVIDIA's later nvgpu builds for its own copies, except for named bits; every word of it is
read by NVIDIA's class headers; and a small model that knows only the words in memory copies
exactly what the plan says and touches nothing else.

  stock_sequence.py            the tables, for reading
  stock_sequence.py --json     the same as data; stock-sequence.json is this output
  stock_sequence.py --check    all of the above, and compare with README.md and the file
"""
import argparse
import concurrent.futures
import hashlib
import importlib.util
import json
import multiprocessing
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
R7 = HERE.parent
REF, FIRST = HERE / 'reference', R7 / 'gpu-first-command'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    sys.modules[name] = module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


step7 = load('gpu_command_stock_sequence', FIRST / 'stock_sequence.py')      # a copy of our own: its tables are extended below
step6, fail, once, between, swap, value, sha = step7.step6, step7.fail, step7.once, step7.between, step7.swap, step7.value, step7.sha

NOUVEAU, LATER, NEWER = REF / 'nouveau-v4.9', REF / 'linux-nvgpu-21d92882', REF / 'nvgpu-0bcf5904'
CLASS, SUBCHANNEL = REF / 'open-gpu-doc/cla0b5.h', REF / 'open-gpu-kernel-modules-515.43.04/cla06fsubch.h'
UVM = REF / 'open-gpu-kernel-modules-515.43.04/uvm_maxwell_ce.c'
HOST_CLASS, DMA_HEADER = FIRST / 'reference/open-gpu-doc/cla06f.h', FIRST / 'reference/nouveau-v4.9/nouveau_dma.h'
BLOBS = {                               # Git object numbers in the trees of the pinned commits
    NOUVEAU / 'nouveau_bo.c': '343b8659472cfb4b6b5e2a45c447346e381d41f2', NOUVEAU / 'engine_ce_gk104.c': '9e0b53a10f773bf648f046cc8e151427a88afc94',
    NOUVEAU / 'engine_device_base.c': '7218a067a6c5e85764f1f330cb05b10c7e50132c', NOUVEAU / 'subdev_timer_nv04.c': '7b9ce87f061767ad25771074c3e88a34574b83a9',
    NOUVEAU / 'subdev_timer_gk20a.c': '9ed5f64912d0dd09168fe44fa1472b2123ee5460', LATER / 'ce_app.c': '29bd1e7195973731e88344b716e9a4d49f45ae88',
    LATER / 'ce_app.h': 'ddbd686b58abf56fa8629151bf87bec330085c41', LATER / 'ptimer.h': '1044e99fc726b69ab07fc05ede692256e06a2bf4',
    LATER / 'gr_setup.c': '6ce183f4851fabf80652d7af69aad86239762539',
    CLASS: '92076c64a03d3875aef7e5fd3a505f8379076109', SUBCHANNEL: '930a0d343647e48be31060540b3a463e115b26e5', UVM: '08404b48d196d5a8de3749403bed436cf41a776f',
    DMA_HEADER: 'aff3a9d0a1fcd66ad92d8ec0c0cbeb18ed787b93'}
DATA, STEP7_DATA = HERE / 'stock-sequence.json', FIRST / 'stock-sequence.json'
THERM = step7.IDLE / 'hw_therm_gk20a.h'
STEP7_FIELD, GUARD_SOURCE = R7 / '2026-12-24-gpu-first-command-1-field.json', FIRST / 'gpu-command.c'

MANUAL, STOCK = step7.FIFO / 'open-gpu-doc-gv100/dev_pbdma.ref.txt', R7.parent / '.deps/gk20a-format-8e2ed51f/sources'
CITED = {                               # the lines README.md names, and what stands there
    STOCK / 'gr_gk20a.c': {2714: 'case KEPLER_DMA_COPY_A:', 2725: 'int gk20a_alloc_obj_ctx('}, FIRST / 'reference/channel_gk20a.c': {1444: 'gk20a_submit_channel_gpfifo('},
    step7.FIFO / 'mm_gk20a.c': {1146: 'NVHOST_MAP_BUFFER_FLAGS_CACHEABLE_TRUE'},
    step7.FIFO / 'fifo_gk20a.c': {54: 'return 0x1b;', 433: 'timeout = GRFIFO_TIMEOUT_CHECK_PERIOD_US |'}, step7.NEWER / 'channel_sync_gk20a.c': {395: 'add_sema_cmd('},
    step7.NOUVEAU / 'engine_fifo_gpfifogk104.c': {58: 'gk104_fifo_gpfifo_engine_addr('}, NOUVEAU / 'engine_ce_gk104.c': {30: 'gk104_ce_launcherr_report[]', 88: 'gk104_ce = {'},
    NOUVEAU / 'engine_device_base.c': {1797: '.ce[2] = gk104_ce_new,'}, NOUVEAU / 'nouveau_bo.c': {644: 'nve0_bo_move_init(', 656: 'nve0_bo_move_copy(', 1080: '"GRCE", 0, 0xa0b5, nve0_bo_move_copy'},
    NOUVEAU / 'subdev_timer_nv04.c': {98: 'aim for 31.25MHz'}, DMA_HEADER: {57: 'DO NOT CHANGE'}, LATER / 'ptimer.h': {71: 'resolution of 32 ns', 84: 'needs to be scaled'},
    LATER / 'ce_app.c': {336: 'nvgpu_ce_prepare_submit(', 482: 'nvgpu_ce_app_create_context('}, LATER / 'gr_setup.c': {178: 'Only compute and graphics classes need object context.'},
    UVM: {35: 'SET_OBJECT with CE class on subchannel 0', 152: 'Flush on transfers only works'}, SUBCHANNEL: {27: 'NVA06F_SUBCHANNEL_COPY_ENGINE'},
    MANUAL: {2687: 'physical memory aperature', 4204: 'WFI method always applies to the engine'}}

BLOCK, BLOCK_SIZE, GUARD = step7.BLOCK, step7.BLOCK_SIZE, 0xae53c5a4     # a word that holds nothing else is its own address exclusive-or GUARD
KEPLER_DMA_COPY_A = 0xa0b5

# The pages a program would bring, in the order they are mapped, with one page that shows nothing between any two of them.
JOB = (('job', 0x1000, 0xd0000, '复制命令，64 个字', '只读'), ('from1', 0x1000, 0xd2000, '源①', '只读'), ('to1', 0x1000, 0xd4000, '目标①', '**写满**'),
       ('from2', 0x2000, 0xd6000, '源②', '只读'), ('to2', 0x3000, 0xd9000, '目标②', '**写 32 行，行间的空隙不碰**'),
       ('from3', 0x8000, 0xe0000, '源③', '只读'), ('to3', 0x8000, 0xe8000, '目标③，8 页倒着排', '**写满**'))
# offset in the source, offset in the target, line distance in the source, line distance in the target, bytes of a line, lines
COPIES = ((0, 0, 0x1000, 0x1000, 0x1000, 1), (0x00c, 0x024, 0x100, 0x180, 0x0f0, 32), (0, 0, 0x1000, 0x1000, 0x1000, 8))
MARKS = ((0x200, 0x600d0001), (0x300, 0x600d0002), (0x400, 0x600d0003), (0x500, 0x600d0004))     # in the result page, next to the word of step 7
DONE = (step7.SLOT, step7.PAYLOAD)

# Step 7's functions look at these tables; they get the new pieces.
step7.PIECES = PIECES = step7.PIECES + tuple(j[0] for j in JOB)
step7.SIZES.update((name, size) for name, size, *_ in JOB)
step7.PLACE.update((name, BLOCK + at) for name, _, at, *_ in JOB)
SIZES, PLACE = step7.SIZES, step7.PLACE
MANY = {'userd', *(name for name, size, *_ in JOB if size > 0x1000)}

PROGRAM = r'''
/* Not stock: what a program would bring. The copy command is nouveau's. */
struct nvkm_vma { u64 offset; };
struct nvkm_mem { struct nvkm_vma vma[2]; };
struct ttm_mem_reg { void *mm_node; unsigned long num_pages; };
struct ttm_buffer_object;
struct nouveau_channel { u32 *at; };
#define lower_32_bits(x) ((u32)(x))
#define upper_32_bits(x) ((u32)((u64)(x) >> 32))
#define RING_SPACE(c, n) ((void)(c), 0)
#define FIRE_RING(c) ((void)(c))
#define OUT_RING(c, v) gk20a_mem_wr32((c)->at++, 0, v)
enum {
@SUBCHANNEL@
};
@COPY@
static u64 job_va[@PAGES@];
static u32 *job_cpu;
/* The pages of one piece, the last one first. */
static void backwards(struct sg_table **t, const void *host, dma_addr_t iova, u32 size)
{
	int n = size / 4096;

	*t = malloc(sizeof(**t));
	sg_alloc_table(*t, n, 0);
	for (int i = 0; i < n; ++i) {
		u32 at = size - 4096 * (i + 1);

		(*t)->sgl[i] = (struct scatterlist){ owner(host)->phys + at, iova + at, 4096, i < n - 1 };
	}
}
static int job_pages(struct gk20a *g, struct channel_gk20a *c)
{
	static const u32 size[] = { @SIZES@ };
	int last = ARRAY_SIZE(size) - 1;

	for (int i = 0; i <= last; ++i) {
		struct sg_table *sgt;
		dma_addr_t iova;
		void *cpu;

		if (i && !gk20a_vm_alloc_va(c->vm, 4096, gmmu_page_size_small))	/* a page that shows nothing */
			return 1;
		cpu = dma_alloc_coherent(dev_from_gk20a(g), size[i], &iova, GFP_KERNEL);
		if (i == last)
			backwards(&sgt, cpu, iova, size[i]);
		else
			gk20a_get_sgtable(d, &sgt, cpu, iova, size[i]);
		job_va[i] = gk20a_gmmu_map(c->vm, &sgt, size[i], 0, gk20a_mem_flag_none);
		if (!job_va[i])
			return 1;
		if (!i)
			job_cpu = cpu;
	}
	return 0;
}
static void mark(struct nouveau_channel *chan, u32 at, u32 payload, bool wfi)
{
	u32 words[10];

	/* the last two words raise an interrupt; only the "job done" command does that */
	if (add_sema_cmd(words, result_va + at, payload, false, wfi) != 10 || words[8] != 0x20010008 || words[9])
		exit(18);
	for (int i = 0; i < 8; ++i)
		OUT_RING(chan, words[i]);
}
static void copy(struct nouveau_channel *chan, u64 from, u64 to, u32 lines)
{
	struct nvkm_mem node = { { { from }, { to } } };
	struct ttm_mem_reg old_mem = { &node, 0 }, new_mem = { NULL, lines };

	if (nve0_bo_move_copy(chan, NULL, &old_mem, &new_mem))
		exit(21);
}
static struct nvhost_gpfifo write_job(void)
{
	struct nouveau_channel chan = { job_cpu };

	mark(&chan, @MARK0@, false);				/* as in step 7: nothing to wait for yet */
	if (nve0_bo_move_init(&chan, @CLASS@))
		exit(21);
	copy(&chan, job_va[1] + @FROM0@, job_va[2] + @TO0@, @LINES0@);
	mark(&chan, @MARK1@, true);
	copy(&chan, job_va[3] + @FROM1@, job_va[4] + @TO1@, @LINES1@);
	gk20a_mem_wr32(chan.at - 5, 0, @PITCH_IN1@);		/* the three numbers of our own; nouveau has a page in each */
	gk20a_mem_wr32(chan.at - 4, 0, @PITCH_OUT1@);
	gk20a_mem_wr32(chan.at - 3, 0, @LINE1@);
	mark(&chan, @MARK2@, true);
	copy(&chan, job_va[5] + @FROM2@, job_va[6] + @TO2@, @LINES2@);
	mark(&chan, @MARK3@, true);
	return (struct nvhost_gpfifo){ u64_lo32(job_va[0]), u64_hi32(job_va[0]) | pbdma_gp_entry1_length_f(chan.at - job_cpu) };
}
'''

# The later nvgpu: the command of the copies that driver makes for itself.
THEIRS = r'''
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef uint32_t u32;
typedef uint64_t u64;
#define U32_MAX 0xffffffffU
#define BIT32(n) (1U << (n))
#define u64_hi32(x) ((u32)((x) >> 32))
#define u64_lo32(x) ((u32)(x))
static u32 nvgpu_safe_cast_u64_to_u32(u64 x)
{
	return x >> 32 ? (exit(2), 0) : (u32)x;
}
@DEFINES@
@CODE@
int main(int argc, char **argv)
{
	u32 words[64], n;

	if (argc != 4)
		return 5;
	n = nvgpu_ce_prepare_submit(strtoull(argv[1], NULL, 16), strtoull(argv[2], NULL, 16), strtoull(argv[3], NULL, 16), words, 0,
		NVGPU_CE_SRC_LOCATION_NONCOHERENT_SYSMEM | NVGPU_CE_DST_LOCATION_NONCOHERENT_SYSMEM | NVGPU_CE_SRC_MEMORY_LAYOUT_PITCH |
		NVGPU_CE_DST_MEMORY_LAYOUT_PITCH, NVGPU_CE_PHYS_MODE_TRANSFER, @CLASS@);
	for (u32 i = 0; i < n; ++i)
		printf("%08x\n", words[i]);
	return 0;
}
'''


def check_blobs():
    for path, want in BLOBS.items():
        data = path.read_bytes()
        if hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest() != want:
            fail(f'{path}: not the file of the pinned commit')
    for tree, paths in ((step7.NEWER_TREE, (NEWER / 'ce2_gk20a.c', NEWER / 'hw_ce2_gk20a.h')), (step6.TREE, (THERM,))):
        files = json.loads(tree.read_text())['files']
        for path in paths:
            data = path.read_bytes()
            if hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest() != files[path.name]['blob']:
                fail(f'{path}: not the file of the pinned commit')


def grab(text, name):
    """One function in nouveau's or nvgpu's style, word for word."""
    return once(re.findall(r'^(?:static )?(?:inline )?(?:void|int|u32)[ \n]%s\([^;{]*\)\n\{\n.*?^\}\n' % name, text, re.M | re.S), name)


def express(values, where):
    """As in step 7, but a word may also hold a place inside any piece of several pages."""
    if len(set(values)) == 1:
        return dict(set=values[0])
    hits = []
    for n, name in enumerate(PIECES):
        inside = (1 << (SIZES[name] - 1).bit_length()) - 1 if name in MANY else 0
        for kind in (0, 1):
            for down, up in ((12, 0), (12, 4), (0, 0)):
                base = [w[n][kind] >> down << up & 0xffffffff for w in where]
                rest = {v - b for v, b in zip(values, base)}
                if len(rest) == 1 and min(rest) >= 0:
                    rest = rest.pop()
                    add = rest & (inside >> down << up)
                    if not any(b & rest - add for b in base):
                        hits.append(dict(set=rest - add, add=add, piece=name, address=('physical', 'smmu')[kind], down=down, up=up))
    if all(p == i for w in where for p, i in w):
        hits = [h for h in hits if h['address'] == 'physical']
    return once(hits, 'address in a word')


def stock_source(base_text, text, of_step_7=step7.stock_source):
    """Step 7's C text, with the program added."""
    c = of_step_7(base_text, text)
    c = swap(c, '} piece[12];', '} piece[24];')
    c = swap(c, 'if (pieces == 12 || !p->phys)', 'if (pieces == 24 || !p->phys)')
    c = swap(c, 'dma_addr_t dma; unsigned int length; };', 'dma_addr_t dma; unsigned int length; bool more; };')
    c = swap(c, '#define sg_next(s) ((void)(s), (struct scatterlist *)NULL)', '#define sg_next(s) ((s)->more ? (s) + 1 : (struct scatterlist *)NULL)')
    c = swap(c, ', dma_addr_t iova, size_t size)\n{\n	*t = malloc(sizeof(**t));\n	sg_alloc_table(*t, 1, 0);\n	*(*t)->sgl = (struct scatterlist){ owner(host)->phys, iova, size };',
             ', dma_addr_t iova, size_t size)\n{\n	*t = malloc(sizeof(**t));\n	sg_alloc_table(*t, 1, 0);\n	*(*t)->sgl = (struct scatterlist){ owner(host)->phys, iova, size, false };')
    c = swap(c, f', {DONE[1]:#x}, false, false) != 10)', f', {DONE[1]:#x}, false, true) != 10)')             # there is an engine to wait for now
    bo, dma = (NOUVEAU / 'nouveau_bo.c').read_text(), DMA_HEADER.read_text()
    program = PROGRAM
    fill = dict(SUBCHANNEL=once(re.findall(r'^\tNvSubCopy\t= 4, /\* DO NOT CHANGE - hardcoded for kepler gr fifo \*/$', dma, re.M), 'NvSubCopy'),
                COPY='\n'.join([grab(dma, 'BEGIN_NVC0'), grab(dma, 'BEGIN_IMC0'), grab(bo, 'nve0_bo_move_init'), grab(bo, 'nve0_bo_move_copy')]),
                PAGES=len(JOB), SIZES=', '.join(f'{size:#x}' for _, size, *_ in JOB), CLASS=f'{KEPLER_DMA_COPY_A:#x}')
    fill.update({f'MARK{n}': f'{at:#x}, {payload:#x}' for n, (at, payload) in enumerate(MARKS)})
    for n, (at_in, at_out, pitch_in, pitch_out, line, lines) in enumerate(COPIES):
        fill.update({f'FROM{n}': f'{at_in:#x}', f'TO{n}': f'{at_out:#x}', f'LINES{n}': lines, f'PITCH_IN{n}': f'{pitch_in:#x}', f'PITCH_OUT{n}': f'{pitch_out:#x}', f'LINE{n}': f'{line:#x}'})
    for key, text_ in fill.items():
        program = program.replace(f'@{key}@', str(text_))
    if re.search(r'@\w+@', program):
        fail('a place in the C text is not filled')
    here = '/* One more page for the result, by the same call the stock code uses for the ring. */\n'
    c = swap(c, here, program + here)
    c = swap(c, '	return !result_va;\n', '	return !result_va || job_pages(g, c);\n')
    return swap(c, '			ret = gk20a_submit_channel_gpfifo(c, NULL, 0, &fence, 0);\n',
                '			struct nvhost_gpfifo entry = write_job();\n\n			ret = gk20a_submit_channel_gpfifo(c, &entry, 1, &fence, 0);\n')


step7.express, step7.stock_source = express, stock_source


def compile_theirs(folder):
    text, header = (LATER / 'ce_app.c').read_text(), (LATER / 'ce_app.h').read_text()
    defines = re.findall(r'^#define NVGPU_CE_(?:LOWER_ADDRESS_OFFSET_MASK|UPPER_ADDRESS_OFFSET_MASK|SRC_\w+|DST_\w+|PHYS_MODE_TRANSFER|MEMSET)[ \t].*$', header, re.M)
    code = THEIRS.replace('@DEFINES@', '\n'.join(defines)).replace('@CODE@', grab(text, 'nvgpu_prepare_ce_op') + grab(text, 'nvgpu_ce_prepare_submit'))
    (folder / 'theirs.c').write_text(code.replace('@CLASS@', f'{KEPLER_DMA_COPY_A:#x}'))
    done = subprocess.run(['gcc', '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror', '-o', folder / 'theirs', folder / 'theirs.c'], capture_output=True, text=True)
    if done.returncode:
        fail(f'later nvgpu: {done.stderr[:3000]}')
    return folder / 'theirs'


def decode(words):
    """[(subchannel, method, data)] of command words, by the formats in cla06f.h that occur here: incrementing headers and headers that hold the data."""
    out, n = [], 0
    while n < len(words):
        head = words[n]
        opcode, number, subchannel, method = head >> 29, head >> 16 & 0x1fff, head >> 13 & 7, (head & 0xfff) * 4
        if head & 0x1000 or opcode not in (1, 4):
            fail(f'command header {head:08x}')
        if opcode == 4:
            out.append((subchannel, method, number))
            n += 1
        else:
            if n + 1 + number > len(words):
                fail('a command ends early')
            out += [(subchannel, method + 4 * k, words[n + 1 + k]) for k in range(number)]
            n += 1 + number
    return out


def words_of(contents, piece, first, count):
    return [value(contents.get((piece, first + 4 * n), dict(set=0))) for n in range(count)]


def pages(contents):
    """What the page table shows: {GPU address: memory address}."""
    return {o // 8 << 12: value(e) >> 4 << 12 for (p, o), e in contents.items() if p == 'pt' and not o % 8 and value(e) & 1}


def ring(contents):
    """The entries up to the place the store of "start" names: [(GPU address, words)]."""
    put = value(contents['userd', 0x200 * step7.CHANNEL + 0x8c])
    if put > SIZES['ring'] // 8:
        fail(f'the ring has no entry {put}')
    return [(low | (high & 0xff) << 32, high >> 10 & 0x1fffff) for low, high in (words_of(contents, 'ring', 8 * n, 2) for n in range(put))]


def same_as_step_7(base, name, limits):
    """Every register store of step 7 in the same order, and its tables; the named words differ."""
    old, new = json.loads(STEP7_DATA.read_text()), json.loads(step7.as_json(base, name, limits))
    stores = [[a for a in d['accesses'] if a['kind'] == 'store' and a['label'] != 'as before'] for d in (old, new)]
    again = [[(a['register'], a['set']) for a in d['accesses'] if a.get('label') == 'as before'] for d in (old, new)]       # one pair for every mapping
    if stores[0] != stores[1] or len(stores[0]) != 40 or len(set(again[0])) != 2 or again[1] != again[0] + again[0][:2] * len(JOB):
        fail('the register stores are not those of step 7')
    window = [[(a['kind'], a['label'], a['address'], a['value']) for a in d['accesses'] if a['kind'].startswith('bar1')] for d in (old, new)]
    if [(a, b) for a, b in zip(*window) if a != b] != [(('bar1 store', 'G3', '00001a8c', '00000001'), ('bar1 store', 'G3', '00001a8c', '00000002'))]:
        fail('the window accesses differ from step 7 in another way')
    if old['longest_waits'] != new['longest_waits'] or old['own'] != new['own']:
        fail('other waits, or another word of our own')
    words = [{(w['table'], int(w['offset'], 16)): {k: v for k, v in w.items() if k not in ('table', 'offset')} for w in d['contents']} for d in (old, new)]
    changed = {k for k in words[0] if words[1].get(k) != words[0][k]}
    if changed != {('ring', 0), ('ring', 4), ('commands', 0x1c)} or [int(words[n]['commands', 0x1c]['set'], 16) for n in (0, 1)] != [0x00100002, 0x00000002]:
        fail(f'other words than the named ones changed: {sorted(changed)}')
    if [words[1]['ring', o] for o in (8, 12)] != [words[0]['ring', o] for o in (0, 4)]:
        fail('the entry of step 7 is not the second one now')
    added = words[1].keys() - words[0].keys()
    if any(p not in ('pt', 'job') and (p, o) not in (('ring', 8), ('ring', 12)) for p, o in added):
        fail('something else was added')
    return (f'step 7: the same {len(stores[0])} register stores in the same order, the same waits and the same tables; changed: the ring (2 entries), "start" (2) and '
            'one bit of the last command (it waits for the engine)')


def mapping(contents):
    """The window shows what the plan says, with a page that shows nothing between any two pieces."""
    want = {0x1000 * (n + 1): PLACE['userd'] + 0x1000 * n for n in range(16)}
    want |= {0x11000 + 0x1000 * n: PLACE[p] for n, p in enumerate(('ring', 'commands', 'result'))}
    at, first = 0x14000, {}
    for name, size, *_ in JOB:
        first[name] = at
        order = range(size >> 12)
        for n in reversed(order) if name == JOB[-1][0] else order:
            want[at] = PLACE[name] + 0x1000 * n
            at += 0x1000
        at += 0x1000
    words = {va >> 9 | k: at_ >> 8 | 1 if not k else 1 for va, at_ in want.items() for k in (0, 4)}
    if pages(contents) != want or {o: value(e) for (p, o), e in contents.items() if p == 'pt' and value(e)} != words:
        fail('the page table shows other pages, or holds something else')
    return first


def job_words(contents):
    entries = ring(contents)
    if len(entries) != 2 or words_of(contents, 'ring', 0, 4) != [0x14000, entries[0][1] << 10, 0x12000, 10 << 10] or any(
            value(e) for (p, o), e in contents.items() if p == 'job' and o >= 4 * entries[0][1]):
        fail(f'the ring holds {entries}')
    return words_of(contents, 'job', 0, entries[0][1])


def steps(first):
    """What the job must say, from the plan alone."""
    def mark(at, payload, wait):
        return [(0, 0x10, 0), (0, 0x14, 0x13000 + at), (0, 0x18, payload), (0, 0x1c, 2 if wait else 0x00100002)]
    out = mark(*MARKS[0], False) + [(4, 0, KEPLER_DMA_COPY_A)]
    for n, (at_in, at_out, *numbers) in enumerate(COPIES):
        data = [0, first[f'from{n + 1}'] + at_in, 0, first[f'to{n + 1}'] + at_out, *numbers]
        out += [(4, 0x400 + 4 * k, d) for k, d in enumerate(data)] + [(4, 0x300, 0x386)] + mark(*MARKS[n + 1], True)
    return out


def by_class(job):
    """The copy methods and every bit of the start word, read by NVIDIA's class header for this copy engine."""
    text, host = CLASS.read_text(), HOST_CLASS.read_text()
    define = lambda key: once(re.findall(rf'^#define NVA0B5_{key}\s+\(?([^\s()]+)\)?$', text, re.M), key)
    methods = {'LAUNCH_DMA': 0x300, 'OFFSET_IN_UPPER': 0x400, 'OFFSET_IN_LOWER': 0x404, 'OFFSET_OUT_UPPER': 0x408, 'OFFSET_OUT_LOWER': 0x40c, 'PITCH_IN': 0x410,
               'PITCH_OUT': 0x414, 'LINE_LENGTH_IN': 0x418, 'LINE_COUNT': 0x41c}
    wrong = {k for k, v in methods.items() if int(define(k), 16) != v}
    launch, says, used = once(sorted({d for s, m, d in job if (s, m) == (4, 0x300)}), 'start word'), {}, 0
    for field in ('DATA_TRANSFER_TYPE', 'FLUSH_ENABLE', 'SEMAPHORE_TYPE', 'INTERRUPT_TYPE', 'SRC_MEMORY_LAYOUT', 'DST_MEMORY_LAYOUT', 'MULTI_LINE_ENABLE', 'REMAP_ENABLE',
                  'BYPASS_L2', 'SRC_TYPE', 'DST_TYPE', 'SEMAPHORE_REDUCTION', 'SEMAPHORE_REDUCTION_SIGN', 'SEMAPHORE_REDUCTION_ENABLE'):
        high, low = map(int, define(f'LAUNCH_DMA_{field}').split(':'))
        mask = (2 << high - low) - 1
        names = re.findall(rf'^#define NVA0B5_LAUNCH_DMA_{field}_(\w+)\s+\(0x([0-9a-fA-F]+)\)$', text, re.M)
        says[field] = [n for n, v in names if int(v, 16) == launch >> low & mask and not (field == 'SEMAPHORE_REDUCTION' and n.startswith(('SIGN', 'ENABLE')))]
        used |= mask << low
    want = dict(DATA_TRANSFER_TYPE='NON_PIPELINED', FLUSH_ENABLE='TRUE', SEMAPHORE_TYPE='NONE', INTERRUPT_TYPE='NONE', SRC_MEMORY_LAYOUT='PITCH', DST_MEMORY_LAYOUT='PITCH',
                MULTI_LINE_ENABLE='TRUE', REMAP_ENABLE='FALSE', BYPASS_L2='USE_PTE_SETTING', SRC_TYPE='VIRTUAL', DST_TYPE='VIRTUAL', SEMAPHORE_REDUCTION='IMIN',
                SEMAPHORE_REDUCTION_SIGN='SIGNED', SEMAPHORE_REDUCTION_ENABLE='FALSE')
    if wrong or says != {k: [v] for k, v in want.items()} or used != 0xfffff or launch & ~used:
        fail(f'class header: {wrong} {says}')
    if (int(once(re.findall(r'^#define KEPLER_DMA_COPY_A\s+\((0x\w+)\)$', text, re.M), 'class'), 16) != KEPLER_DMA_COPY_A
            or not re.search(r'^#define NVA06F_SUBCHANNEL_COPY_ENGINE\s+4$', SUBCHANNEL.read_text(), re.M)):
        fail('class number or subchannel')
    for key, bits in (('ADDRESS', '11:0'), ('SUBCHANNEL', '15:13'), ('DATA', '28:16'), ('OPCODE', '31:29'), ('OPCODE_VALUE', '(0x00000004)')):
        if not re.search(rf'^#define NVA06F_DMA_IMMD_{key}\s+{re.escape(bits)}$', host, re.M):
            fail(f'cla06f.h: {key}')
    if {(s, m) for s, m, _ in job if s} - {(4, 0), *((4, m) for m in methods.values())} or any(m >= 0x100 for s, m, _ in job if not s):
        fail('another method')
    return f'class headers: {len(methods)} methods and {len(want)} fields of the start word 00000386; addresses go through the page table; subchannel 4 is fixed for this engine'


def theirs(exe, job, first):
    """The command NVIDIA's later driver builds for the first copy says the same, except for the named differences."""
    out = subprocess.run([exe, f'{first["from1"]:x}', f'{first["to1"]:x}', f'{COPIES[0][4]:x}'], capture_output=True, text=True, check=True).stdout
    other = {(s, m): d for s, m, d in decode([int(x, 16) for x in out.split()])}
    start = job.index((4, 0x300, 0x386))
    mine = {(s, m): d for s, m, d in job[:start + 1] if s == 4}
    differ = {m: (mine.get((s, m)), other.get((s, m))) for s, m in mine.keys() | other.keys() if mine.get((s, m)) != other.get((s, m))}
    if differ != {0x260: (None, 2), 0x264: (None, 2), 0x300: (0x386, 0x3185)} or 0x386 ^ 0x3185 != 0x3203:
        fail(f'later nvgpu: {differ}')
    context = grab((LATER / 'ce_app.c').read_text(), 'nvgpu_ce_app_create_context')
    if 'obj_ctx' in context or 'vm_bind_channel' not in context or 'nvgpu_channel_setup_bind' not in context:
        fail('later nvgpu opens its copy channel in another way')
    return ('later nvgpu: the same class, subchannel, methods and numbers; it uses physical addresses (methods 260 and 264, bits 12 and 13), pipelined transfer (bits 0 and 1) '
            'and leaves bit 9 out; its copy channel gets no graphics context')


def says(text, contents):
    """Sentences and numbers of the sources that README.md leans on."""
    device, engine = (NOUVEAU / 'engine_device_base.c').read_text(), (NOUVEAU / 'engine_ce_gk104.c').read_text()
    chip = between(device, 'nvea_chipset = {', '};')
    functions = between(engine, 'static const struct nvkm_engine_func\ngk104_ce = {', '};\n')
    slot = grab((step7.NOUVEAU / 'engine_fifo_gpfifogk104.c').read_text(), 'gk104_fifo_gpfifo_engine_addr')
    header, isr = (NEWER / 'hw_ce2_gk20a.h').read_text(), (NEWER / 'ce2_gk20a.c').read_text()
    constant = lambda n: int(once(re.findall(r'static inline u32 %s\(void\)\s*\{\s*return (0x[0-9a-f]+)U?;' % n, header), n), 16)
    uvm, timer, old_timer = UVM.read_text(), (LATER / 'ptimer.h').read_text(), (NOUVEAU / 'subdev_timer_nv04.c').read_text()
    time = (step7.NEWER / 'hw_timer_gk20a.h').read_text()
    pbdma, fifo_header, pbdma_header = (p.read_text() for p in (MANUAL, step7.FIFO / 'hw_fifo_gk20a.h', step7.FIFO / 'hw_pbdma_gk20a.h'))
    gr = {n: once(re.findall(r'^(?:static )?(?:int|bool) %s\([^;{]*\)\n\{\n.*?^\}\n' % n, text['gr_gk20a.c'], re.M | re.S), n)
          for n in ('gk20a_alloc_obj_ctx', 'gr_gk20a_is_valid_class', 'gk20a_init_gr_setup_hw')}
    returns = lambda source, name, what: bool(re.search(r'static inline u32 %s\((?:void|u32 i)\)\s*\{\s*return %s;' % (name, re.escape(what)), source))
    facts = [
        '.name = "GK20A",' in chip and '.ce[2] = gk104_ce_new,' in chip, '.init' not in functions and '.intr = gk104_ce_intr' in functions,
        'case NVKM_ENGINE_CE2   : return 0x0000;' in slot, (constant('ce2_intr_status_r'), constant('ce2_intr_status_launcherr_pending_f')) == (0x106908, 4),
        'gk20a_readl(g, ce2_intr_status_r())' in isr, '0x104908 + base' in engine and '0x104f14 + base' in engine,
        'SET_OBJECT with CE class on subchannel 0 would fail on GRCE.' in uvm, 'Flush on transfers only works when paired with a semaphore release.' in uvm,
        'PTIMER_REF_FREQ_HZ                      31250000U' in timer and '32 ns is the resolution of ptimer.' in timer and 'on Maxwell, the ptimer source\n *    frequency is 19.2 MHz' in timer,
        'aim for 31.25MHz, which gives us nanosecond timestamps' in old_timer, '.init' not in (NOUVEAU / 'subdev_timer_gk20a.c').read_text(),
        returns(time, 'timer_time_0_r', '0x00009400') and returns(time, 'timer_time_1_r', '0x00009410'),
        returns(THERM.read_text(), 'therm_gate_ctrl_r', '0x00020200 + i*4') and returns(THERM.read_text(), 'therm_gate_ctrl_eng_clk_stop_f', '0x2'),
        returns(pbdma_header, 'pbdma_hce_ctrl_r', '0x000400e4 + i*8192'), returns(fifo_header, 'fifo_intr_sched_error_code_ctxsw_timeout_v', '0x0000000a'),
        'case KEPLER_DMA_COPY_A:' in gr['gr_gk20a_is_valid_class'] and 'gr_gk20a_alloc_channel_gr_ctx(g, c)' in gr['gk20a_alloc_obj_ctx'] and 'DMA_COPY' not in gr['gk20a_alloc_obj_ctx'],
        'gr_gk20a_init_elcg_mode(g, ELCG_RUN, ENGINE_CE2_GK20A);' in gr['gk20a_init_gr_setup_hw'],
        '#ifndef CONFIG_NVGPU_NON_FUSA\n\t/*\n\t * Only compute and graphics classes need object context.' in (LATER / 'gr_setup.c').read_text(),
        all(re.search(rf'^#define NV_PPBDMA_INTR_1_HCE_{n}\s+{b}:{b} ', pbdma, re.M) for b, n in enumerate(('RE_ILLEGAL_OP', 'RE_ALIGNB', 'PRIV', 'ILLEGAL_MTHD', 'ILLEGAL_CLASS'))),
        'WFI method always applies to the engine the channel last sent methods to.' in pbdma,
        'a LaunchDMA Copy Engine Class method setup to access the physical memory aperature,\nbut the PRIV_MODE bit in the RAMFC for the loaded channel was NOT set.' in pbdma,
        returns((step7.NEWER / 'hw_ram_gk20a.h').read_text(), 'ram_fc_hce_ctrl_w', '57') and value(contents.get(('channel', 57 * 4), dict(set=0))) == 0]
    if not all(facts):
        fail(f'a source does not say what README.md leans on: {[n for n, f in enumerate(facts) if not f]}')
    return f'sources: {len(facts)} statements found where README.md names them'


def allowed(first):
    """{memory address: the word it must hold afterwards} of the three targets, from the plan alone."""
    out = {}
    for n, (at_in, at_out, pitch_in, pitch_out, line, lines) in enumerate(COPIES):
        source, target = PLACE[f'from{n + 1}'], PLACE[f'to{n + 1}']
        for y in range(lines):
            for x in range(0, line, 4):
                a, b = at_in + y * pitch_in + x, at_out + y * pitch_out + x
                if n == 2:                                          # the last page of the target is the first one the GPU sees
                    b = SIZES['to3'] - 0x1000 - (b & ~0xfff) + (b & 0xfff)
                if a >= SIZES[f'from{n + 1}'] or b >= SIZES[f'to{n + 1}'] or target + b in out:
                    fail('a line leaves its pages')
                out[target + b] = (source + a) ^ GUARD
    return out


def model(contents, first):
    """A GPU that knows only the words in memory: it takes the ring, the commands and the page table from there and does what they say."""
    memory = {a: a ^ GUARD for a in range(BLOCK, BLOCK + BLOCK_SIZE, 4)}
    for piece in ('inst', 'pd', 'pt', 'userd', 'channel', 'runlist', 'ring', 'commands', 'job'):
        memory.update((PLACE[piece] + o, 0) for o in range(0, SIZES[piece], 4))
    memory.update((PLACE[p] + o, value(e)) for (p, o), e in contents.items())
    before, table = dict(memory), pages(contents)
    at = lambda va: table[va & ~0xfff] + (va & 0xfff) if va & ~0xfff in table else fail(f'model: the GPU address {va:x} shows nothing')
    state, order, time = {}, [], 0
    for entry, count in ring(contents):
        for subchannel, method, data in decode([memory[at(entry + 4 * n)] for n in range(count)]):
            state[subchannel, method] = data
            if (subchannel, method) == (0, 0x1c):
                to, time = state[0, 0x10] << 32 | state[0, 0x14], time + 1
                for n, word in enumerate((state[0, 0x18], 0, time, 0)):
                    memory[at(to + 4 * n)] = word
                order.append(state[0, 0x18])
            elif (subchannel, method) == (4, 0x300):
                source, target, pitch_in, pitch_out, line, lines = (state[4, 0x400] << 32 | state[4, 0x404], state[4, 0x408] << 32 | state[4, 0x40c],
                                                                    *(state[4, m] for m in (0x410, 0x414, 0x418, 0x41c)))
                for y in range(lines):
                    for x in range(0, line, 4):
                        memory[at(target + y * pitch_out + x)] = memory[at(source + y * pitch_in + x)]
                order.append('copy')
    want, marks = allowed(first), {PLACE['result'] + at_ + 4 * n for at_, _ in (*MARKS, DONE) for n in range(4)}
    changed = {a for a in memory if memory[a] != before[a]}
    if changed != want.keys() | marks or any(memory[a] != w for a, w in want.items()):
        fail('model: other words changed than the plan names')
    if order != [MARKS[0][1], 'copy', MARKS[1][1], 'copy', MARKS[2][1], 'copy', MARKS[3][1], DONE[1]]:
        fail(f'model: {order}')
    if any(a & 3 for a in changed) or len({before[a] for a in before if before[a] == a ^ GUARD}) != sum(before[a] == a ^ GUARD for a in before):
        fail('model: two words of the pattern are the same')
    each = [sum(PLACE[f'to{n}'] <= a < PLACE[f'to{n}'] + SIZES[f'to{n}'] for a in want) for n in (1, 2, 3)]
    return each, len(marks), (f'model: copies {" + ".join(map(str, each))} words and writes {len(marks)} words of marks; no other word of the megabyte changes; '
                              'every word of the pattern is different, so each copied word tells where it came from')


def layout():
    """Pieces apart, on their own pages, inside the megabyte; the words of the pattern are step 7's."""
    edges = sorted((PLACE[n], PLACE[n] + SIZES[n]) for n in PLACE)
    if edges[0][0] < BLOCK + 0x10000 or edges[-1][1] > BLOCK + BLOCK_SIZE - 0x10000 or any(a[1] > b[0] for a, b in zip(edges, edges[1:])) or any(at & 0xfff for at in PLACE.values()):
        fail('the pieces overlap or touch the edge of the block')
    if f'{GUARD:#x}' not in GUARD_SOURCE.read_text():
        fail('step 7 fills the block with another pattern')
    done = json.loads(STEP7_FIELD.read_text())['decode']
    if done['judgement']['passed'] is not True or done['values']['RAM_OUTSIDE'] != '00000000':
        fail('step 7 did not pass on the tablet')
    return step6.block()


def step_7_files():
    """The files step 7's script reads are the ones its README lists."""
    rows = re.findall(r'^\| `([^`]+)` \| `([0-9a-f]{64})` \|$', (FIRST / 'README.md').read_text(), re.M)
    wrong = [f for f, want in rows if sha((FIRST / f).read_bytes()) != want]
    if wrong or len(rows) < 60:
        fail(f'files of step 7: {wrong or len(rows)}')
    return len(rows)


def kilobytes(n):
    return f'{n >> 10} KB'


def tables(contents, first):
    words = job_words(contents)
    out = [f'| `0x{PLACE[name]:08x}` | {kilobytes(size)} | {what} | `0x{first[name]:x}` | {use} |' for name, size, _, what, use in JOB] + ['']
    for n, (at_in, at_out, pitch_in, pitch_out, line, lines) in enumerate(COPIES):
        out.append(f'| {"①②③"[n]} | `0x{first[f"from{n + 1}"] + at_in:x}` | `0x{first[f"to{n + 1}"] + at_out:x}` | {lines} 行 × {line} 字节 | {pitch_in} | {pitch_out} | {lines * line // 4} |')
    out.append('')
    out += [f'| 记号 | `0x{PLACE["result"] + at:08x}` | `{payload:08x}` |' for at, payload in (*MARKS, DONE)]
    out.append('')
    row = lambda piece, o, n: ' '.join(f'{w:08x}' for w in words_of(contents, piece, o, n))
    for o, n in ((0, 2), (8, 2)):
        out.append(f'| 命令环 | `0x{PLACE["ring"] + o:08x}` | `{row("ring", o, n)}` |')
    at = 0
    for n in (8, 2, 10, 8, 10, 8, 10, 8):
        out.append(f'| 复制命令 | `0x{PLACE["job"] + 4 * at:08x}` | `{row("job", 4 * at, n)}` |')
        at += n
    if at != len(words):
        fail('the table does not show the whole job')
    out.append(f'| 完成命令 | `0x{PLACE["commands"]:08x}` | `{row("commands", 0, 10)}` |')
    for name, size, *_ in JOB:
        entry = first[name] >> 9
        out.append(f'| 页表 | `0x{PLACE["pt"] + entry:08x}` | `{row("pt", entry, 2)}` |')
    return out


def as_json(base, name, limits, first, each):
    data = json.loads(step7.as_json(base, name, limits))
    data.update(format='mocha-gpu-copy-engine-stock-sequence-1',
                meaning=data['meaning'] + '; the job in front of the "job done" command is not the stock kernel\'s: nouveau\'s copies and nvgpu\'s marks',
                copies=[dict(zip(('source', 'target', 'pitch_in', 'pitch_out', 'line', 'lines'), ('%05x' % (first[f'from{n + 1}'] + c[0]), '%05x' % (first[f'to{n + 1}'] + c[1]), *c[2:])), words=each[n])
                        for n, c in enumerate(COPIES)],
                marks=[dict(address='%08x' % (PLACE['result'] + at), payload='%08x' % payload) for at, payload in (*MARKS, DONE)],
                pages={'%05x' % va: '%08x' % at for va, at in sorted(pages(step7.plan(base)).items())}, pattern='address ^ %08x' % GUARD)
    return json.dumps(data, indent=1) + '\n'


def fresh():
    check_blobs()
    text = step7.load_sources()
    with tempfile.TemporaryDirectory() as folder:
        exe, builds = step7.compile_all(folder, text), list(step7.BUILDS)
        with concurrent.futures.ProcessPoolExecutor(5, multiprocessing.get_context('fork')) as pool:
            limits, other = pool.submit(step7.waits, exe['physical']), pool.submit(compile_theirs, Path(folder))
            derived = dict(zip(builds, pool.map(step7.derive, [exe[b] for b in builds], builds)))
            base = derived['physical']
            contents = step7.plan(base)
            name = step7.register({**step6.load_sources(), **text}, sorted({r['at'] for r in base[0] if r['kind'] in 'RW'}))
            first = mapping(contents)
            job = decode(job_words(contents))
            if job != steps(first):
                fail('the job says something else than the plan')
            each, _, line = model(contents, first)
            limits, other = limits.result(), other.result()
        notes = [layout(), step7.step_6(base), same_as_step_7(base, name, limits), by_class(job), theirs(other, job, first), line, says(text, contents),
                 f'three builds: the same order; {step7.bit_34(derived)} words differ, all by bit 34 of an address',
                 f'{step_7_files()} files step 7 is derived from are unchanged']
    return base, contents, name, limits, first, each, notes


def cited(readme):
    """Every line README.md names is there and holds what CITED says."""
    wrong = [f'{p.name}:{n}' for p, lines in CITED.items() for n, what in lines.items() if what not in p.read_text().split('\n')[n - 1]]
    names, known = set(re.findall(r'\b([\w.]+\.(?:c|h|txt)):(\d+)', readme)), {(p.name, str(n)) for p, lines in CITED.items() for n in lines}
    if wrong or names != known:
        fail(f'lines named in README.md: wrong {wrong}, not known {sorted(names - known)}, not named {sorted(known - names)}')
    return len(known)


def readme_check(lines):
    readme = (HERE / 'README.md').read_text()
    lines = [x for x in lines if x]
    missing = [x for x in lines if sum(row.startswith(x) for row in readme.splitlines()) != 1]
    extra = [x for x in re.findall(r'^\| (?:[①②③]|记号|命令环|复制命令|完成命令|页表) \| `.*$', readme, re.M) if not any(x.startswith(y) for y in lines)]
    if missing or extra:
        fail('README tables differ:\n' + '\n'.join(missing + extra))
    hashes = re.findall(r'^\| `([^`]+)` \| `([0-9a-f]{64})` \|$', readme, re.M)
    wrong = [f for f, want in hashes if sha((HERE / f).read_bytes()) != want]
    listed = {(HERE / f).resolve() for f, _ in hashes}
    used = {p.resolve() for p in (Path(__file__), DATA, STEP7_DATA, FIRST / 'stock_sequence.py', STEP7_FIELD, GUARD_SOURCE, HOST_CLASS, DMA_HEADER, THERM, *(p for p in REF.rglob('*') if p.is_file()))}
    if wrong or used - listed or len(listed) != len(hashes):
        fail(f'README hashes: wrong {wrong}, missing {sorted(map(str, used - listed))}, {len(hashes) - len(listed)} twice')
    return len(hashes)


def main():
    ap = argparse.ArgumentParser()
    for option in ('--json', '--check'):
        ap.add_argument(option, action='store_true')
    a = ap.parse_args()
    base, contents, name, limits, first, each, notes = fresh()
    lines, data = tables(contents, first), as_json(base, name, limits, first, each)
    if a.json:
        print(data, end='')
        return
    if a.check:
        if DATA.read_text() != data:
            fail('stock-sequence.json differs')
        notes.append(f'README.md: tables, {readme_check(lines)} hashes and {cited((HERE / "README.md").read_text())} named lines agree')
    else:
        print('\n'.join(lines + ['']))
    print('\n'.join(notes))
    print(f'OK: {len(job_words(contents))} words in the job, {len(pages(contents))} pages shown, {sum(each)} words copied')


if __name__ == '__main__':
    main()
