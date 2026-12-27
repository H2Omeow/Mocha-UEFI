// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha: the ResetSystem run-time service of the firmware that shares the boot partition with Android: a shutdown of
 * Windows switches the tablet off.
 *
 * In ../boot-merge-2/reset.c a shutdown was a reset with a note, and the next start switched the tablet off. On
 * 2026-12-24 the tablet stayed dark after such a shutdown and had to be forced off with the power key before it could
 * be switched on again (../2026-12-24-ap-desk4-merge-2-shutdown-field-2.json). Without the reset there is no start that
 * can get stuck, and a tablet that is off answers the power key as usual. A restart does what it did there: the note
 * for Windows (merge.h), the count of quick restarts, the reset.
 *
 * Switching off is two registers of the power chip: the charger is masked as a reason to switch on, then DEV_ON is
 * cleared. These are the packets that U-Boot's sysreset_palmas.c and tegra_i2c.c send for "power off" in the menu,
 * which has switched this tablet off; build.py runs both on one model and compares them. U-Boot has set the
 * controller up, nothing in Windows uses it, and Windows calls this with interrupts off and the other CPUs stopped.
 *
 * If the controller is not as U-Boot left it, the chip does not answer, or the power stays on, the old way is taken:
 * the note and the reset. Every wait has an end. Why it came to that is left in SCRATCH115, for a person with
 * ../boot-merge/read_android.py --words; no firmware reads it.
 *
 * The registers are pages in the touch code's scoped run-time MMIO list (mocha_touch_map.c, to which build.py gives
 * one more place), because the board's SetVirtualAddressMap refuses U-Boot's own efi_add_runtime_mmio() list. If that
 * list is not rebased, the slots are NULL and this function returns, as the placeholder did.
 */
#include <efi_loader.h>
#include <asm/io.h>
#include <asm/arch/clock.h>
#include <asm/arch-tegra/clk_rst.h>
#include <asm/arch-tegra/tegra_i2c.h>
#include <power/palmas.h>
#include "../../touch-efi/overlay/mocha_touch.h"
#include "../../touch-platform/mocha_touch_hw.h"
#include "../boot-merge-2/merge.h"

#define AT(page, reg)	((page) + ((reg) - MOCHA_RTC_PMC))
#define CLOCKS_L	0x60006010UL	/* CLK_OUT_ENB_L */
#define RTC_CLOCK	0x10U	/* "rtc-tegra" in Android's kernel; U-Boot's table does not name it */
#define CAR_MAPPED	1U	/* window_bit(MT_CAR_PHYS) in mocha_touch_map.c */

#define POWER_BUS	0x7000d000UL	/* I2C5, /i2c@7000d000 */
#define POWER_BUS_USED	0x70
#define FIRST_PAGE	(0x58U << 1)	/* the TPS65913 answers at two addresses, one for each page of registers */
#define SECOND_PAGE	(0x59U << 1)
#define PACKET_MODE	(I2C_CNFG_NEW_MASTER_FSM_MASK | I2C_CNFG_PACKET_MODE_MASK)
#define OLD_TRANSFER	0x200U		/* I2C_CNFG.SEND: a transfer without packets is under way */
#define FIFOS_EMPTY	((u32)I2C_FIFO_DEPTH << TX_FIFO_EMPTY_CNT_SHIFT)
#define I2C_REFUSED	(I2C_INT_NO_ACK_MASK | I2C_INT_ARBITRATION_LOST_MASK)

/* A wait counts register reads, each of which takes some tenths of a microsecond: here some tens of milliseconds, where
 * a packet needs a tenth of one and U-Boot waits 10. For the power to go it is two ticks of the RTC, 1 to 2 s; the
 * number is only there in case the RTC stands still. */
#define POLLS		200000U
#define OFF_SECONDS	2U
#define OFF_POLLS	20000000U

/* SCRATCH115, one of the 14 words that keep what they hold over this reset and that neither the boot loader nor Android
 * writes (../boot-merge/README.md): 'O', 'F', the packet it came to (0: none went out), reason, low byte of the last status word */
