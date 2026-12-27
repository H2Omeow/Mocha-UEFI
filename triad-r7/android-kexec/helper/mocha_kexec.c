/*
 * mocha-kexec: RAM-only launcher for the Mocha (Xiaomi Mi Pad 1) Windows firmware.
 *
 * It loads the kernel member of one allow-listed Android-v0 image at
 * 0x80A00000 with kexec_load.  Only in --go does it take CPU1-3 offline (through
 * cpuquiet's per-CPU "active" files when cpuquiet is present, else through the
 * Linux hotplug files) and ask the running kernel to execute it.  --cpu-probe
 * does the CPU step alone and undoes it.
 * On Tegra kernels the ROM starts with the Tegra cpuquiet driver disabled
 * (tegra_cpuquiet/enable 0), and then "active" requests have no effect; for
 * the CPU step only, the driver is enabled with LP-cluster switching off
 * (no_lp 1), and both values are put back on every way out except the jump.
 * It never opens a block device or partition, and the only files it writes are
 * the Linux sysfs control files listed in the PATH_* constants below.
 * Each image states whether the SD card must be present (firmware that boots
 * Windows from it) or absent (self-contained RAM images); no SD/USB volume may
 * be mounted by Android when it runs.
 * Design and limits: triad-r7/android-kexec/PLAN.md.
 *
 * Build MK_HOST_TEST only for the offline checks: it prefixes every system
 * path with $MK_ROOT and replaces the three system calls with logged stubs.
 */
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

#define MK_VERSION "mocha-kexec 3"
#define LOAD_ADDR 0x80A00000UL
#define PAGE_BYTES 4096UL
#define BOOT_PAGE 2048UL
#define MEM_MARGIN_KIB 65536UL
#define CPU_COUNT 4
#define OFFLINE_POLLS 50
#define POLL_MS 100

#define PATH_KEXEC_LOADED "/sys/kernel/kexec_loaded"
#define PATH_IOMEM "/proc/iomem"
#define PATH_CMDLINE "/proc/cmdline"
#define PATH_MEMINFO "/proc/meminfo"
#define PATH_CPU_ONLINE "/sys/devices/system/cpu/online"
#define PATH_CPU_N_ONLINE "/sys/devices/system/cpu/cpu%d/online"
#define PATH_CPU_N_ACTIVE "/sys/devices/system/cpu/cpu%d/cpuquiet/active"
#define PATH_CQ_DIR "/sys/devices/system/cpu/cpuquiet"
#define PATH_CQ_CURRENT "/sys/devices/system/cpu/cpuquiet/current_governor"
#define PATH_CQ_AVAILABLE "/sys/devices/system/cpu/cpuquiet/available_governors"
#define PATH_TEGRA_ENABLE "/sys/devices/system/cpu/cpuquiet/tegra_cpuquiet/enable"
#define PATH_TEGRA_NO_LP "/sys/devices/system/cpu/cpuquiet/tegra_cpuquiet/no_lp"
#define PATH_CLUSTER_ACTIVE "/sys/kernel/cluster/active"
#define PATH_MOUNTS "/proc/mounts"
#define PATH_MEDIA_RW "/mnt/media_rw/"
#define PATH_MMC_TYPE "/sys/block/mmcblk%d/device/type"

enum { RC_OK = 0, RC_USAGE = 1, RC_CHECK = 2, RC_LOAD = 3, RC_CPU = 4, RC_RETURNED = 5, RC_ROLLBACK = 6 };

struct allowed {
	const char *name;
	const char *sha256;
	unsigned long long bytes;
	unsigned long kernel_bytes;
	int sd; /* SD_ABSENT or SD_PRESENT */
};
enum { SD_ABSENT = 0, SD_PRESENT = 1 };

/* Only single-core images that have already been booted on the tablet by fastboot. */
static const struct allowed ALLOWED[] = {
	/* Passive WinPE RAM image (disk inside the image); 2026-12-09 fastboot boot. */
	{"mocha-triad-passive-audio-live-1.img",
	 "95a10beb0191a88a612728b3847c22c90784f9a116efc8ad4de3fa10cf305d89",
	 269520896ULL, 0x101083d5UL, SD_ABSENT},
	/* R6 desktop firmware: boots the Windows installed on the SD card; accepted 2026-11-29. */
	{"mocha-tf-r6.img",
	 "c56fa2f65b9c1478d840f90a4bb10f1b0240c88857c381c0bfdfe4e0a8d9947c",
	 1320960ULL, 0x141dc5UL, SD_PRESENT},
#ifdef MK_TEST_ENTRY
	MK_TEST_ENTRY,
#endif
};
#define N_ALLOWED (sizeof ALLOWED / sizeof ALLOWED[0])

static const char *const IMAGE_DIRS[] = {
	"/data/media/0/Download/Mocha-kexec",
	"/storage/emulated/0/Download/Mocha-kexec",
	"/sdcard/Download/Mocha-kexec",
};
#define N_IMAGE_DIRS (sizeof IMAGE_DIRS / sizeof IMAGE_DIRS[0])

#ifdef __ANDROID__
/* Static bionic on 32-bit ARM refuses to start unless the TLS segment is at
 * least 32-byte aligned; this unused variable raises the segment alignment. */
__thread volatile char mk_tls_align[32] __attribute__((aligned(32)));
#endif

/* 32-bit layout of struct kexec_segment, as the ARM kernel expects it. */
struct mk_segment {
	const void *buf;
	size_t bufsz;
	unsigned long mem;
	size_t memsz;
};

