#ifndef MOCHA_WIFI_PROBE_ABI_H
#define MOCHA_WIFI_PROBE_ABI_H
#include "wire.h"
/* {FECC5354-6D1A-43D4-9787-8BC741DD2731} */
#define MW_INTERFACE_GUID {0xfecc5354,0x6d1a,0x43d4,{0x97,0x87,0x8b,0xc7,0x41,0xdd,0x27,0x31}}
/* FILE_DEVICE_UNKNOWN, function 0x800, METHOD_BUFFERED, FILE_READ_ACCESS. */
#define MW_IOCTL_STATUS 0x00226000u
#define MW_ABI 1u
struct mw_snapshot {
    mw_u32 size, version, function, cccr_revision, io_enable, io_ready, interrupt_enable;
    mw_u32 common_pointer, common_vendor, common_product;
    mw_u32 function_pointer, function_vendor, function_product;
    mw_u32 chip_id, block_length, irq_resources;
    mw_u32 common_status, function_status, chip_status, bus_status, cccr_status;
};
#endif
