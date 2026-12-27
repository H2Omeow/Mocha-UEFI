#ifndef MOCHA_SDBUS_IO_H
#define MOCHA_SDBUS_IO_H
#include "sdbus_ops.h"
/* Separate F2 service owns its PDO. The F1 transport holds the sibling FILE_OBJECT,
   sends kernel-only requests to the referenced stack, and closes it on halt/removal. */
typedef struct {
    MW_SD_FN f1;
    volatile LONG cancelled;
    PFILE_OBJECT f2_file;
    PDEVICE_OBJECT f2_device;
    NTSTATUS lastStatus;
} MW_WIN_BUS;
NTSTATUS mw_win_open(MW_WIN_BUS *, PDEVICE_OBJECT f1_pdo, PDEVICE_OBJECT lower_target,
                     struct mw_transport *out);
/* May be called from another thread to abort between card transactions. Join worker before close. */
void mw_win_cancel(MW_WIN_BUS *);
void mw_win_close(MW_WIN_BUS *);
/* Immutable stock code and board calibration; patch only the MAC in caller storage. */
unsigned mw_stock_nvram_bytes(void);
mw_result mw_stock_image(const mw_u8 factory_mac[6], mw_u8 *nvram, unsigned capacity, struct mw_firmware *out);
#endif
