// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha R7: boot-CPU side of CPU1-3 start through standard PSCI CPU_ON.
 * NOT linked into any board build.
 *
 * Source fragment: include after ../cpu-witness-gate/witness-gate.c; the
 * includer also provides memcpy() and memset(). All hardware access goes
 * through struct mpl_platform; this file holds the two PSCI function IDs and
 * no register address.
 *
 * Sequence (PLAN.md section 2; ARM DEN 0022C 5.1.1, 5.1.4, 6.4):
 *  1. write each usable AP page and ap-entry.S with its page table at CPU0's
 *     page +0x800, exactly as mal_launch() does; clean it all; DSB;
 *  2. only in non-secure state: PSCI_VERSION; continue only for >= 0.2;
 *  3. per AP n: DSB, then CPU_ON(target = n, entry = CPU0 page + 0x800,
 *     context_id = that AP's page PA). Raw return values are recorded and
 *     not interpreted: 0 is STARTED, anything else ON_REFUSED.
 * It never touches PMC, flow controller, EVP, CAR or IRAM, and issues no
 * other firmware call. Whether an AP is published is decided only by
 * mwg_qualify().
 */

#define MPL_PSCI_VERSION		0x84000000u
#define MPL_PSCI_CPU_ON			0x84000003u
#define MPL_PSCI_MIN_VERSION		0x00000002u	/* 0.2 */
#define MPL_ENTRY_OFFSET		0x800
#define MPL_PAGE_LOW			0x80000000u
#define MPL_PAGE_HIGH			0xf1f00000u	/* resident late-check window */

enum mpl_result {
	MPL_BOOT_CPU,
	MPL_STARTED,		/* CPU_ON returned 0; not proof the core runs */
	MPL_BAD_CONFIG,		/* not prepared, no call issued */
	MPL_SECURE_STATE,	/* not non-secure: nothing issued */
	MPL_NO_PSCI_0_2,	/* PSCI_VERSION below 0.2 or an error: no CPU_ON */
	MPL_ON_REFUSED,		/* CPU_ON returned nonzero (raw value kept) */
};

struct mpl_entry {
	const u8 *code;		/* linked ap-entry.S image */
	u32 code_len;
	u32 pages_offset;	/* mocha_ap_pages: CPU1..3 page PAs */
};

struct mpl_platform {
	void (*clean)(void *ctx, const void *start, u32 len);
	void (*barrier)(void *ctx);				/* DSB SY */
	bool (*non_secure)(void *ctx);
	u32 (*psci)(void *ctx, u32 fn, u32 arg1, u32 arg2, u32 arg3);
	void *ctx;
};

static void mpl_put(u8 *base, u32 offset, u32 value)
{
	*(volatile u32 *)(base + offset) = value;
}

static bool mpl_resident_ok(const struct mwg_resident *r)
{
	return r->code && r->code_len &&
	       r->code_len <= MWG_DESC_OFFSET - MWG_CODE_OFFSET &&
	       !(r->wait_offset & 3) && r->wait_offset >= MWG_CODE_OFFSET &&
	       r->wait_offset < MWG_CODE_OFFSET + r->code_len;
}

static bool mpl_entry_ok(const struct mpl_entry *e)
{
	return e->code && e->code_len &&
	       e->code_len <= EFI_PAGE_SIZE - MPL_ENTRY_OFFSET &&
	       !(e->pages_offset & 3) && e->pages_offset + 12 <= e->code_len;
}

/* Same bytes as mal_prepare(); the OS half beyond +16 is not touched. */
static void mpl_prepare(const struct mwg_core *c, u32 n,
			const struct mwg_resident *r,
			const struct mpl_platform *p)
{
	const u32 desc[8] = { MWG_MPA1, n, c->iface, 0, c->sctlr_z,
			      c->generation, MWG_OWN1, c->wake };
	u32 i;

	mpl_put(c->page, 0, MWG_CPU_ID_INVALID);
	mpl_put(c->page, 4, 0);
	mpl_put(c->page, 8, 0);
	mpl_put(c->page, 12, 0);
	memcpy(c->page + MWG_CODE_OFFSET, r->code, r->code_len);
	memset(c->page + MWG_CODE_OFFSET + r->code_len, 0,
	       MWG_DESC_OFFSET - MWG_CODE_OFFSET - r->code_len);
	for (i = 0; i < 8; ++i)
		mpl_put(c->page, MWG_DESC_OFFSET + 4 * i, desc[i]);
	memset(c->page + MWG_RECEIPT_OFFSET, 0, EFI_PAGE_SIZE - MWG_RECEIPT_OFFSET);
	p->clean(p->ctx, c->page, 16);
	p->clean(p->ctx, c->page + MWG_CODE_OFFSET, EFI_PAGE_SIZE - MWG_CODE_OFFSET);
}

/*
 * Returns the CPUs whose CPU_ON returned 0 (bits 1..3). raw[0] is the
 * PSCI_VERSION value (0 if not issued), raw[1..3] the CPU_ON values.
 */
static u32 mpl_launch(const struct mwg_core cores[MWG_CORES],
		      const struct mwg_resident *r, const struct mpl_entry *e,
		      const struct mpl_platform *p, u8 result[MWG_CORES],
		      u32 raw[MWG_CORES])
{
	u8 *entry = cores[0].page + MPL_ENTRY_OFFSET;
	u32 usable = 0, mask = 0, n, version, ret;

	result[0] = MPL_BOOT_CPU;
	for (n = 0; n < MWG_CORES; ++n)
		raw[n] = 0;
	for (n = 1; n < MWG_CORES; ++n)
		result[n] = MPL_BAD_CONFIG;
	if (!cores[0].page || !cores[0].page_pa ||
	    (cores[0].page_pa & (EFI_PAGE_SIZE - 1)) || cores[0].iface > 7 ||
	    !mpl_entry_ok(e) || !mpl_resident_ok(r))
		return 0;
	for (n = 1; n < MWG_CORES; ++n)
		if (mwg_core_ok(cores, n) && cores[n].page_pa >= MPL_PAGE_LOW &&
		    cores[n].page_pa < MPL_PAGE_HIGH)
			usable |= BIT(n);
	if (!usable)
		return 0;

	for (n = 1; n < MWG_CORES; ++n)
		if (usable & BIT(n))
			mpl_prepare(&cores[n], n, r, p);
	memcpy(entry, e->code, e->code_len);
	memset(entry + e->code_len, 0, EFI_PAGE_SIZE - MPL_ENTRY_OFFSET - e->code_len);
	for (n = 1; n < MWG_CORES; ++n)	/* 0 makes ap-entry hold that CPU */
		mpl_put(entry, e->pages_offset + 4 * (n - 1),
			usable & BIT(n) ? cores[n].page_pa : 0);
	p->clean(p->ctx, entry, EFI_PAGE_SIZE - MPL_ENTRY_OFFSET);
	p->barrier(p->ctx);

	if (!p->non_secure(p->ctx)) {
		for (n = 1; n < MWG_CORES; ++n)
			if (usable & BIT(n))
				result[n] = MPL_SECURE_STATE;
		return 0;
	}
	version = p->psci(p->ctx, MPL_PSCI_VERSION, 0, 0, 0);
	raw[0] = version;
	if ((version & BIT(31)) || version < MPL_PSCI_MIN_VERSION) {
		for (n = 1; n < MWG_CORES; ++n)
			if (usable & BIT(n))
				result[n] = MPL_NO_PSCI_0_2;
		return 0;
	}

	for (n = 1; n < MWG_CORES; ++n) {
		if (!(usable & BIT(n)))
			continue;
		p->barrier(p->ctx);
		ret = p->psci(p->ctx, MPL_PSCI_CPU_ON, n,
			      cores[0].page_pa + MPL_ENTRY_OFFSET, cores[n].page_pa);
		raw[n] = ret;
		if (ret) {
			result[n] = MPL_ON_REFUSED;
			continue;
		}
		result[n] = MPL_STARTED;
		mask |= BIT(n);
	}
	return mask;
}
