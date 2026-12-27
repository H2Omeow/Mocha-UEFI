// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha R7: winprobe_install_acpi()/winprobe_remove_acpi() for the four-CPU
 * publisher with CPU1-3 started through standard PSCI CPU_ON
 * (../cpu-psci-launch/ap-psci.c). NOT linked into any board build.
 *
 * Derived from ../cpu-ap-retain/ap-retain.c (the registration-call version);
 * README.md lists every difference. Fragment: included after
 * ../cpu-witness-gate/witness-gate.c, ../cpu-witness-gate/witness-fill.c and
 * ../cpu-psci-launch/ap-psci.c; the includer defines mar_board().
 *
 * Lifetime rule. Once mpl_launch() has issued a CPU_ON, the core it names may
 * run from CPU0's parking page +0x800 and then stay in its own page until
 * reset. Return values are recorded, not interpreted, so a nonzero CPU_ON
 * return is treated like a zero one here: once any CPU_ON was issued, none of
 * the four pages is returned to the allocator, not on a later install error,
 * not in winprobe_remove_acpi(). mocha_ap_kept remembers them across remove,
 * and a later install in the same U-Boot session publishes CPU0 only, with no
 * PSCI or GIC access. If no CPU_ON was issued (bad configuration, secure
 * state, PSCI below 0.2) nothing can run from the pages and they are freed
 * exactly as before.
 *
 * Boot CPU coherency: unchanged from ../cpu-ap-retain/ap-retain.c. CPU0's
 * ACTLR.SMP must read back set before any PSCI call; otherwise no AP is
 * started.
 */

#define MAR_WAKE_SGI		6u		/* sent from GIC interface 0 */
#define MAR_GENERATION		0x52370000u	/* | CPU number; pages are fresh */
#define MAR_BOOT_TARGETS	0x01010101u	/* CPU0 is GIC CPU interface 0 */

struct mar_board {
	const struct mpl_platform *launch;
	const struct mwg_platform *gate;
	struct mwg_resident resident;
	struct mpl_entry entry;
	bool (*boot_smp)(void);		/* true if CPU0's ACTLR.SMP reads back set */
};

static const struct mar_board *mar_board(void);	/* provided by the includer */

/* Parking block that stays reserved until reset; 0 while no CPU_ON was issued. */
static u64 mocha_ap_kept;

/* mpl_launch() issued CPU_ON for exactly the CPUs with these two results. */
static bool mar_cpu_on_issued(const u8 result[MWG_CORES])
{
	for (u32 n = 1; n < MWG_CORES; ++n)
		if (result[n] == MPL_STARTED || result[n] == MPL_ON_REFUSED)
			return true;
	return false;
}

/*
 * CPU n: parking page n, GIC CPU interface n (Tegra124 cluster 0), so the
 * interface the resident compares with the OS mailbox ID is also the MADT
 * processor UID. The resident and the gate check every interface again.
 */
static void mar_cores(struct mwg_core cores[MWG_CORES], u8 *parking, u32 parking_pa)
{
	for (u32 n = 0; n < MWG_CORES; ++n) {
		cores[n].page = parking + n * EFI_PAGE_SIZE;
		cores[n].page_pa = parking_pa + n * EFI_PAGE_SIZE;
		cores[n].iface = n;
		cores[n].generation = n ? MAR_GENERATION | n : 0;
		cores[n].wake = n ? MAR_WAKE_SGI : 0;
		cores[n].sctlr_z = 0;
	}
}

/* Returns the witnessed CPUs (bits 1..3) to publish. */
static u32 mar_start(struct mwg_core cores[MWG_CORES], u64 parking_address,
		     const struct winacpi_resources *res)
{
	const struct mar_board *b = mar_board();
	u8 launch[MWG_CORES], gate[MWG_CORES] = { 0xff, 0xff, 0xff, 0xff };
	u32 raw[MWG_CORES], launched, mask = 0;

	if (mocha_ap_kept) {
		printf("WINPROBE CPU1-3 were started from %llx, CPU0 only until reset\n",
		       (unsigned long long)nomap_to_sysmem((void *)(uintptr_t)mocha_ap_kept));
		return 0;
	}
	if (res->cpu_count != WINACPI_CPU_COUNT)
		return 0;
	if (b->gate->read_itargetsr0(b->gate->ctx) != MAR_BOOT_TARGETS) {
		puts("WINPROBE boot CPU is not GIC interface 0, CPU0 only\n");
		return 0;
	}
	if (!b->boot_smp()) {
		puts("WINPROBE boot CPU ACTLR.SMP is clear, CPU0 only\n");
		return 0;
	}
	launched = mpl_launch(cores, &b->resident, &b->entry, b->launch, launch, raw);
	if (mar_cpu_on_issued(launch))
		mocha_ap_kept = parking_address;
	/* Generation 0 makes the gate skip a CPU whose CPU_ON did not return 0. */
	for (u32 n = 1; n < MWG_CORES; ++n)
		if (!(launched & BIT(n)))
			cores[n].generation = 0;
	if (launched)
		mask = mwg_qualify(cores, &b->resident, b->gate, gate);
	printf("WINPROBE PSCI version=%08x cpu_on=%08x/%08x/%08x\n",
	       raw[0], raw[1], raw[2], raw[3]);
	for (u32 n = 1; n < MWG_CORES; ++n)
		printf("WINPROBE CPU%u launch=%u gate=%u\n", n, launch[n], gate[n]);
	return mask;
}

