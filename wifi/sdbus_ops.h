#ifndef MOCHA_SDBUS_OPS_H
#define MOCHA_SDBUS_OPS_H
#include <ntddk.h>
#include <ntddsd.h>
#include "fullmac.h"
typedef struct { SDBUS_INTERFACE_STANDARD bus; UCHAR function; USHORT block; NTSTATUS lastStatus; } MW_SD_FN;
NTSTATUS mw_sd_open(MW_SD_FN *, PDEVICE_OBJECT pdo, PDEVICE_OBJECT lower, UCHAR expected);
void mw_sd_close(MW_SD_FN *);
NTSTATUS mw_sd_property(MW_SD_FN *, int write, SDBUS_PROPERTY, void *, ULONG);
mw_result mw_sd_direct(void *, unsigned, int, mw_u32, mw_u8 *);
mw_result mw_sd_extended(void *, unsigned, int, int, mw_u32, mw_u8 *, unsigned);
mw_result mw_sd_enable(MW_SD_FN *, int enabled);
void mw_sd_delay(void *, unsigned microseconds);
mw_u32 mw_sd_now(void *);
/* F2 requests are internal kernel IRPs, against a referenced file/stack. */
#define MW_F2_GUID {0x899167ca,0xc224,0x41a4,{0x99,0xf1,0x81,0x94,0xd1,0xef,0x51,0x66}}
#define MW_F2_CALL CTL_CODE(FILE_DEVICE_UNKNOWN,0x805,METHOD_NEITHER,FILE_ANY_ACCESS)
#define MW_F2_IDENTIFY 1
#define MW_F2_ENABLE 2
#define MW_F2_FIFO 3
#define MW_PARENT_CHARS 256
typedef struct { ULONG size,operation,write,increment,bytes; mw_result result; mw_u8 *buffer;
                 WCHAR parent[MW_PARENT_CHARS]; } MW_F2_REQUEST;
NTSTATUS mw_sd_parent(PDEVICE_OBJECT,WCHAR parent[MW_PARENT_CHARS]);
#endif
