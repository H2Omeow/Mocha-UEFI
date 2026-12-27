#ifndef MOCHA_VHF_POLL_H
#define MOCHA_VHF_POLL_H
#include "report.h"
#include "diagnostics.h"

/* 15035 HAL translates EFI_NOT_READY to DEVICE_NOT_READY. The NT EFI
 * converter uses NOT_FOUND for the same EFI result. EFI_NOT_FOUND itself
 * is VARIABLE_NOT_FOUND in both. EFI_TIMEOUT may even be positive 0x102. */
#define MOCHA_DEVICE_NOT_READY 0xc00000a3u
#define MOCHA_NT_NOT_FOUND 0xc0000225u
#define MOCHA_VARIABLE_NOT_FOUND 0xc0000100u
#define MOCHA_READY_GRACE_MS 80u

enum { MOCHA_NONE, MOCHA_SAMPLE, MOCHA_CANCEL };
typedef struct {
    MtContact contact;           /* state accepted by VHF */
    MtSample staged;             /* one input retained across submit backpressure */
    unsigned int work, last_valid_ms;
    MochaVhfStats stats;
} MochaPoll;

void mocha_read_result(MochaPoll *p, unsigned int status, const uint8_t *bytes,
                       unsigned int length, unsigned int now);
void mocha_deliver(MochaPoll *p, unsigned int now, MtEmit emit, void *context);
void mocha_stop(MochaPoll *p, unsigned int now, MtEmit emit, void *context);
unsigned int mocha_next_delay(unsigned int start, unsigned int finish, unsigned int period);
#endif
