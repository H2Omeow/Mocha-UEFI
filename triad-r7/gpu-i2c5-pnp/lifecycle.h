#ifndef MOCHA_I2C5_PNP_H
#define MOCHA_I2C5_PNP_H
#include "../gpu-i2c5-allocation/allocation.h"

enum { MochaI2c5Host = 1, MochaI2c5Child = 2 };
typedef struct {
    WDFDEVICE Device;
    ULONG Role, Low, High;
} MOCHA_I2C5_CYCLE;

/* Private FDO setup: initialized, non-overlapping records. Register the filled
 * callbacks on that DeviceInit and pass the attributes to WdfDeviceCreate.
 * Call InitRecord once in serialized DeviceAdd before exposing the device. */
NTSTATUS MochaI2c5ConfigureHost(WDF_PNPPOWER_EVENT_CALLBACKS *pnp, WDF_OBJECT_ATTRIBUTES *attrs);
NTSTATUS MochaI2c5ConfigureChild(WDF_PNPPOWER_EVENT_CALLBACKS *pnp, WDF_OBJECT_ATTRIBUTES *attrs);
_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaI2c5InitRecord(WDFDEVICE device, ULONG role);

/* PASSIVE_LEVEL, live referenced object, disjoint caller-owned inputs/outputs.
 * Successful snapshots are observations, NOT borrows or grants. Never retain
 * a cycle across object deletion; handles may later be reused by KMDF. */
_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaI2c5GetCycle(WDFDEVICE device, ULONG role, MOCHA_I2C5_CYCLE *out);
_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaI2c5DescribeHost(WDFDEVICE device, const MOCHA_I2C5_CYCLE *cycle, MOCHA_HOST_ASSIGNMENT *out);
_IRQL_requires_(PASSIVE_LEVEL)
NTSTATUS MochaI2c5DescribeChild(WDFDEVICE device, const MOCHA_I2C5_CYCLE *cycle, MOCHA_CHILD_ASSIGNMENT *out);
#endif
