/* Host test declarations only. The production target uses the WDK headers. */
#ifndef MOCHA_ROUTE_HOST_NTDDK_H
#define MOCHA_ROUTE_HOST_NTDDK_H
#include <stddef.h>
#include "../../gpu-pmic-rundown/host-fixture/ntddk.h"
typedef uint16_t WCHAR;
typedef pthread_mutex_t KMUTEX;
void KeInitializeMutex(KMUTEX *m, unsigned level);
int KeReleaseMutex(KMUTEX *m, int wait);
int KeWaitForMutexObject(KMUTEX *m, int reason, int mode, int alertable, LARGE_INTEGER *timeout);
typedef struct _FILE_OBJECT *PFILE_OBJECT;
#define NT_SUCCESS(s) ((NTSTATUS)(s) >= 0)
#define STATUS_INVALID_DEVICE_STATE ((NTSTATUS)0xc0000184u)
#define STATUS_SHARING_VIOLATION ((NTSTATUS)0xc0000043u)
#define STATUS_INVALID_PARAMETER ((NTSTATUS)0xc000000du)
#define STATUS_DEVICE_CONFIGURATION_ERROR ((NTSTATUS)0xc0000182u)
#define _IRQL_requires_(level)
#define PASSIVE_LEVEL 0

intptr_t ObReferenceObject(void *object);
intptr_t ObDereferenceObject(void *object);
#endif
