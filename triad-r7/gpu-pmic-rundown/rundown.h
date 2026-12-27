#ifndef MOCHA_PMIC_RUNDOWN_H
#define MOCHA_PMIC_RUNDOWN_H
#include <ntddk.h>
#include "../gpu-pmic-connection/sample.h"

/* Private nonpaged storage, stable through every API call and its return.
 * All entry points run at PASSIVE_LEVEL. Initialize once, before publication. */
enum { PmicRouteBytes = 28, PmicMaxDrainMs = 5000 };
enum { PmicDrainRefused, PmicDrained, PmicDrainPending };
typedef void (*MOCHA_PMIC_DROP)(void *cookie, const MOCHA_PMIC_REQUEST *retired);
typedef struct {
    FAST_MUTEX Guard;
    KEVENT Idle;
    unsigned Phase, Low, High;
    void *Holder;
    MOCHA_PMIC_BINDING Active;
    unsigned char Wire[PmicRouteBytes];
    MOCHA_PMIC_DROP Drop;
    void *DropCookie;
} MOCHA_PMIC_RUNDOWN;

/* One distinct, stable hold per caller. Unpin exactly once after a successful Pin. */
typedef struct { MOCHA_PMIC_RUNDOWN *State; } MOCHA_PMIC_HOLD;
int MochaPmicPinBinding(void *hold, MOCHA_PMIC_BINDING *binding);
void MochaPmicUnpinBinding(void *hold);

void MochaPmicRundownInit(MOCHA_PMIC_RUNDOWN *s);
/* Only the trusted board adapter may publish. It already holds the real
 * controller/child D0, PnP and firmware/DFLL grants for this route. A return
 * of 1 transfers those holds to this session until drop(cookie, ticket).
 * Supply zero epoch in b; ticket and all arguments must be disjoint.
 * On refusal the caller still owns the holds and ticket is unchanged. */
int MochaPmicPublish(MOCHA_PMIC_RUNDOWN *s, const MOCHA_PMIC_BINDING *b,
                     MOCHA_PMIC_DROP drop, void *cookie, MOCHA_PMIC_REQUEST *ticket);
/* Seal is non-draining. It does not cancel a transfer or release any hold. */
int MochaPmicSeal(MOCHA_PMIC_RUNDOWN *s, const MOCHA_PMIC_REQUEST *ticket);
/* Only the matching sealed epoch can drain. Timeout leaves it sealed for a
 * later attempt. No queue, controller or completion lock may be held here. */
int MochaPmicDrain(MOCHA_PMIC_RUNDOWN *s, const MOCHA_PMIC_REQUEST *ticket, unsigned budget_ms);
int MochaPmicRundownSample(MOCHA_PMIC_RUNDOWN *s, const MOCHA_PMIC_REQUEST *request,
                           MOCHA_SMPS45_VIEW *out);
#endif
