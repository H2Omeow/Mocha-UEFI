#include "poll.h"

static const MtScreen hid_screen = { 0, 0, 32767, 32767 };

unsigned int mocha_next_delay(unsigned int start, unsigned int finish, unsigned int period)
{
    unsigned int elapsed = finish - start; /* also correct across clock wrap */
    return elapsed >= period ? 1 : period - elapsed;
}

void mocha_read_result(MochaPoll *p, unsigned int status, const uint8_t *bytes,
                       unsigned int length, unsigned int now)
{
    MochaVhfStats *s = &p->stats;
    MtSample sample;
    s->read_status = status;
    s->length = length;
    s->decode = MOCHA_NO_DECODE;
    if (status == 0) {
        s->decode = mt_decode(bytes, length, 0, &sample);
        if (s->decode == MT_VALID) {
            unsigned int changed = !s->valid || sample.sequence != s->sequence || sample.source != s->source;
            if (changed) {
                ++s->fresh;
                if (sample.down && (!s->valid || !s->tip || sample.source != s->source)) ++s->sample_down;
                if (!sample.down && s->valid && s->tip && sample.source == s->source) ++s->sample_up;
            }
            ++s->valid;
            s->sequence = sample.sequence;
            s->source = sample.source;
            s->x = sample.x;
            s->y = sample.y;
            s->tip = sample.down;
            p->last_valid_ms = now;
            p->staged = sample;
            p->work = MOCHA_SAMPLE;
            return;
        }
        if (s->decode == MT_FIXTURE_DISABLED) ++s->rejected;
    }
    if (status == MOCHA_DEVICE_NOT_READY || status == MOCHA_NT_NOT_FOUND || s->decode == MT_NOT_READY) {
        ++s->not_ready;
        /* An idle/untrusted read is not a new finger or lift. Preserve a
         * contact through a short busy interval, never renew it from errors. */
        if (!p->contact.active || now - p->last_valid_ms < MOCHA_READY_GRACE_MS) return;
    } else {
        ++s->errors;
    }
    p->work = MOCHA_CANCEL;
}

void mocha_deliver(MochaPoll *p, unsigned int now, MtEmit emit, void *context)
{
    MtContact candidate;
    MtResult result;
    if (!p->work) return;
    candidate = p->contact;
    /* At most one emission per transaction: this state contains only
     * committed reports. Interruptions require a lift before a new DOWN.
     * A failed candidate (including its release_pending bit) is discarded.
     * Retry its same source sample before consuming another firmware event. */
    if (p->work == MOCHA_SAMPLE)
        result = mt_observe(&candidate, &p->staged, hid_screen, now, 1, emit, context);
    else
        result = mt_interrupt(&candidate, emit, context);
    if (result != MT_OUTPUT_FAILED) {
        p->contact = candidate;
        p->work = MOCHA_NONE;
        if (result == MT_STALE || result == MT_CONFLICT) ++p->stats.rejected;
    }
    p->stats.pending = p->work;
}

void mocha_stop(MochaPoll *p, unsigned int now, MtEmit emit, void *context)
{
    /* Abandon an undelivered new press on suspend. A delivered press still
     * needs a terminal report even when the previous attempt failed. */
    if (p->contact.active || (p->contact.have_sample && p->contact.last_sample.down) ||
        (p->work == MOCHA_SAMPLE && p->staged.down)) p->contact.wait_for_lift = 1;
    p->work = MOCHA_CANCEL;
    mocha_deliver(p, now, emit, context);
    p->contact.have_sample = 0;
}