/* ------------------------------------------------------------------ */
/* Platform layer: the only place that differs between device and test. */

#ifdef MK_HOST_TEST
static const char *root_prefix(void)
{
	const char *r = getenv("MK_ROOT");
	return r ? r : "/nonexistent-mk-root";
}
static void trace(const char *fmt, ...)
{
	char p[4096];
	FILE *f;
	va_list ap;
	snprintf(p, sizeof p, "%s/trace.log", root_prefix());
	f = fopen(p, "a");
	if (!f)
		return;
	va_start(ap, fmt);
	vfprintf(f, fmt, ap);
	va_end(ap);
	fputc('\n', f);
	fclose(f);
}
static int env_is(const char *name, const char *value)
{
	const char *v = getenv(name);
	return v && strcmp(v, value) == 0;
}
#else
static const char *root_prefix(void) { return ""; }
#endif

static void sys_path(char *out, size_t n, const char *p)
{
	snprintf(out, n, "%s%s", root_prefix(), p);
}

/* ------------------------------------------------------------------ */
/* SHA-256 */

struct sha256 {
	uint32_t h[8];
	uint64_t len;
	unsigned char buf[64];
	size_t fill;
};

static const uint32_t K256[64] = {
	0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
	0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
	0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
	0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
	0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
	0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
	0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
	0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
};

#define ROR(x, n) (((x) >> (n)) | ((x) << (32 - (n))))

static void sha256_block(struct sha256 *s, const unsigned char *p)
{
	uint32_t w[64], a, b, c, d, e, f, g, h, t1, t2;
	int i;
	for (i = 0; i < 16; i++)
		w[i] = (uint32_t)p[4 * i] << 24 | (uint32_t)p[4 * i + 1] << 16 |
		       (uint32_t)p[4 * i + 2] << 8 | (uint32_t)p[4 * i + 3];
	for (i = 16; i < 64; i++)
		w[i] = (ROR(w[i - 2], 17) ^ ROR(w[i - 2], 19) ^ (w[i - 2] >> 10)) + w[i - 7] +
		       (ROR(w[i - 15], 7) ^ ROR(w[i - 15], 18) ^ (w[i - 15] >> 3)) + w[i - 16];
	a = s->h[0]; b = s->h[1]; c = s->h[2]; d = s->h[3];
	e = s->h[4]; f = s->h[5]; g = s->h[6]; h = s->h[7];
	for (i = 0; i < 64; i++) {
		t1 = h + (ROR(e, 6) ^ ROR(e, 11) ^ ROR(e, 25)) + ((e & f) ^ (~e & g)) + K256[i] + w[i];
		t2 = (ROR(a, 2) ^ ROR(a, 13) ^ ROR(a, 22)) + ((a & b) ^ (a & c) ^ (b & c));
		h = g; g = f; f = e; e = d + t1; d = c; c = b; b = a; a = t1 + t2;
	}
	s->h[0] += a; s->h[1] += b; s->h[2] += c; s->h[3] += d;
	s->h[4] += e; s->h[5] += f; s->h[6] += g; s->h[7] += h;
}