#define PMC_STILL_ON	(MOCHA_RTC_PMC + 0xaec)
#define WHY(packet, reason, status)	(0x4f460000U | (packet) << 12 | (reason) << 8 | ((status) & 0xffU))
enum { NOT_MAPPED = 1, CLOCK_OFF, BUS_IN_USE, NOT_SENT, NOTHING_CAME, NOT_FINISHED, STILL_ON };

/* The page comes first: the checks of ../mem-top-2 look for the registered slot under this name. */
static struct {
	void *page;	/* RTC and PMC */
	u32 started;	/* RTC seconds shortly before the Boot Manager was started */
	u32 quick;	/* as mocha_menu_quick */
	void *bus;	/* the power chip's I2C controller */
	u32 clocks;	/* from this structure to the touch code's slot for the clock registers, which may be registered only
			 * once. A distance, because both are in the run-time image, which is moved as a whole. */
} mocha_reset_pmc __efi_runtime_data = { (void *)MOCHA_RTC_PMC, 0, 0, NULL, 0 };

efi_status_t efi_reset_system_init(void)
{
	int i;

	/* Reading a block whose clock is off hangs the chip. The boot loader leaves this one on (../boot-merge-2/README.md).
	 * Should it ever be off, switch it on, for this read and for the ones in the running system. */
	if (!(readl((void *)CLOCKS_L) & RTC_CLOCK)) {
		writel(readl((void *)CLOCKS_L) | RTC_CLOCK, (void *)CLOCKS_L);
		for (i = 0; i < 64; i++)	/* some microseconds */
			readl((void *)CLOCKS_L);
	}
	mocha_reset_pmc.started = readl((void *)RTC_SECONDS);
	mocha_reset_pmc.quick = mocha_menu_quick;
	/* A refusal leaves the firmware as it was: the slot stays physical until the map is committed,
	 * and a slot that is not in the list is never rebased, so drop it. */
	if (mocha_touch_add_mmio(&mocha_reset_pmc.page, MOCHA_RTC_PMC_USED) != EFI_SUCCESS)
		mocha_reset_pmc.page = NULL;
	/* Without the clock registers it cannot be seen whether the controller may be touched. */
	mocha_reset_pmc.clocks = (uintptr_t)&mocha_touch_hw.car - (uintptr_t)&mocha_reset_pmc;
	mocha_reset_pmc.bus = (void *)POWER_BUS;
	if (!(mocha_touch_mapping.registered & CAR_MAPPED) ||
	    mocha_touch_add_mmio(&mocha_reset_pmc.bus, POWER_BUS_USED) != EFI_SUCCESS)
		mocha_reset_pmc.bus = NULL;
	return EFI_SUCCESS;
}

/* The next three are send_packet_headers() and send_recv_packets() of tegra_i2c.c for up to 4 bytes. */
static __always_inline void headers(struct i2c_control *io, u32 address, u32 bytes)
{
	writel(readl(&io->int_status), &io->int_status);
	writel(PROTOCOL_TYPE_I2C << PKT_HDR1_PROTOCOL_SHIFT | 1 << PKT_HDR1_PKT_ID_SHIFT, &io->tx_fifo);
	writel(bytes - 1, &io->tx_fifo);
	writel(address, &io->tx_fifo);
}

/* 0 or WHY() */
static __always_inline u32 finished(struct i2c_control *io, u32 packet)
{
	u32 n, status;

	for (n = 0; n < POLLS; n++) {
		status = readl(&io->int_status);
		if (status & I2C_REFUSED)
			break;
		if (status & I2C_INT_XFER_COMPLETE_MASK)
			return 0;
	}
	return WHY(packet, NOT_FINISHED, status);
}

static __always_inline u32 send(struct i2c_control *io, u32 packet, u32 address, u32 bytes, u32 data)
{
	u32 n;

	headers(io, address, bytes);
	writel(data, &io->tx_fifo);
	for (n = 0; (readl(&io->fifo_status) & TX_FIFO_EMPTY_CNT_MASK) != FIFOS_EMPTY; n++)
		if (n == POLLS)
			return WHY(packet, NOT_SENT, readl(&io->int_status));
	return finished(io, packet);
}

