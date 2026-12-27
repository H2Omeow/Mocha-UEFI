// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha: give the installed Windows the on-board WLAN module (SDMMC1) as \_SB.SDC1.
 *
 * Reached through ld --wrap=winprobe_install_acpi, after the real function has
 * started CPU1-3 and published its tables. In this order:
 *
 *  1. The PMIC's two 32 kHz outputs and its GPIO5 pin are set the way the
 *     stock kernel sets them when it starts. Nothing else on this route does.
 *  2. ../../wifi-board/probe.c, unchanged: cold start host and module, read
 *     the SDIO identity, cold start both again for Windows.
 *  3. Only if that last cold start succeeded: one more SSDT. The publisher
 *     zero-fills its page and uses the first 2000 bytes; the SSDT and copies
 *     of RSDT and XSDT with one more entry go to the second half of the same
 *     page. Of what was published only the RSDP changes (two addresses, two
 *     checksums). No memory is allocated.
 *
 * Whatever happens here, Windows is started: every wait is bounded, and a
 * failure only leaves SDC1 out. The result stays on the screen for
 * HOLD_SECONDS, because the logo clears the text right after.
 */
#include <config.h>
#include <dm.h>
#include <efi_loader.h>
#include <stdio.h>
#include <tables_csum.h>
#include <video.h>
#include <acpi/acpi_table.h>
#include <linux/delay.h>
#include <linux/string.h>
#include <power/pmic.h>
#include "mocha_winacpi.h"
#include "mocha_wifi.h"
#include "sdc1.h"		/* sdc1_ssdt[]: ../../wifi-board/SDC1.asl compiled, by build.py */

#define HOLD_SECONDS	5
#define PROBE_BUDGET_US	4000000U
#define TAIL		0x800U	/* first byte of the publisher's page that is ours */
#define UNREAD		0x100	/* printed for a PMIC register that could not be read */

/*
 * TPS65913, I2C address 0x58. Registers and values: palmas.h, clk-palmas.c and
 * pinctrl-palmas.c of the stock kernel. What to set: the stock device tree
 * (clk32k_kg and clk32k_kg_audio "ti,clock-boot-enable"; gpio5 "clk32kgaudio").
 */
static const struct {
	u8 reg, mask, value;
} mw_clk32k[3] = {
	{ 0xfb, 0x06, 0x02 },	/* PRIMARY_SECONDARY_PAD2: pin GPIO5 is CLK32KGAUDIO */
	{ 0xd4, 0x05, 0x01 },	/* CLK32KG_CTRL: active; bit 2 (sleep) clear, as that kernel leaves it */
	{ 0xd5, 0x05, 0x01 },	/* CLK32KGAUDIO_CTRL: the same */
};

u32 mocha_wifi_clk[3][2];	/* each register before and after */
u32 mocha_wifi_clk_bad;		/* bit n: register n not as wanted; 8: no PMIC */
u32 mocha_wifi_waited;		/* microseconds the probe spent waiting */
u32 mocha_wifi_host;		/* last cold start: 0 is good, else enum wifi_status */
u32 mocha_wifi_published;	/* 1 if SDC1 is in the tables */
struct mocha_wifi_probe_result mocha_wifi_card;

efi_status_t __real_winprobe_install_acpi(struct winprobe_acpi *acpi,
					  struct efi_event **timer_event, bool usb_ready);

static u32 mw_clocks(void)
{
	struct udevice *pmic = NULL;
	u32 bad = 0;
	int i, v;

	for (i = 0; i < 3; i++)
		mocha_wifi_clk[i][0] = mocha_wifi_clk[i][1] = UNREAD;
	if (uclass_get_device_by_name(UCLASS_PMIC, "tps65913@58", &pmic))
		return 8;
	for (i = 0; i < 3; i++) {
		v = pmic_reg_read(pmic, mw_clk32k[i].reg);
		if (v < 0) {
			bad |= BIT(i);
			continue;
		}
		mocha_wifi_clk[i][0] = v;
		if ((v & mw_clk32k[i].mask) != mw_clk32k[i].value) {
			pmic_reg_write(pmic, mw_clk32k[i].reg, (v & ~mw_clk32k[i].mask) | mw_clk32k[i].value);
			v = pmic_reg_read(pmic, mw_clk32k[i].reg);
		}
		if (v >= 0)
			mocha_wifi_clk[i][1] = v;
		if (v < 0 || (v & mw_clk32k[i].mask) != mw_clk32k[i].value)
			bad |= BIT(i);
	}
	return bad;
}

/*
 * Every wait of the probe comes through here. Once the budget is spent this
 * returns at once: each poll loop then runs to its own limit within
 * milliseconds, and the probe ends with a time-out instead of holding up
 * Windows.
 */
static void mw_delay(unsigned long us)
{
	if (mocha_wifi_waited >= PROBE_BUDGET_US)
		return;
	mocha_wifi_waited += us;
	udelay(us);
}

/* A table of the publisher: whole, checksum good, below TAIL. Else NULL. */
static struct acpi_table_header *mw_table(ulong page, u64 address, const char *sig)
{
	struct acpi_table_header *t = (void *)(ulong)address;

	if (address < page || address > page + TAIL - sizeof(*t) || address & 3 ||
	    t->length < sizeof(*t) || t->length > page + TAIL - address ||
	    (sig && memcmp(t->signature, sig, 4)) || table_compute_checksum(t, t->length))
		return NULL;
	return t;
}

static void mw_checksum(struct acpi_table_header *t)
{
	t->checksum = 0;
	t->checksum = table_compute_checksum(t, t->length);
}

