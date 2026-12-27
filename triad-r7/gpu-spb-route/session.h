#ifndef MOCHA_SPB_SESSION_H
#define MOCHA_SPB_SESSION_H
#include "sample_route.h"
#include "../gpu-pmic-rundown/rundown.h"

/* Board-owned nonpaged storage. Bind each endpoint once, in its own driver.
 * Keep both objects and this storage alive until callbacks and calls have returned. */
typedef struct {
    MOCHA_PMIC_RUNDOWN Power;
    KMUTEX Guard;
    KEVENT Stopped;
    WDFDEVICE Child, Controller;
    unsigned InD0, Stopping, IdLow, IdHigh;
    MOCHA_PMIC_REQUEST Ticket;
    SPBTARGET Target;
    PFILE_OBJECT File; /* Identity only. Never reference or dereference a weak pointer. */
} MOCHA_SPB_SESSION;

/* The shared mutex leaves IRQL at PASSIVE_LEVEL when entering the existing
 * PMIC rundown. No framework I/O, final dereference, drain or Drop holds it. */
static inline void MochaSpbLock(MOCHA_SPB_SESSION *s)
{ (void)KeWaitForMutexObject(&s->Guard, Executive, KernelMode, FALSE, NULL); }
static inline void MochaSpbUnlock(MOCHA_SPB_SESSION *s)
{ (void)KeReleaseMutex(&s->Guard, FALSE); }

enum { MochaSpbChild = 1, MochaSpbHost = 2 };
void MochaSpbSessionInit(MOCHA_SPB_SESSION *s);
NTSTATUS MochaSpbAttach(MOCHA_SPB_SESSION *s, WDFDEVICE device, unsigned role);
MOCHA_SPB_SESSION *MochaSpbGetSession(WDFDEVICE device);
EVT_WDF_DEVICE_D0_ENTRY MochaSpbD0Entry;
EVT_WDF_DEVICE_D0_EXIT MochaSpbD0Exit;
NTSTATUS MochaSpbConfigurePower(WDF_PNPPOWER_EVENT_CALLBACKS *pnp);
NTSTATUS MochaSpbConfigureTargets(SPB_CONTROLLER_CONFIG *config);
/* Publish only with the real sleep/stop, bus and firmware holds already owned.
 * Successful publish transfers responsibility for those holds to Drop. */
int MochaSpbPublish(MOCHA_SPB_SESSION *s, const MOCHA_PMIC_BINDING *b,
                    MOCHA_PMIC_DROP drop, void *cookie, MOCHA_PMIC_REQUEST *ticket);
int MochaPmicSampleSession(MOCHA_SPB_SESSION *s, const MOCHA_PMIC_REQUEST *request,
                           MOCHA_SMPS45_VIEW *out);
#endif
