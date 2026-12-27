/* The GPU of ../model inside a virtual machine, for the build mochagpu-model.sys. Never in the driver for the tablet. */
#pragma once

NTSTATUS MgpModelStart(ADAPTER *a);
ULONG MgpModelRead(ADAPTER *a, ULONG block, ULONG offset);
VOID MgpModelWrite(ADAPTER *a, ULONG block, ULONG offset, ULONG value);
