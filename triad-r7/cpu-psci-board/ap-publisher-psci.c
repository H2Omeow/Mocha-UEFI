// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha R7: four-CPU ACPI publisher that starts CPU1-3 through standard PSCI
 * CPU_ON and publishes only the witnessed ones. A separate board entry,
 * selected by CONFIG_MOCHA_AP_OWNER=1 together with CONFIG_MOCHA_AP_PSCI=1;
 * ../cpu-handoff/board-publisher.c stays the CPU0-only entry and still refuses
 * the owner option. Derived from ../cpu-ap-board/ap-publisher.c.
 *
 * build.py stages every file below from its pinned source:
 *   acpi-4cpu-defs.inc  ../cpu-mp-madt/passive-acpi-4cpu.c up to (not
 *                       including) winacpi_fill(): headers, FDT resource
 *                       reader, before-ExitBootServices timer, table headers
 *   witness-gate.c      ../cpu-witness-gate  per-AP ARM1/SGI/RDY1 gate
 *   witness-fill.c      ../cpu-witness-gate  tables with witnessed APs only
 *   ap-psci.c           ../cpu-psci-launch   PSCI_VERSION, CPU_ON
 *   ap-retain-psci.c    ../cpu-psci-retain   install/remove, page lifetime
 *   ap-images.inc       generated: linked resident.bin and ap-entry image
 *   ap-board-psci.c     this directory       mar_board(): register access
 *
 * The same build links ../cpu-ap-board/ap-early.c (unchanged) as a second
 * object: mach_cpu_init() sets CPU0's ACTLR.SMP in board_init_f(), before the
 * MMU is on.
 */
#if !defined(CONFIG_MOCHA_R7) || CONFIG_MOCHA_R7 != 1
#error "This entry is for the R7 build."
#endif
#if !defined(CONFIG_MOCHA_AP_OWNER) || CONFIG_MOCHA_AP_OWNER != 1
#error "The CPU1-3 publisher needs -DCONFIG_MOCHA_AP_OWNER=1; the CPU0-only entry is ../cpu-handoff/board-publisher.c."
#endif
#if !defined(CONFIG_MOCHA_AP_PSCI) || CONFIG_MOCHA_AP_PSCI != 1
#error "The PSCI CPU1-3 publisher needs -DCONFIG_MOCHA_AP_PSCI=1."
#endif
#ifndef CONFIG_TARGET_MOCHA
#error "The CPU1-3 publisher is for the Mocha board only."
#endif

#include "acpi-4cpu-defs.inc"

#include <time.h>
#include <asm/arch/tegra.h>

/*
 * U-Boot's linux/compiler-gcc.h defines barrier() as a function-like macro;
 * the gate and launch platforms have a member of that name.
 */
#pragma push_macro("barrier")
#undef barrier
#include "witness-gate.c"
#include "witness-fill.c"
#include "ap-psci.c"
#include "ap-retain-psci.c"
#pragma pop_macro("barrier")
#include "ap-images.inc"
#include "ap-board-psci.c"
