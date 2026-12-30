// SPDX-License-Identifier: GPL-2.0+
/*
 * The Windows logo, for Windows only. Before the program on the card starts, its version resource is read. Microsoft's
 * boot manager gets the logo on the screen and, in a BGRT, the same image in memory. Every other program gets neither.
 */
#include <asm/acpi_table.h>
#include <bmp_layout.h>
#include <console.h>
#include <efi_loader.h>
#include <malloc.h>
#include <mapmem.h>
#include <pe.h>
#include <stdio.h>
#include <stdio_dev.h>
#include <tables_csum.h>
#include <video.h>
#include "boot_logo.h"

/* Four panes in one colour. Drawn here: no picture is stored in the firmware. */
#define LOGO_WIDTH 282U
#define LOGO_HEIGHT 284U
#define LOGO_STRIDE 848U	/* bytes of a row, 24 bits per pixel, a multiple of four */
#define LOGO_OFFSET ((u32)sizeof(struct bmp_header))
#define LOGO_SIZE (LOGO_OFFSET + LOGO_STRIDE * LOGO_HEIGHT)
#define LOGO_CENTER_SHIFT 18U

#define RESOURCES 2		/* the place of the resources in the PE data directory */

static const efi_guid_t acpi_guid = EFI_ACPI_TABLE_GUID;
static const efi_guid_t gop_guid = EFI_GRAPHICS_OUTPUT_PROTOCOL_GUID;
static const efi_guid_t image_guid = EFI_LOADED_IMAGE_PROTOCOL_GUID;

struct logo_tables {
	struct acpi_rsdp rsdp __aligned(16);
	struct acpi_rsdt rsdt __aligned(16);
	struct acpi_xsdt xsdt __aligned(16);
	struct acpi_bgrt bgrt __aligned(16);
};

/* A string of a version resource: its name and a zero, filled up to four bytes, its value and a zero. */
static bool version_says(const u8 *at, u32 size, const u16 *name, u32 name_size, const u16 *value, u32 value_size)
{
	u32 i, next;

	for (i = 0; i < size && size - i >= name_size; i += 2) {
		if (memcmp(at + i, name, name_size))
			continue;
		next = ALIGN(i + name_size, 4);
		if (next < size && size - next >= value_size && !memcmp(at + next, value, value_size))
			return true;
	}
	return false;
}

#define VERSION_SAYS(at, size, name, value) version_says(at, size, name, sizeof(name), value, sizeof(value))

/* Is the program that starts next Microsoft's boot manager? Its headers are the ones the PE loader has just accepted. */
static bool starts_windows(efi_handle_t handle)
{
	const IMAGE_DATA_DIRECTORY *resources;
	const IMAGE_NT_HEADERS32 *nt;
	struct efi_loaded_image *image;
	const u8 *base;
	u32 size, at;

	if (EFI_CALL(efi_handle_protocol(handle, &image_guid, (void **)&image)) != EFI_SUCCESS || !image ||
	    !image->image_base || image->image_size > SZ_1G || image->image_size < sizeof(IMAGE_DOS_HEADER))
		return false;
	base = image->image_base;
	size = image->image_size;
	at = ((const IMAGE_DOS_HEADER *)base)->e_lfanew;
	if (at & 3 || at > size || size - at < sizeof(*nt))
		return false;
	nt = (const void *)(base + at);
	if (nt->Signature != IMAGE_NT_SIGNATURE || nt->OptionalHeader.Magic != IMAGE_NT_OPTIONAL_HDR32_MAGIC ||
	    nt->OptionalHeader.NumberOfRvaAndSizes <= RESOURCES)
		return false;
	resources = &nt->OptionalHeader.DataDirectory[RESOURCES];
	at = resources->VirtualAddress;
	if (!at || at & 3 || at > size || resources->Size > size - at)
		return false;
	return VERSION_SAYS(base + at, resources->Size, u"CompanyName", u"Microsoft Corporation") &&
	       VERSION_SAYS(base + at, resources->Size, u"InternalName", u"bootmgr.exe");
}

