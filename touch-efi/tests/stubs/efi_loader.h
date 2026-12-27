/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef TEST_EFI_LOADER_H
#define TEST_EFI_LOADER_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef size_t efi_uintn_t;
typedef unsigned long efi_status_t;
typedef struct { u32 a; u16 b, c; u8 d[8]; } efi_guid_t;
#define EFI_GUID(a,b,c,...) {a,b,c,{__VA_ARGS__}}
#define __efi_runtime
#define __efi_runtime_rodata
#define __efi_runtime_data __attribute__((section("mocha_rt")))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define IS_ALIGNED(x,a) (((x) & ((a) - 1)) == 0)
#define EFI_PAGE_SHIFT 12
#define EFI_PAGE_SIZE 4096U
#define EFI_PAGE_MASK (EFI_PAGE_SIZE - 1)
#define EFI_MEMORY_RUNTIME (1ULL << 63)
#define EFI_MMAP_IO 11
#define EFI_BOOT_SERVICES_DATA 4
#define EFI_RUNTIME_SERVICES_DATA 6
#define EFI_VARIABLE_BOOTSERVICE_ACCESS 2U
#define EFI_VARIABLE_RUNTIME_ACCESS 4U
#define EFI_SUCCESS 0
#define EFI_INVALID_PARAMETER 2
#define EFI_BUFFER_TOO_SMALL 5
#define EFI_NOT_READY 6
#define EFI_DEVICE_ERROR 7
#define EFI_OUT_OF_RESOURCES 9
#define EFI_NOT_FOUND 14
struct efi_mem_desc { u32 type, pad; u64 physical_start, virtual_start, num_pages, attribute; };
static inline void efi_memcpy_runtime(void *dst, const void *src, size_t len) { memcpy(dst, src, len); }
efi_status_t efi_add_memory_map(u64 start, u64 size, int type);
#endif
