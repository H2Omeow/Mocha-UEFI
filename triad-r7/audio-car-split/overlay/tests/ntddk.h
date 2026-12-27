/* Native source test only. No physical mappings, Windows imports or WDK ABI. */
#pragma once
#include <stddef.h>
#include <stdint.h>
typedef void VOID, *PVOID, *PKEVENT, *HANDLE, *PKINTERRUPT, *PMDL, *PDMA_ADAPTER;
typedef void *PDEVICE_OBJECT, *PCM_RESOURCE_LIST;
typedef int NTSTATUS, MEMORY_CACHING_TYPE, KDPC, KMUTEX, KEVENT;
typedef uint8_t UCHAR, *PUCHAR, BOOLEAN;
typedef uint32_t ULONG, *PULONG;
typedef uintptr_t ULONG_PTR;
typedef uint64_t ULONGLONG;
typedef int64_t LONGLONG;
typedef struct { int64_t QuadPart; } PHYSICAL_ADDRESS, LARGE_INTEGER;
#define MAXULONG_PTR UINTPTR_MAX
#define DECLSPEC_ALIGN(n) _Alignas(n)
#define KernelMode 0
#define FALSE 0
void KeDelayExecutionThread(int mode, int alertable, LARGE_INTEGER *t);
ULONG HostRead(PULONG p);
void HostWrite(PULONG p, ULONG v);
#define READ_REGISTER_ULONG(p) HostRead(p)
#define WRITE_REGISTER_ULONG(p, v) HostWrite(p, v)