/* As a bottom-up BMP. The slanted edge starts 40.68 pixels from the top and rises 0.1432 pixels with every column. */
static void draw_logo(u8 *bitmap)
{
	struct bmp_header *header = (void *)bitmap;
	u32 row, col, seen;
	s32 edge;
	u8 *dst;

	memset(bitmap, 0, LOGO_SIZE);
	header->signature[0] = 'B';
	header->signature[1] = 'M';
	header->file_size = cpu_to_le32(LOGO_SIZE);
	header->data_offset = cpu_to_le32(LOGO_OFFSET);
	header->size = cpu_to_le32(40);
	header->width = cpu_to_le32(LOGO_WIDTH);
	header->height = cpu_to_le32(LOGO_HEIGHT);
	header->planes = cpu_to_le16(1);
	header->bit_count = cpu_to_le16(24);
	for (row = 0; row < LOGO_HEIGHT; ++row) {
		if (row >= 138 && row < 145)
			continue;
		dst = bitmap + LOGO_OFFSET + (LOGO_HEIGHT - 1 - row) * LOGO_STRIDE;
		for (col = 0; col < LOGO_WIDTH; ++col, dst += 3) {
			if (col >= 119 && col < 126)
				continue;
			/* How much of this pixel is below the edge, of 65536; the lower half is the upper one in a mirror. */
			edge = (min(row, LOGO_HEIGHT - 1 - row) + 1) * 65536 - (2666004 - (s32)col * 9385);
			seen = clamp(edge, 0, 65536);
			dst[0] = 255 * seen / 65536;
			dst[1] = 204 * seen / 65536;
		}
	}
}

/* These profiles own their ACPI roots. Keep all existing entries and their order. */
static int root_count(const struct acpi_table_header *root, const char *sig, u32 step)
{
	u32 bytes, i;
	const u8 *entries;

	if (!root || memcmp(root->signature, sig, 4) || root->length < sizeof(*root) ||
	    root->length > sizeof(*root) + (MAX_ACPI_TABLES - 1) * step ||
	    table_compute_checksum(root, root->length))
		return -1;
	bytes = root->length - sizeof(*root);
	if (bytes % step)
		return -1;
	entries = (const u8 *)(root + 1);
	for (i = 0; i < bytes; i += step) {
		u64 addr = 0;

		memcpy(&addr, entries + i, step);
		if (!addr || addr > (uintptr_t)-1 ||
		    !memcmp(nomap_sysmem(addr, 4), "BGRT", 4))
			return -1;
	}
	return bytes / step;
}

static void checksum(struct acpi_table_header *header)
{
	header->checksum = 0;
	header->checksum = table_compute_checksum(header, header->length);
}

