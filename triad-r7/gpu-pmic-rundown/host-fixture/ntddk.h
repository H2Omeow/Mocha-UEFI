/* Host-only subset of ntddk for the pthread fixture; not a driver header. */
#ifndef MOCHA_FIXTURE_NTDDK_H
#define MOCHA_FIXTURE_NTDDK_H

#include <pthread.h>
#include <stdint.h>
#include <string.h>

typedef int32_t NTSTATUS;
typedef struct { int64_t QuadPart; } LARGE_INTEGER;
typedef pthread_mutex_t FAST_MUTEX;
typedef struct {
    pthread_mutex_t lock;
    pthread_cond_t changed;
    int signaled;
    /* Host-only observations/rendezvous; the rundown cannot rely on these. */
    unsigned parked, wakeups, timeouts;
    int hold_timeout, at_timeout, return_timeout;
} KEVENT;

enum { FALSE = 0, TRUE = 1, IO_NO_INCREMENT = 0 };
enum { NotificationEvent = 0, Executive = 0, KernelMode = 0 };
#define STATUS_SUCCESS ((NTSTATUS)0)
#define STATUS_TIMEOUT ((NTSTATUS)0x102)
#define RtlZeroMemory(dst, bytes) ((void)memset((dst), 0, (bytes)))

void ExInitializeFastMutex(FAST_MUTEX *m);
void ExAcquireFastMutex(FAST_MUTEX *m);
void ExReleaseFastMutex(FAST_MUTEX *m);
void KeInitializeEvent(KEVENT *e, int type, int initial);
void KeClearEvent(KEVENT *e);
int KeSetEvent(KEVENT *e, int increment, int wait);
NTSTATUS KeWaitForSingleObject(void *object, int reason, int mode, int alertable,
                               LARGE_INTEGER *timeout);

#endif
