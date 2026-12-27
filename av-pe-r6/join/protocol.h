#ifndef MOCHA_JOIN_PROTOCOL_H
#define MOCHA_JOIN_PROTOCOL_H
#include <stddef.h>
#include <stdint.h>

/* A ticket is created once, from disjoint bytes of the OS RNG. No user input. */
enum { SSID_LEN = 16, KEY_LEN = 19, SEED_LEN = 26, PROFILE_CAP = 768 };
typedef struct { wchar_t ssid[SSID_LEN+1], key[KEY_LEN+1]; } Ticket;
void burn(void *ptr, size_t n);
void make_ticket(Ticket *out, const uint8_t seed[SEED_LEN]);
int make_profile(wchar_t *xml, size_t cap, const Ticket *t);
int ssid_matches(const uint8_t *bytes, size_t n, const Ticket *t);
/* Returns -1 for malformed input, otherwise exact whole hardware-ID match (0/1). */
int hardware_match(const wchar_t *list, size_t units, const wchar_t *wanted);
int guid_matches(const wchar_t *reg, size_t units, uint32_t a, uint16_t b,
                 uint16_t c, const uint8_t d[8]);
#endif