static bool make_tables(struct mocha_boot_logo *state, u32 x, u32 y)
{
	struct acpi_rsdp *old = efi_get_configuration_table(&acpi_guid);
	struct acpi_rsdt *rsdt;
	struct acpi_xsdt *xsdt;
	struct logo_tables *tables;
	struct acpi_bgrt *bgrt;
	int nr, nx;

	_Static_assert(sizeof(*tables) <= EFI_PAGE_SIZE, "graphics tables fit one page");
	_Static_assert(sizeof(*bgrt) == 56, "ACPI BGRT size");
	if (!old || memcmp(old->signature, RSDP_SIG, 8) || old->revision < 2 ||
	    old->length != sizeof(*old) || table_compute_checksum(old, 20) ||
	    table_compute_checksum(old, old->length) || !old->rsdt_address ||
	    !old->xsdt_address || old->xsdt_address > (uintptr_t)-1)
		return false;
	rsdt = nomap_sysmem(old->rsdt_address, sizeof(*rsdt));
	xsdt = nomap_sysmem(old->xsdt_address, sizeof(*xsdt));
	nr = root_count(&rsdt->header, "RSDT", sizeof(rsdt->entry[0]));
	nx = root_count(&xsdt->header, "XSDT", sizeof(xsdt->entry[0]));
	if (nr < 0 || nx < 0)
		return false;
	if (efi_allocate_pages(EFI_ALLOCATE_ANY_PAGES, EFI_ACPI_RECLAIM_MEMORY,
			       1, &state->tables) != EFI_SUCCESS)
		return false;
	tables = nomap_sysmem(state->tables, EFI_PAGE_SIZE);
	memset(tables, 0, sizeof(*tables));
	state->previous = old;
	bgrt = &tables->bgrt;
	bgrt->header = rsdt->header;
	memcpy(bgrt->header.signature, "BGRT", 4);
	bgrt->header.length = sizeof(*bgrt);
	bgrt->header.revision = 1;
	bgrt->version = 1;
	bgrt->status = 1; /* Displayed, in the native GOP orientation. */
	bgrt->image_type = 0; /* BMP. */
	bgrt->addr = nomap_to_sysmem(state->bitmap);
	bgrt->offset_x = x;
	bgrt->offset_y = y;
	checksum(&bgrt->header);
	memcpy(&tables->rsdt, rsdt, rsdt->header.length);
	tables->rsdt.entry[nr] = nomap_to_sysmem(bgrt);
	tables->rsdt.header.length += sizeof(rsdt->entry[0]);
	checksum(&tables->rsdt.header);
	memcpy(&tables->xsdt, xsdt, xsdt->header.length);
	tables->xsdt.entry[nx] = nomap_to_sysmem(bgrt);
	tables->xsdt.header.length += sizeof(xsdt->entry[0]);
	checksum(&tables->xsdt.header);
	tables->rsdp = *old;
	tables->rsdp.rsdt_address = nomap_to_sysmem(&tables->rsdt);
	tables->rsdp.xsdt_address = nomap_to_sysmem(&tables->xsdt);
	tables->rsdp.checksum = 0;
	tables->rsdp.checksum = table_compute_checksum(&tables->rsdp, 20);
	tables->rsdp.ext_checksum = 0;
	tables->rsdp.ext_checksum = table_compute_checksum(&tables->rsdp, sizeof(*old));
	return true;
}

/* Snapshot the active routes, which can differ from the environment. */
static char *console_route(int file)
{
#ifdef CONFIG_CONSOLE_MUX
	struct stdio_dev *dev;
	size_t len = 0;
	char *route, *p;
	int i;

	for_each_console_dev(i, file, dev)
		len += strlen(dev->name) + 1;
	if (!len)
		return NULL;
	route = malloc(len);
	if (!route)
		return NULL;
	p = route;
	for_each_console_dev(i, file, dev) {
		if (i)
			*p++ = ',';
		strcpy(p, dev->name);
		p += strlen(dev->name);
	}
	return route;
#else
	return stdio_devices[file] ? strdup(stdio_devices[file]->name) : NULL;
#endif
}

static int route_console(int file, const char *route)
{
#ifdef CONFIG_CONSOLE_MUX
	return iomux_doenv(file, route);
#else
	return console_assign(file, route);
#endif
}

void mocha_boot_logo_end(struct mocha_boot_logo *state)
{
	int i;

	for (i = 0; i < 2; ++i) {
		if (state->routes[i]) {
			route_console(i ? stderr : stdout, state->routes[i]);
			free(state->routes[i]);
			state->routes[i] = NULL;
		}
	}
	if (state->published &&
	    efi_install_configuration_table(&acpi_guid, state->previous) != EFI_SUCCESS)
		return; /* The live root still references both allocations. */
	if (state->tables)
		efi_free_pages(state->tables, 1);
	if (state->bitmap)
		efi_free_pool(state->bitmap);
	memset(state, 0, sizeof(*state));
}