static efi_status_t mar_free_parking(u64 parking)
{
	if (mocha_ap_kept && parking == mocha_ap_kept) {
		printf("WINPROBE keeping parking pages at %llx reserved until reset\n",
		       (unsigned long long)nomap_to_sysmem((void *)(uintptr_t)parking));
		return EFI_SUCCESS;
	}
	return efi_free_pages(parking, WINACPI_CPU_COUNT);
}

efi_status_t winprobe_install_acpi(struct winprobe_acpi *acpi,
				   struct efi_event **timer_event, bool usb_ready)
{
	struct winacpi_tables *tables;
	struct acpi_pp_page *parking;
	struct winacpi_resources resources = { .usb_ready = usb_ready };
	struct mwg_core cores[MWG_CORES];
	efi_status_t status;
	u64 address = 0, parking_address = 0;
	u32 mask;

	_Static_assert(sizeof(*parking) == EFI_PAGE_SIZE, "one parking page per GICC");
	_Static_assert(sizeof(*tables) <= EFI_PAGE_SIZE, "ACPI tables must fit in one page");
	_Static_assert(MWG_CORES == WINACPI_CPU_COUNT, "one witnessed core per GICC");

	if (efi_get_configuration_table(&acpi_guid))
		return EFI_ALREADY_STARTED;
	if (!winacpi_read_resources(&resources)) {
		puts("WINPROBE unsupported GICv2 or architected timers in FDT\n");
		return EFI_UNSUPPORTED;
	}
	status = efi_allocate_pages(EFI_ALLOCATE_ANY_PAGES, EFI_ACPI_RECLAIM_MEMORY,
				    1, &address);
	if (status != EFI_SUCCESS)
		return status;

	/* Allocate WINACPI_CPU_COUNT contiguous parking pages (one mailbox per core). */
	status = efi_allocate_pages(EFI_ALLOCATE_ANY_PAGES, EFI_RESERVED_MEMORY_TYPE,
				    WINACPI_CPU_COUNT, &parking_address);
	if (status != EFI_SUCCESS)
		goto free_tables;

	parking = (void *)(uintptr_t)parking_address;
	memset(parking, 0, WINACPI_CPU_COUNT * EFI_PAGE_SIZE);
	/* CPU0 starts ownerless; APs keep the invalid marker until the owner writes theirs. */
	for (int i = 0; i < WINACPI_CPU_COUNT; ++i) {
		parking[i].cpu_id = ACPI_PP_CPU_ID_INVALID;
	}
	flush_dcache_range((ulong)parking,
			   (ulong)(parking + WINACPI_CPU_COUNT));

	tables = (void *)(uintptr_t)address;
	memset(tables, 0, EFI_PAGE_SIZE);
	if (timer_event) {
		timer_probe_resources = resources;
		status = efi_create_event(EVT_NOTIFY_SIGNAL, TPL_CALLBACK,
					  winprobe_timer_before_ebs,
					  &timer_probe_resources, &before_ebs_guid,
					  timer_event);
		if (status != EFI_SUCCESS)
			goto free_parking;
	}
	mar_cores(cores, (u8 *)parking, nomap_to_sysmem(parking));
	mask = mar_start(cores, parking_address, &resources);
	winacpi_fill_witnessed(tables, &resources, cores, mask);
	status = efi_install_configuration_table(&acpi_guid, &tables->rsdp);
	if (status != EFI_SUCCESS) {
		if (timer_event) {
			EFI_CALL(efi_close_event(*timer_event));
			*timer_event = NULL;
		}
		goto free_parking;
	}

	acpi->tables  = address;
	acpi->parking = parking_address;
	printf("WINPROBE GICC performance GSIV=%u\n", resources.pmu_gsiv);
	for (int i = 0; i < WINACPI_CPU_COUNT; ++i)
		if (!i || (mask & BIT(i)))
			printf("WINPROBE GICC%d parking v%u mailbox=%llx mpidr=%u\n", i,
			       ACPI_PP_VERSION, (unsigned long long)cores[i].page_pa, i);
	printf("WINPROBE ACPI RSDP=%llx GICD=%llx GICC=%llx timer=%u/%u/%u/%u\n",
	       (unsigned long long)nomap_to_sysmem(&tables->rsdp),
	       (unsigned long long)resources.gicd,
	       (unsigned long long)resources.gicc,
	       resources.timer_gsiv[0], resources.timer_gsiv[1],
	       resources.timer_gsiv[2], resources.timer_gsiv[3]);
	return EFI_SUCCESS;

free_parking:
	mar_free_parking(parking_address);
free_tables:
	efi_free_pages(address, 1);
	return status;
}

efi_status_t winprobe_remove_acpi(const struct winprobe_acpi *acpi)
{
	efi_status_t status, parking_status;

	status = efi_install_configuration_table(&acpi_guid, NULL);
	if (status != EFI_SUCCESS)
		return status;
	parking_status = mar_free_parking(acpi->parking);
	status = efi_free_pages(acpi->tables, 1);
	return parking_status != EFI_SUCCESS ? parking_status : status;
}
