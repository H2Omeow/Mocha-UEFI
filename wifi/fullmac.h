#ifndef MOCHA_FULLMAC_H
#define MOCHA_FULLMAC_H
#include "wire.h"
#define MW_BUSY (-7)
#define MW_FIRMWARE (-10)
#define MW_NO_CREDIT (-11)
#define MW_ETH_MAX 1518u
#define MW_OPEN 0u
#define MW_WPA2_CCMP 1u
#define MW_SCAN_BAND_2G 1u
#define MW_SCAN_BAND_5G 2u
#define MW_SCAN_BAND_ALL (MW_SCAN_BAND_2G | MW_SCAN_BAND_5G)
#define MW_PHASE_DOWN 0u
#define MW_PHASE_READY 1u
#define MW_PHASE_ASSOCIATING 2u
#define MW_PHASE_ASSOCIATED 3u
#define MW_PHASE_FAILED 4u
struct mw_fullmac;
struct mw_ssid { unsigned length; mw_u8 bytes[32]; };
struct mw_bss {
    struct mw_ssid ssid; mw_u8 bssid[6]; unsigned channel, beacon_period, capability;
    int rssi_dbm; const mw_u8 *ies; unsigned ie_size;
    unsigned tsf_valid; unsigned long long tsf; /* Stock escan BSS v109 omits TSF. */
};
struct mw_join_params {
    struct mw_ssid ssid; mw_u8 bssid[6]; /* all zero means any BSSID */
    unsigned security; const mw_u8 *association_ies; unsigned ie_size;
};
struct mw_key {
    unsigned index, pairwise, remove; mw_u8 peer[6], ccmp[16], receive_pn[6]; unsigned has_pn;
};
struct mw_callbacks {
    void *context;
    void (*bss)(void *, const struct mw_bss *);
    void (*scan_done)(void *, mw_result);
    void (*link)(void *, int associated, const mw_u8 bssid[6], mw_u32 firmware_status, mw_u32 reason);
    void (*ethernet)(void *, const mw_u8 *frame, unsigned size);
    void (*fault)(void *, mw_result, mw_u32 firmware_status);
};
struct mw_transport {
    struct mw_io io;
    /* Own exactly the selected function's IOEx bit and wait for its IORx transition. */
    mw_result (*enable)(void *, unsigned function, int enabled);
    void (*delay_us)(void *, unsigned);
    mw_u32 (*now_ms)(void *);
};
/* All methods run on a single PASSIVE_LEVEL worker. Do not re-enter from callbacks.
   The caller owns context storage and buffer lifetimes. Callback data expires on return.
   Ethernet is DA|SA|EtherType|payload, no FCS. Native Wi-Fi converts using its peer/BSSID.
   Windows supplies EAPOL and CCMP keys. Keep its controlled port closed until authorized. */
unsigned mw_fullmac_bytes(void);
mw_result mw_start(struct mw_fullmac *, const struct mw_transport *, const struct mw_callbacks *,
                   const struct mw_firmware *, const mw_u8 factory_mac[6]);
void mw_stop(struct mw_fullmac *, int surprise_removed);
/* A single band scans only firmware-legal channels in that band. ALL requests the card's regulatory default.
   passive must be 0 (active/auto subject to regulatory rules) or 1 (forced passive). Both wrappers pass 0. */
mw_result mw_scan_mode(struct mw_fullmac *, const struct mw_ssid *directed_or_null, unsigned bands, int passive);
mw_result mw_scan_bands(struct mw_fullmac *, const struct mw_ssid *directed_or_null, unsigned bands);
mw_result mw_scan(struct mw_fullmac *, const struct mw_ssid *directed_or_null);
mw_result mw_join(struct mw_fullmac *, const struct mw_join_params *);
/* Query after link-up on the worker, outside the callback. Counts are output bytes. */
mw_result mw_assoc_ies(struct mw_fullmac *, mw_u8 *request, unsigned request_capacity, unsigned *request_size,
                       mw_u8 *response, unsigned response_capacity, unsigned *response_size);
/* Exact management frame bodies, fixed fields from OEM wl_assoc_info_t plus actual IEs.
   MAC management header excluded. A missing firmware body yields zero output bytes. */
mw_result mw_assoc_frames(struct mw_fullmac *, mw_u8 *request, unsigned request_capacity, unsigned *request_size,
                          mw_u8 *response, unsigned response_capacity, unsigned *response_size, unsigned *reassociation);
mw_result mw_disconnect(struct mw_fullmac *);
mw_result mw_set_key(struct mw_fullmac *, const struct mw_key *);
mw_result mw_set_port(struct mw_fullmac *, int authorized);
mw_result mw_send_ethernet(struct mw_fullmac *, const mw_u8 *ethernet, unsigned size);
mw_result mw_service(struct mw_fullmac *);
unsigned mw_phase(const struct mw_fullmac *);
#endif