void mocha_boot_logo_begin(struct mocha_boot_logo *state, efi_handle_t handle)
{
	struct efi_gop *gop;
	struct efi_gop_mode_info *mode;
	struct efi_gop_pixel *pixels, black __aligned(4) = {};
	struct logo_tables *tables;
	u32 row, col, x, y;
	efi_status_t ret;

	if (!starts_windows(handle)) {
		/* Away with our own text; the console stays on the LCD for the program. */
		EFI_CALL(efi_con_out.clear_screen(&efi_con_out));
		video_sync_all();
		return;
	}
	ret = EFI_CALL(systab.boottime->locate_protocol(&gop_guid, NULL, (void **)&gop));
	if (ret != EFI_SUCCESS || !gop || !gop->mode || !gop->mode->info)
		return;
	mode = gop->mode->info;
	if (mode->width < LOGO_WIDTH + 2 * LOGO_CENTER_SHIFT || mode->height < 2 * LOGO_HEIGHT)
		return;
	x = (mode->width - LOGO_WIDTH) / 2 + LOGO_CENTER_SHIFT;
	y = (mode->height / 1000 * 382 + mode->height % 1000 * 382 / 1000) - LOGO_HEIGHT / 2;
	if (efi_allocate_pool(EFI_BOOT_SERVICES_DATA, LOGO_SIZE, &state->bitmap) != EFI_SUCCESS)
		return;
	draw_logo(state->bitmap);
	if (!make_tables(state, x, y))
		goto failed;
	pixels = malloc(LOGO_WIDTH * LOGO_HEIGHT * sizeof(*pixels));
	if (!pixels)
		goto failed;
	for (row = 0; row < LOGO_HEIGHT; ++row) {
		const u8 *src = (u8 *)state->bitmap + LOGO_OFFSET + (LOGO_HEIGHT - 1 - row) * LOGO_STRIDE;
		struct efi_gop_pixel *dst = pixels + row * LOGO_WIDTH;

		for (col = 0; col < LOGO_WIDTH; ++col, src += 3) {
			dst[col] = (struct efi_gop_pixel){src[0], src[1], src[2], 0};
		}
	}
	state->routes[0] = console_route(stdout);
	state->routes[1] = console_route(stderr);
	if (!state->routes[0] || !state->routes[1] || route_console(stdout, "serial") ||
	    route_console(stderr, "serial")) {
		free(pixels);
		goto failed;
	}
	ret = EFI_CALL(gop->blt(gop, &black, EFI_BLT_VIDEO_FILL, 0, 0, 0, 0,
				mode->width, mode->height, 0));
	if (ret == EFI_SUCCESS)
		ret = EFI_CALL(gop->blt(gop, pixels, EFI_BLT_BUFFER_TO_VIDEO, 0, 0, x, y,
					LOGO_WIDTH, LOGO_HEIGHT, 0));
	free(pixels);
	if (ret != EFI_SUCCESS)
		goto failed;
	video_sync_all();
	tables = nomap_sysmem(state->tables, EFI_PAGE_SIZE);
	if (efi_install_configuration_table(&acpi_guid, &tables->rsdp) != EFI_SUCCESS)
		goto failed;
	state->published = true;
	printf("Windows logo: GOP %ux%u, BMP %ux%u at (%u,%u), BGRT=%p\n",
	       mode->width, mode->height, LOGO_WIDTH, LOGO_HEIGHT, x, y, &tables->bgrt);
	return;
failed:
	mocha_boot_logo_end(state);
}

#ifdef MOCHA_WRAP_WINDOWS_DISPATCH
efi_status_t __real_do_bootefi_exec(efi_handle_t handle, void *load_options);

efi_status_t __wrap_do_bootefi_exec(efi_handle_t handle, void *load_options)
{
	struct mocha_boot_logo state = {};
	efi_status_t status;

	mocha_boot_logo_begin(&state, handle);
	status = __real_do_bootefi_exec(handle, load_options);
	mocha_boot_logo_end(&state);
	return status;
}
#endif