static bool mw_publish(ulong page)
{
	struct acpi_rsdp *rsdp = (void *)page;
	struct acpi_table_header *rsdt, *xsdt;
	u8 *ssdt = (u8 *)page + TAIL, *r, *x;
	u32 n, i, narrow;
	u64 wide;

	if (memcmp(rsdp->signature, RSDP_SIG, 8) || rsdp->revision != 2 ||
	    rsdp->length != sizeof(*rsdp) || table_compute_checksum(rsdp, 20) ||
	    table_compute_checksum(rsdp, sizeof(*rsdp)))
		return false;
	rsdt = mw_table(page, rsdp->rsdt_address, "RSDT");
	xsdt = mw_table(page, rsdp->xsdt_address, "XSDT");
	if (!rsdt || !xsdt)
		return false;
	n = (rsdt->length - sizeof(*rsdt)) / sizeof(narrow);
	if (!n || rsdt->length != sizeof(*rsdt) + n * sizeof(narrow) ||
	    xsdt->length != sizeof(*xsdt) + n * sizeof(wide))
		return false;
	for (i = 0; i < n; i++) {
		memcpy(&narrow, (u8 *)(rsdt + 1) + i * sizeof(narrow), sizeof(narrow));
		memcpy(&wide, (u8 *)(xsdt + 1) + i * sizeof(wide), sizeof(wide));
		if (wide != narrow || !mw_table(page, wide, NULL))
			return false;
	}
	r = ssdt + ALIGN(sizeof(sdc1_ssdt), 16);
	x = r + ALIGN(rsdt->length + sizeof(narrow), 16);
	if (x + xsdt->length + sizeof(wide) > (u8 *)page + EFI_PAGE_SIZE)
		return false;
	for (i = TAIL; i < EFI_PAGE_SIZE; i++)
		if (((u8 *)page)[i])
			return false;

	memcpy(ssdt, sdc1_ssdt, sizeof(sdc1_ssdt));
	wide = narrow = (ulong)ssdt;
	memcpy(r, rsdt, rsdt->length);
	memcpy(r + rsdt->length, &narrow, sizeof(narrow));
	((struct acpi_table_header *)r)->length += sizeof(narrow);
	mw_checksum((struct acpi_table_header *)r);
	memcpy(x, xsdt, xsdt->length);
	memcpy(x + xsdt->length, &wide, sizeof(wide));
	((struct acpi_table_header *)x)->length += sizeof(wide);
	mw_checksum((struct acpi_table_header *)x);

	rsdp->rsdt_address = (ulong)r;
	rsdp->xsdt_address = (ulong)x;
	rsdp->checksum = 0;
	rsdp->checksum = table_compute_checksum(rsdp, 20);
	rsdp->ext_checksum = 0;
	rsdp->ext_checksum = table_compute_checksum(rsdp, sizeof(*rsdp));
	return true;
}

static void mw_report(void)
{
	const struct mocha_wifi_probe_result *c = &mocha_wifi_card;
	const u32 v[] = {
		mocha_wifi_clk_bad, mocha_wifi_clk[0][0], mocha_wifi_clk[0][1], mocha_wifi_clk[1][0],
		mocha_wifi_clk[1][1], mocha_wifi_clk[2][0], mocha_wifi_clk[2][1], mocha_wifi_host,
		c->probe_status, c->step, c->last_command, c->interrupt_status, c->response, c->ocr,
		c->functions, c->cccr, c->manufacturer, c->product, c->fn1_manufacturer, c->fn1_product,
		c->fn2_manufacturer, c->fn2_product, mocha_wifi_waited / 1000, mocha_wifi_published,
	};
	u32 sum = 0, i;

	for (i = 0; i < ARRAY_SIZE(v); i++)
		sum = (sum << 1 | sum >> 31) ^ v[i];
	printf("MWF clk=%x pad=%02x>%02x kg=%02x>%02x kga=%02x>%02x host=%u card=%u step=%u cmd=%u\n",
	       v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7], v[8], v[9], v[10]);
	printf("MWF int=%08x resp=%08x ocr=%08x fn=%u cccr=%02x\n", v[11], v[12], v[13], v[14], v[15]);
	printf("MWF id0=%04x:%04x id1=%04x:%04x id2=%04x:%04x ms=%u sdc1=%u sum=%08x\n", v[16], v[17],
	       v[18], v[19], v[20], v[21], v[22], v[23], sum);
	if (c->manufacturer)
		printf("WLAN: chip %04x:%04x answered", c->manufacturer, c->product);
	else
		printf("WLAN: no chip identity (code %u, step %u)", v[8], v[9]);
	printf(mocha_wifi_published ? ", handed to Windows\n" : ", NOT handed to Windows (host %u)\n", v[7]);
}

static noinline void mw_run(ulong page)
{
	int i;

	puts("MWF 32 kHz clocks, WLAN power, card identity ...\n");
	video_sync_all();
	mocha_wifi_waited = 0;
	mocha_wifi_published = 0;
	mocha_wifi_clk_bad = mw_clocks();
	mocha_wifi_probe(mw_delay, &mocha_wifi_card);
	mocha_wifi_host = mocha_wifi_card.restore_status;
	if (mocha_wifi_waited >= PROBE_BUDGET_US)	/* no waiting was left for its own cold start */
		mocha_wifi_host = mocha_wifi_prepare(udelay);
	if (mocha_wifi_host == WIFI_OK)
		mocha_wifi_published = mw_publish(page);
	mw_report();
	video_sync_all();
	for (i = 0; i < HOLD_SECONDS; i++)
		udelay(1000000);
}

efi_status_t __wrap_winprobe_install_acpi(struct winprobe_acpi *acpi, struct efi_event **timer_event,
					  bool usb_ready)
{
	efi_status_t status = __real_winprobe_install_acpi(acpi, timer_event, usb_ready);

	if (status == EFI_SUCCESS)
		mw_run((ulong)acpi->tables);
	return status;
}