static __always_inline u32 receive(struct i2c_control *io, u32 packet, u32 address, u32 *data)
{
	u32 n;

	headers(io, address | 1 | PKT_HDR3_READ_MODE_MASK, 1);
	for (n = 0; !(readl(&io->fifo_status) & TX_FIFO_FULL_CNT_MASK); n++)	/* the name is wrong: words received */
		if (n == POLLS)
			return WHY(packet, NOTHING_CAME, readl(&io->int_status));
	*data = readl(&io->rx_fifo) & 0xffU;
	return finished(io, packet);
}

/* Returns only if the tablet is still on: WHY(). */
static __always_inline u32 power_off(u8 *page)
{
	struct i2c_ctlr *bus = mocha_reset_pmc.bus;
	struct clk_rst_ctlr *clocks;
	u32 mask, why, state, from, n;

	if (!bus)
		return WHY(0, NOT_MAPPED, 0);
	clocks = *(void **)((uintptr_t)&mocha_reset_pmc + mocha_reset_pmc.clocks) - (MT_CAR_PHYS - NV_PA_CLK_RST_BASE);
	if (!(readl(&clocks->crc_clk_out_enb[PERIPH_REG(PERIPH_ID_I2C5)]) & PERIPH_MASK(PERIPH_ID_I2C5)) ||
	    (readl(&clocks->crc_rst_dev[PERIPH_REG(PERIPH_ID_I2C5)]) & PERIPH_MASK(PERIPH_ID_I2C5)))
		return WHY(0, CLOCK_OFF, 0);
	state = readl(&bus->control.fifo_status);
	if ((readl(&bus->cnfg) & (PACKET_MODE | OLD_TRANSFER)) != PACKET_MODE || (state & 0xffU) != FIFOS_EMPTY)
		return WHY(0, BUS_IN_USE, state);

	why = send(&bus->control, 1, SECOND_PAGE | PKT_HDR3_REPEAT_START_MASK, 1, PALMAS_INT3_MASK);
	if (!why)
		why = receive(&bus->control, 2, SECOND_PAGE, &mask);
	if (!why)
		why = send(&bus->control, 3, SECOND_PAGE, 2, PALMAS_INT3_MASK | (mask | MASK_VBUS) << 8);
	if (why)
		return why;
	/* Once this is out the power goes at any moment, so all that is left to wait for is that. */
	headers(&bus->control, FIRST_PAGE, 2);
	writel(PALMAS_DEV_CTRL | DEV_OFF << 8, &bus->control.tx_fifo);
	from = readl(AT(page, RTC_SECONDS));
	for (n = 0; n < OFF_POLLS && readl(AT(page, RTC_SECONDS)) - from < OFF_SECONDS; n++)
		;
	return WHY(4, STILL_ON, readl(&bus->control.int_status));
}

void __efi_runtime EFIAPI efi_reset_system(enum efi_reset_type reset_type, efi_status_t reset_status,
					   unsigned long data_size, void *reset_data)
{
	u8 *page = mocha_reset_pmc.page;
	u32 note = NOTE_OFF;

	if (!page)
		return;
	if (reset_type == EFI_RESET_SHUTDOWN) {
		writel(power_off(page), AT(page, PMC_STILL_ON));	/* now the next start has to do it */
	} else {
		note = NOTE_WINDOWS;
		if (readl(AT(page, RTC_SECONDS)) - mocha_reset_pmc.started < QUICK_SECONDS)
			note |= (mocha_reset_pmc.quick + 1) & NOTE_NUMBER;
	}
	writel(note, AT(page, PMC_NOTE));
	writel(~note, AT(page, PMC_NOTE_NOT));
	writel(readl(AT(page, PMC_SCRATCH0)) & ~BOOT_MODES, AT(page, PMC_SCRATCH0));
	writel(readl(AT(page, PMC_CNTRL)) | MAIN_RST, AT(page, PMC_CNTRL));
	for (;;)
		;
}