static void sha256_init(struct sha256 *s)
{
	static const uint32_t iv[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
				       0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
	memcpy(s->h, iv, sizeof iv);
	s->len = 0;
	s->fill = 0;
}

static void sha256_update(struct sha256 *s, const unsigned char *p, size_t n)
{
	s->len += n;
	if (s->fill) {
		size_t take = 64 - s->fill < n ? 64 - s->fill : n;
		memcpy(s->buf + s->fill, p, take);
		s->fill += take;
		p += take;
		n -= take;
		if (s->fill < 64)
			return;
		sha256_block(s, s->buf);
		s->fill = 0;
	}
	for (; n >= 64; p += 64, n -= 64)
		sha256_block(s, p);
	memcpy(s->buf, p, n);
	s->fill = n;
}

static void sha256_hex(struct sha256 *s, char out[65])
{
	unsigned char pad[72];
	uint64_t bits = s->len * 8;
	size_t padn = (s->fill < 56 ? 56 : 120) - s->fill;
	int i;
	memset(pad, 0, sizeof pad);
	pad[0] = 0x80;
	for (i = 0; i < 8; i++)
		pad[padn + i] = (unsigned char)(bits >> (56 - 8 * i));
	sha256_update(s, pad, padn + 8);
	for (i = 0; i < 8; i++)
		snprintf(out + 8 * i, 9, "%08x", (unsigned)s->h[i]);
}

static void sha256_of(const unsigned char *p, size_t n, char out[65])
{
	struct sha256 s;
	sha256_init(&s);
	while (n) {
		size_t take = n > (64UL << 20) ? (64UL << 20) : n;
		sha256_update(&s, p, take);
		p += take;
		n -= take;
	}
	sha256_hex(&s, out);
}

/* ------------------------------------------------------------------ */
/* Small helpers */

static void say(const char *fmt, ...)
{
	va_list ap;
	va_start(ap, fmt);
	vprintf(fmt, ap);
	va_end(ap);
	putchar('\n');
	fflush(stdout);
}

static int fail(int rc, const char *fmt, ...)
{
	va_list ap;
	printf("FAIL: ");
	va_start(ap, fmt);
	vprintf(fmt, ap);
	va_end(ap);
	putchar('\n');
	fflush(stdout);
	return rc;
}

/* Reads a whole small system file. Returns its length, or -1. */
static long read_sys(const char *path, char *buf, size_t n)
{
	char p[4096];
	int fd;
	long got = 0;
	ssize_t r;
	sys_path(p, sizeof p, path);
	fd = open(p, O_RDONLY | O_CLOEXEC);
	if (fd < 0)
		return -1;
	while ((size_t)got < n - 1 && (r = read(fd, buf + got, n - 1 - got)) > 0)
		got += r;
	close(fd);
	buf[got] = 0;
	return got;
}

static void trim(char *s)
{
	size_t n = strlen(s);
	while (n && isspace((unsigned char)s[n - 1]))
		s[--n] = 0;
}

static int exists_sys(const char *path)
{
	char p[4096];
	struct stat st;
	sys_path(p, sizeof p, path);
	return stat(p, &st) == 0;
}

#ifdef MK_HOST_TEST
static void host_cpu_model(void);
#endif

static int write_sys(const char *path, const char *value)
{
	char p[4096];
	int fd;
	size_t n = strlen(value);
	ssize_t w;
	sys_path(p, sizeof p, path);
#ifdef MK_HOST_TEST
	trace("write %s %s", path, value);
	{
		char refuse[64], refuse_cq[80];
		const char *r = getenv("MK_REFUSE_CPU") ? getenv("MK_REFUSE_CPU") : "x";
		snprintf(refuse, sizeof refuse, "/sys/devices/system/cpu/cpu%s/online", r);
		snprintf(refuse_cq, sizeof refuse_cq, "/sys/devices/system/cpu/cpu%s/cpuquiet/active", r);
		if ((strcmp(path, refuse) == 0 || strcmp(path, refuse_cq) == 0) && strcmp(value, "0") == 0) {
			errno = EBUSY;
			return -1;
		}
		if (getenv("MK_REFUSE_PATH") && strcmp(path, getenv("MK_REFUSE_PATH")) == 0) {
			errno = EACCES;
			return -1;
		}
	}
#endif
	fd = open(p, O_WRONLY | O_TRUNC | O_CLOEXEC);
	if (fd < 0)
		return -1;
	w = write(fd, value, n);
	if (close(fd) != 0 || w != (ssize_t)n)
		return -1;
#ifdef MK_HOST_TEST
	host_cpu_model();
#endif
	return 0;
}

/* Parses a Linux CPU list such as "0-3" or "0,2-3" into a bit mask. */
static int parse_cpu_list(const char *s, unsigned *mask)
{
	*mask = 0;
	while (*s && !isspace((unsigned char)*s)) {
		char *end;
		long a = strtol(s, &end, 10), b;
		if (end == s || a < 0 || a > 31)
			return -1;
		b = a;
		s = end;
		if (*s == '-') {
			b = strtol(s + 1, &end, 10);
			if (end == s + 1 || b < a || b > 31)
				return -1;
			s = end;
		}
		for (; a <= b; a++)
			*mask |= 1U << a;
		if (*s == ',')
			s++;
		else if (*s && !isspace((unsigned char)*s))
			return -1;
	}
	return 0;
}

static int online_mask(unsigned *mask)
{
	char buf[128];
#ifdef MK_HOST_TEST
	host_cpu_model();
#endif
	if (read_sys(PATH_CPU_ONLINE, buf, sizeof buf) <= 0)
		return -1;
	return parse_cpu_list(buf, mask);
}

#ifdef MK_HOST_TEST
/* Test model of the kernel and of cpuquiet (an assumption, not the Tegra driver):
 * - with cpuquiet, a CPU follows its "active" file only while the Tegra driver
 *   is enabled (tegra_cpuquiet/enable is 1, or that file does not exist);
 * - without an "active" file, a CPU follows its own online file;
 * - MK_SLOW_CPU=n goes offline, MK_SLOW_WAKE=n comes back, only on the fifth
 *   model step after the request; MK_STUCK_CPU=n never goes offline (also on
 *   the hotplug path); MK_NO_WAKE=n never comes back;
 * - MK_LP_AFTER: the cluster file reads LP once only CPU0 is online while
 *   no_lp is 0. */
static int env_cpu(const char *name, int n)
{
	const char *v = getenv(name);
	return v && atoi(v) == n;
}

static void host_put(const char *path, const char *value)
{
	char p[4096];
	FILE *f;
	sys_path(p, sizeof p, path);
	f = fopen(p, "w");
	if (f) {
		fprintf(f, "%s\n", value);
		fclose(f);
	}
}

/* Steps counted while CPU n has a pending slow change; reset clears it. */
static int host_step(int n, int reset)
{
	char p[4096], buf[32] = "0";
	FILE *f;
	int c;
	snprintf(p, sizeof p, "%s/slow.cpu%d", root_prefix(), n);
	f = fopen(p, "r");
	if (f) {
		if (!fgets(buf, sizeof buf, f))
			buf[0] = 0;
		fclose(f);
	}
	c = reset ? 0 : atoi(buf) + 1;
	f = fopen(p, "w");
	if (f) {
		fprintf(f, "%d\n", c);
		fclose(f);
	}
	return c;
}

static void host_cpu_model(void)
{
	unsigned mask = 1;
	char buf[32], path[128], list[64] = "";
	int n, driver = 1;
	if (read_sys(PATH_TEGRA_ENABLE, buf, sizeof buf) > 0)
		driver = buf[0] == '1';
	for (n = 1; n < CPU_COUNT; n++) {
		int on, want;
		snprintf(path, sizeof path, PATH_CPU_N_ONLINE, n);
		on = read_sys(path, buf, sizeof buf) > 0 && buf[0] == '1';
		snprintf(path, sizeof path, PATH_CPU_N_ACTIVE, n);
		if (read_sys(path, buf, sizeof buf) > 0) {
			want = buf[0] == '1';
			if (driver && want != on) {
				int blocked = want ? env_cpu("MK_NO_WAKE", n) : env_cpu("MK_STUCK_CPU", n);
				int slow = want ? env_cpu("MK_SLOW_WAKE", n) : env_cpu("MK_SLOW_CPU", n);
				if (!blocked && (!slow || host_step(n, 0) >= 5)) {
					on = want;
					host_step(n, 1);
				}
			}
			snprintf(path, sizeof path, PATH_CPU_N_ONLINE, n);
			host_put(path, on ? "1" : "0");
		} else if (env_cpu("MK_STUCK_CPU", n)) {
			on = 1;
		}
		if (on)
			mask |= 1U << n;
	}
	/* Same range format as the kernel: "0-3", "0-1,3", "0". */
	for (n = 0; n < CPU_COUNT;) {
		int last = n;
		size_t l = strlen(list);
		if (!(mask & (1U << n))) {
			n++;
			continue;
		}
		while (last + 1 < CPU_COUNT && (mask & (1U << (last + 1))))
			last++;
		if (last == n)
			snprintf(list + l, sizeof list - l, "%s%d", l ? "," : "", n);
		else
			snprintf(list + l, sizeof list - l, "%s%d-%d", l ? "," : "", n, last);
		n = last + 1;
	}
	host_put(PATH_CPU_ONLINE, list);
	if (getenv("MK_LP_AFTER") && mask == 1 && read_sys(PATH_TEGRA_NO_LP, buf, sizeof buf) > 0 && buf[0] == '0')
		host_put(PATH_CLUSTER_ACTIVE, "LP");
}
#endif

/* memparse-style number: decimal or 0x hex, optional K/M/G suffix. */
static int parse_size(const char *s, const char **end, unsigned long long *v)
{
	char *e;
	*v = strtoull(s, &e, 0);
	if (e == s)
		return -1;
	switch (*e) {
	case 'G': case 'g': *v <<= 30; e++; break;
	case 'M': case 'm': *v <<= 20; e++; break;
	case 'K': case 'k': *v <<= 10; e++; break;
	default: break;
	}
	*end = e;
	return 0;
}

/* ------------------------------------------------------------------ */
/* Image and plan */

struct plan {
	const struct allowed *entry;
	char path[1024];
	const unsigned char *map;
	size_t map_bytes;
	struct mk_segment seg;
	unsigned long entry_addr;
};

static int find_image(const char *explicit_path, struct plan *pl)
{
	size_t d, a;
	char p[1024];
	struct stat st;
	if (explicit_path) {
		snprintf(pl->path, sizeof pl->path, "%s", explicit_path);
		return 0;
	}
	for (d = 0; d < N_IMAGE_DIRS; d++)
		for (a = 0; a < N_ALLOWED; a++) {
			snprintf(p, sizeof p, "%s%s/%s", root_prefix(), IMAGE_DIRS[d], ALLOWED[a].name);
			if (stat(p, &st) == 0) {
				snprintf(pl->path, sizeof pl->path, "%s", p);
				return 0;
			}
		}
	return -1;
}

static uint32_t le32(const unsigned char *p)
{
	return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

static int check_image(struct plan *pl)
{
	int fd;
	struct stat st;
	char hex[65];
	size_t a;
	const unsigned char *h;
	uint32_t kernel_bytes;

	fd = open(pl->path, O_RDONLY | O_CLOEXEC);
	if (fd < 0 || fstat(fd, &st) != 0 || !S_ISREG(st.st_mode))
		return fail(RC_CHECK, "cannot open image %s (%s)", pl->path, strerror(errno));
	if (st.st_size < (off_t)BOOT_PAGE) {
		close(fd);
		return fail(RC_CHECK, "image too short");
	}
	pl->map_bytes = (size_t)st.st_size;
	pl->map = mmap(NULL, pl->map_bytes, PROT_READ, MAP_PRIVATE, fd, 0);
	close(fd);
	if (pl->map == MAP_FAILED) {
		pl->map = NULL;
		return fail(RC_CHECK, "cannot map image (%s)", strerror(errno));
	}
	madvise((void *)pl->map, pl->map_bytes, MADV_SEQUENTIAL);
	say("image=%s", pl->path);
	say("image_bytes=%zu", pl->map_bytes);
	sha256_of(pl->map, pl->map_bytes, hex);
	say("image_sha256=%s", hex);
	for (a = 0; a < N_ALLOWED; a++)
		if (strcmp(hex, ALLOWED[a].sha256) == 0)
			break;
	if (a == N_ALLOWED)
		return fail(RC_CHECK, "image SHA-256 is not on the allow-list");
	pl->entry = &ALLOWED[a];
	if (pl->map_bytes != pl->entry->bytes)
		return fail(RC_CHECK, "image length differs from the allow-list");

	h = pl->map;
	kernel_bytes = le32(h + 8);
	if (memcmp(h, "ANDROID!", 8) != 0)
		return fail(RC_CHECK, "no Android boot header");
	if (le32(h + 16) != 0 || le32(h + 24) != 0 || le32(h + 36) != BOOT_PAGE || le32(h + 40) != 0)
		return fail(RC_CHECK, "unexpected Android header fields (ramdisk/second/page/version)");
	if (kernel_bytes != pl->entry->kernel_bytes || kernel_bytes == 0)
		return fail(RC_CHECK, "kernel member length differs from the allow-list");
	if (pl->map_bytes != BOOT_PAGE + ((kernel_bytes + BOOT_PAGE - 1) / BOOT_PAGE) * BOOT_PAGE)
		return fail(RC_CHECK, "file length does not match the header");

	pl->seg.buf = pl->map + BOOT_PAGE;
	pl->seg.bufsz = kernel_bytes;
	pl->seg.mem = LOAD_ADDR;
	pl->seg.memsz = (kernel_bytes + PAGE_BYTES - 1) & ~(PAGE_BYTES - 1);
	pl->entry_addr = LOAD_ADDR;
	say("allowed=%s", pl->entry->name);
	say("segment_mem=0x%08lx segment_memsz=0x%08lx segment_bufsz=0x%08lx entry=0x%08lx",
	    pl->seg.mem, (unsigned long)pl->seg.memsz, (unsigned long)pl->seg.bufsz, pl->entry_addr);
	return RC_OK;
}

static int check_memory_map(const struct plan *pl)
{
	static char buf[65536];
	char *line, *save = NULL;
	unsigned long long lo = pl->seg.mem, hi = pl->seg.mem + pl->seg.memsz - 1;
	int inside = 0;

	if (read_sys(PATH_IOMEM, buf, sizeof buf) <= 0)
		return fail(RC_CHECK, "cannot read %s", PATH_IOMEM);
	for (line = strtok_r(buf, "\n", &save); line; line = strtok_r(NULL, "\n", &save)) {
		unsigned long long a, b;
		char *e;
		if (isspace((unsigned char)line[0]))
			continue;
		a = strtoull(line, &e, 16);
		if (*e != '-')
			continue;
		b = strtoull(e + 1, &e, 16);
		if (!strstr(e, ": System RAM"))
			continue;
		say("system_ram=0x%08llx-0x%08llx", a, b);
		if (a <= lo && hi <= b)
			inside = 1;
	}
	if (!inside)
		return fail(RC_CHECK, "segment 0x%08llx-0x%08llx is not inside one System RAM range", lo, hi);

	if (read_sys(PATH_CMDLINE, buf, sizeof buf) <= 0)
		return fail(RC_CHECK, "cannot read %s", PATH_CMDLINE);
	for (line = strtok_r(buf, " \n", &save); line; line = strtok_r(NULL, " \n", &save)) {
		char *eq = strchr(line, '=');
		const char *e;
		unsigned long long size, addr;
		if (!eq || strncmp(line, "mem=", 4) == 0 || strncmp(line, "ddr_die=", 8) == 0)
			continue;
		if (parse_size(eq + 1, &e, &size) != 0 || *e != '@' || parse_size(e + 1, &e, &addr) != 0 || *e)
			continue;
		if (size && addr <= hi && lo <= addr + size - 1)
			return fail(RC_CHECK, "segment overlaps reserved region %s", line);
	}
	say("memory_map=ok");
	return RC_OK;
}

static int check_system(const struct plan *pl)
{
	char buf[4096];
	unsigned mask;
	unsigned long avail = 0;
	char *p;
	int n;

	if (read_sys(PATH_KEXEC_LOADED, buf, sizeof buf) <= 0)
		return fail(RC_CHECK, "kernel has no kexec (%s missing)", PATH_KEXEC_LOADED);
	trim(buf);
	say("kexec_loaded=%s", buf);

	if (read_sys(PATH_MEMINFO, buf, sizeof buf) <= 0 || !(p = strstr(buf, "MemAvailable:")))
		return fail(RC_CHECK, "cannot read MemAvailable");
	avail = strtoul(p + 13, NULL, 10);
	say("mem_available_kib=%lu need_kib=%lu", avail, (unsigned long)(pl->seg.memsz / 1024 + MEM_MARGIN_KIB));
	if (avail < pl->seg.memsz / 1024 + MEM_MARGIN_KIB)
		return fail(RC_CHECK, "not enough available memory");

	if (online_mask(&mask) != 0)
		return fail(RC_CHECK, "cannot read %s", PATH_CPU_ONLINE);
	say("cpu_online_mask=0x%x", mask);
	if (!(mask & 1))
		return fail(RC_CHECK, "CPU0 is not online");
	for (n = 1; n < CPU_COUNT; n++) {
		char path[128];
		snprintf(path, sizeof path, exists_sys(PATH_CQ_DIR) ? PATH_CPU_N_ACTIVE : PATH_CPU_N_ONLINE, n);
		if ((mask & (1U << n)) && !exists_sys(path))
			return fail(RC_CHECK, "cpu%d is online but has no hotplug control", n);
	}
	if (exists_sys(PATH_CQ_DIR)) {
		char avail_g[512];
		if (read_sys(PATH_CQ_CURRENT, buf, 128) <= 0 || read_sys(PATH_CQ_AVAILABLE, avail_g, sizeof avail_g) <= 0)
			return fail(RC_CHECK, "cannot read cpuquiet governor");
		trim(buf);
		say("cpuquiet_governor=%s", buf);
		if (!strstr(avail_g, "userspace"))
			return fail(RC_CHECK, "cpuquiet has no userspace governor");
		if (exists_sys(PATH_TEGRA_ENABLE)) {
			char e[32], l[32];
			if (read_sys(PATH_TEGRA_ENABLE, e, sizeof e) <= 0 || read_sys(PATH_TEGRA_NO_LP, l, sizeof l) <= 0)
				return fail(RC_CHECK, "cannot read tegra_cpuquiet enable and no_lp");
			trim(e);
			trim(l);
			say("tegra_cpuquiet_enable=%s no_lp=%s", e, l);
		}
	} else {
		say("cpuquiet_governor=absent");
	}
	return RC_OK;
}

static int check_storage(const struct plan *pl)
{
	static char buf[65536];
	char *line, *save = NULL;
	int d, sd = 0;

	if (read_sys(PATH_MOUNTS, buf, sizeof buf) <= 0)
		return fail(RC_CHECK, "cannot read %s", PATH_MOUNTS);
	for (line = strtok_r(buf, "\n", &save); line; line = strtok_r(NULL, "\n", &save)) {
		char *sp = strchr(line, ' ');
		if (sp && strncmp(sp + 1, PATH_MEDIA_RW, strlen(PATH_MEDIA_RW)) == 0)
			return fail(RC_CHECK, "Android has external storage mounted (%.*s); eject the SD card in Settings first",
				    (int)strcspn(sp + 1, " "), sp + 1);
	}
	for (d = 0; d < 8; d++) {
		char path[64], type[16];
		snprintf(path, sizeof path, PATH_MMC_TYPE, d);
		if (read_sys(path, type, sizeof type) > 0) {
			trim(type);
			if (strcmp(type, "SD") == 0)
				sd = 1;
		}
	}
	say("sd_card=%s required=%s", sd ? "present" : "absent", pl->entry->sd == SD_PRESENT ? "present" : "absent");
	if (pl->entry->sd == SD_PRESENT && !sd)
		return fail(RC_CHECK, "this firmware boots Windows from the SD card, but no SD card is present");
	if (pl->entry->sd == SD_ABSENT && sd)
		return fail(RC_CHECK, "this RAM image must run with the SD card removed");
	return RC_OK;
}

static int run_check(const char *explicit_path, struct plan *pl)
{
	int rc;
	say("%s", MK_VERSION);
	if (find_image(explicit_path, pl) != 0)
		return fail(RC_CHECK, "no allow-listed image found under Download/Mocha-kexec");
	if ((rc = check_image(pl)) != RC_OK)
		return rc;
	if ((rc = check_memory_map(pl)) != RC_OK)
		return rc;
	if ((rc = check_storage(pl)) != RC_OK)
		return rc;
	if ((rc = check_system(pl)) != RC_OK)
		return rc;
	say("CHECK OK");
	return RC_OK;
}

/* ------------------------------------------------------------------ */
/* System calls */

#define MK_REBOOT_MAGIC1 0xfee1deadUL
#define MK_REBOOT_MAGIC2 672274793UL
#define MK_REBOOT_CMD_KEXEC 0x45584543UL

static int sys_kexec_load(unsigned long entry, unsigned long nr, const struct mk_segment *segs)
{
#ifdef MK_HOST_TEST
	unsigned long i;
	trace("kexec_load entry=0x%08lx nr=%lu flags=0", entry, nr);
	for (i = 0; i < nr; i++) {
		char hex[65];
		sha256_of(segs[i].buf, segs[i].bufsz, hex);
		trace("segment mem=0x%08lx memsz=0x%08lx bufsz=0x%08lx buf_sha256=%s", segs[i].mem,
		      (unsigned long)segs[i].memsz, (unsigned long)segs[i].bufsz, hex);
	}
	if (nr && env_is("MK_FAIL_KEXEC", "1")) {
		errno = EINVAL;
		return -1;
	}
	return 0;
#else
	return (int)syscall(__NR_kexec_load, entry, nr, segs, 0UL);
#endif
}

static void sys_sync(void)
{
#ifdef MK_HOST_TEST
	trace("sync");
#else
	sync();
#endif
}

static void sys_sleep_ms(unsigned ms)
{
#ifdef MK_HOST_TEST
	(void)ms; /* the host model advances per poll instead */
#else
	usleep(ms * 1000U);
#endif
}

static int sys_reboot_kexec(void)
{
#ifdef MK_HOST_TEST
	trace("reboot_kexec");
	if (env_is("MK_REBOOT_RETURNS", "1")) {
		errno = EPERM;
		return -1;
	}
	exit(99); /* models the jump: nothing after this point runs */
#else
	return (int)syscall(__NR_reboot, MK_REBOOT_MAGIC1, MK_REBOOT_MAGIC2, MK_REBOOT_CMD_KEXEC, NULL);
#endif
}

static int is_root(void)
{
#ifdef MK_HOST_TEST
	return 1;
#else
	return geteuid() == 0;
#endif
}

static int do_load(const struct plan *pl)
{
	if (sys_kexec_load(pl->entry_addr, 1, &pl->seg) != 0)
		return fail(RC_LOAD, "kexec_load failed (%s)", strerror(errno));
	say("LOADED");
	return RC_OK;
}

static int do_unload(void)
{
	if (sys_kexec_load(0, 0, NULL) != 0)
		return fail(RC_LOAD, "kexec unload failed (%s)", strerror(errno));
	say("UNLOADED");
	return RC_OK;
}

/* ------------------------------------------------------------------ */
/* --go: CPU1-3 offline, then execute. */

struct rollback {
	char governor[128];
	int governor_changed;
	char enable[32];
	int enable_changed;
	char no_lp[32];
	int no_lp_changed;
	int cq;
	int offlined[CPU_COUNT];
	int loaded;
};

static int request_cpu(const struct rollback *rb, int n, int up)
{
	char path[128];
	snprintf(path, sizeof path, rb->cq ? PATH_CPU_N_ACTIVE : PATH_CPU_N_ONLINE, n);
	return write_sys(path, up ? "1" : "0");
}

static int only_cpu0(void)
{
	unsigned mask;
	return online_mask(&mask) == 0 && mask == 1;
}

static int cpus_online(unsigned want)
{
	unsigned mask;
	return online_mask(&mask) == 0 && (mask & want) == want;
}

/* Read-only: where the cluster file exists, CPU0 must be on the G cluster. */
static int check_cluster(void)
{
	char buf[32];
	if (!exists_sys(PATH_CLUSTER_ACTIVE)) {
		say("cluster=unknown");
		return RC_OK;
	}
	buf[0] = 0;
	if (read_sys(PATH_CLUSTER_ACTIVE, buf, sizeof buf) <= 0)
		return fail(RC_CPU, "cannot read %s", PATH_CLUSTER_ACTIVE);
	trim(buf);
	if (strcmp(buf, "G") != 0)
		return fail(RC_CPU, "CPU0 is not on the G cluster (cluster=%s)", buf);
	say("cluster=G");
	return RC_OK;
}

/* Sets a sysfs value, keeping the old one for the rollback; verifies by reading back. */
static int set_knob(const char *path, const char *value, char *saved, size_t n, int *changed)
{
	char buf[32];
	if (read_sys(path, saved, n) <= 0)
		return fail(RC_CPU, "cannot read %s", path);
	trim(saved);
	if (strcmp(saved, value) != 0) {
		if (write_sys(path, value) != 0)
			return fail(RC_CPU, "cannot write %s to %s (%s)", value, path, strerror(errno));
		*changed = 1;
	}
	if (read_sys(path, buf, sizeof buf) <= 0 || (trim(buf), strcmp(buf, value) != 0))
		return fail(RC_CPU, "%s did not change to %s", path, value);
	return RC_OK;
}

static int roll_back(struct rollback *rb)
{
	int n, i, bad = 0;
	unsigned mask = 0, want = 0;
	for (n = CPU_COUNT - 1; n >= 1; n--)
		if (rb->offlined[n]) {
			if (request_cpu(rb, n, 1) != 0) {
				say("rollback: cpu%d could not be requested back online", n);
				bad = 1;
			} else {
				want |= 1U << n;
			}
			rb->offlined[n] = 0;
		}
	/* Wait for the cores before the Tegra driver is switched off again. */
	for (i = 0; want && i < OFFLINE_POLLS && !cpus_online(want); i++)
		sys_sleep_ms(POLL_MS);
	if (want && !cpus_online(want)) {
		say("rollback: CPUs not back online after %d ms; a normal reboot brings them back", OFFLINE_POLLS * POLL_MS);
		bad = 1;
	}
	if (rb->enable_changed && write_sys(PATH_TEGRA_ENABLE, rb->enable) != 0) {
		say("rollback: tegra_cpuquiet enable could not be restored to %s", rb->enable);
		bad = 1;
	}
	if (rb->no_lp_changed && write_sys(PATH_TEGRA_NO_LP, rb->no_lp) != 0) {
		say("rollback: tegra_cpuquiet no_lp could not be restored to %s", rb->no_lp);
		bad = 1;
	}
	if (rb->governor_changed && write_sys(PATH_CQ_CURRENT, rb->governor) != 0) {
		say("rollback: cpuquiet governor could not be restored to %s", rb->governor);
		bad = 1;
	}
	if (rb->loaded && sys_kexec_load(0, 0, NULL) != 0) {
		say("rollback: kexec image could not be unloaded");
		bad = 1;
	}
	if (online_mask(&mask) == 0)
		say("cpu_online_mask=0x%x", mask);
	say(bad ? "ROLLBACK INCOMPLETE" : "ROLLED BACK");
	return bad;
}

/* Leaves only CPU0 online, on the G cluster where that can be read. On failure the caller rolls back. */
static int cpus_down(struct rollback *rb)
{
	unsigned mask;
	char buf[128];
	int n, i, rc;

	rb->cq = exists_sys(PATH_CQ_DIR);
	if (rb->cq) {
		if (read_sys(PATH_CQ_CURRENT, rb->governor, sizeof rb->governor) <= 0)
			return fail(RC_CPU, "cannot read cpuquiet governor");
		trim(rb->governor);
		if (strcmp(rb->governor, "userspace") != 0) {
			if (write_sys(PATH_CQ_CURRENT, "userspace") != 0)
				return fail(RC_CPU, "cannot set cpuquiet governor to userspace (%s)", strerror(errno));
			rb->governor_changed = 1;
		}
		if (read_sys(PATH_CQ_CURRENT, buf, sizeof buf) <= 0 || (trim(buf), strcmp(buf, "userspace") != 0))
			return fail(RC_CPU, "cpuquiet governor did not change to userspace");
		say("cpuquiet_governor=userspace");
		if (exists_sys(PATH_TEGRA_ENABLE)) {
			if ((rc = set_knob(PATH_TEGRA_NO_LP, "1", rb->no_lp, sizeof rb->no_lp, &rb->no_lp_changed)) != RC_OK)
				return rc;
			if ((rc = set_knob(PATH_TEGRA_ENABLE, "1", rb->enable, sizeof rb->enable, &rb->enable_changed)) != RC_OK)
				return rc;
			say("tegra_cpuquiet no_lp=1 enable=1 (was no_lp=%s enable=%s)", rb->no_lp, rb->enable);
		}
	}
	if (online_mask(&mask) != 0)
		return fail(RC_CPU, "cannot read %s", PATH_CPU_ONLINE);
	for (n = CPU_COUNT - 1; n >= 1; n--) {
		if (!(mask & (1U << n)))
			continue;
		if (request_cpu(rb, n, 0) != 0)
			return fail(RC_CPU, "cpu%d could not be taken offline (%s)", n, strerror(errno));
		rb->offlined[n] = 1;
		say("cpu%d=offline requested via %s", n, rb->cq ? "cpuquiet" : "hotplug");
	}
	for (i = 0; i < OFFLINE_POLLS && !only_cpu0(); i++)
		sys_sleep_ms(POLL_MS);
	if (!only_cpu0())
		return fail(RC_CPU, "CPUs other than CPU0 are still online after %d ms", OFFLINE_POLLS * POLL_MS);
	say("cpu_online=0");
	return check_cluster();
}

static int do_cpu_probe(void)
{
	struct rollback rb;
	int rc;
	memset(&rb, 0, sizeof rb);
	say("%s", MK_VERSION);
	rc = cpus_down(&rb);
	if (roll_back(&rb))
		return RC_ROLLBACK;
	if (rc != RC_OK)
		return rc;
	say("CPU PROBE OK");
	return RC_OK;
}

static int do_go(const char *explicit_path)
{
	struct plan pl;
	struct rollback rb;
	int rc;

	memset(&pl, 0, sizeof pl);
	memset(&rb, 0, sizeof rb);
	if ((rc = run_check(explicit_path, &pl)) != RC_OK)
		return rc;
	if ((rc = do_load(&pl)) != RC_OK)
		return rc;
	rb.loaded = 1;
	sys_sync();
	if ((rc = cpus_down(&rb)) != RC_OK)
		return roll_back(&rb) ? RC_ROLLBACK : rc;
	sys_sync();
	if (!only_cpu0()) {
		fail(RC_CPU, "a CPU came back online before the jump");
		return roll_back(&rb) ? RC_ROLLBACK : RC_CPU;
	}
	if ((rc = check_cluster()) != RC_OK)
		return roll_back(&rb) ? RC_ROLLBACK : rc;
	say("JUMP: Android stops now; the firmware runs from RAM");
	sys_reboot_kexec();
	fail(RC_RETURNED, "kexec reboot returned (%s)", strerror(errno));
	return roll_back(&rb) ? RC_ROLLBACK : RC_RETURNED;
}

/* ------------------------------------------------------------------ */

static void usage(void)
{
	say("%s", MK_VERSION);
	say("usage: mocha-kexec --check|--load|--unload|--go|--cpu-probe|--list [--image PATH]");
	say("  --check   verify image, memory map, CPUs; no side effects");
	say("  --load    --check, then kexec_load only (undo with --unload)");
	say("  --unload  drop a loaded kexec image");
	say("  --go      --check, --load, CPU1-3 offline, then execute (Android stops)");
	say("  --cpu-probe  take CPU1-3 offline and bring them back; no kexec");
	say("  --list    print the allow-list");
}

int main(int argc, char **argv)
{
	const char *mode = NULL, *image = NULL;
	struct plan pl;
	int i, rc;

#ifdef __ANDROID__
	mk_tls_align[0] = 0;
#endif
	setvbuf(stdout, NULL, _IOLBF, 0);
	for (i = 1; i < argc; i++) {
		if (strcmp(argv[i], "--image") == 0 && i + 1 < argc)
			image = argv[++i];
		else if (!mode && argv[i][0] == '-' && argv[i][1] == '-')
			mode = argv[i];
		else {
			usage();
			return RC_USAGE;
		}
	}
	if (!mode) {
		usage();
		return RC_USAGE;
	}
	if (strcmp(mode, "--list") == 0) {
		size_t a;
		say("%s", MK_VERSION);
		say("load_addr=0x%08lx", LOAD_ADDR);
		for (a = 0; a < N_ALLOWED; a++)
			say("allow %s %s %llu 0x%08lx sd=%s", ALLOWED[a].sha256, ALLOWED[a].name, ALLOWED[a].bytes,
			    ALLOWED[a].kernel_bytes, ALLOWED[a].sd == SD_PRESENT ? "present" : "absent");
		return RC_OK;
	}
	if (strcmp(mode, "--check") == 0) {
		memset(&pl, 0, sizeof pl);
		return run_check(image, &pl);
	}
	if (strcmp(mode, "--load") != 0 && strcmp(mode, "--unload") != 0 && strcmp(mode, "--go") != 0 &&
	    strcmp(mode, "--cpu-probe") != 0) {
		usage();
		return RC_USAGE;
	}
	if (!is_root())
		return fail(RC_USAGE, "%s needs root", mode);
	if (strcmp(mode, "--unload") == 0)
		return do_unload();
	if (strcmp(mode, "--cpu-probe") == 0)
		return image ? (usage(), RC_USAGE) : do_cpu_probe();
	if (strcmp(mode, "--load") == 0) {
		memset(&pl, 0, sizeof pl);
		if ((rc = run_check(image, &pl)) != RC_OK)
			return rc;
		return do_load(&pl);
	}
	return do_go(image);
}
