#ifndef MOCHA_WIN_INPUT_H
#define MOCHA_WIN_INPUT_H

#include "../desktop/win32.h"
#include "contact.h"

/* Standard winuser.h structures. The witness is 32-bit ARMNT with 8-byte
   alignment for UINT64. No EFI pointers or device handles cross the ABI. */
typedef struct {
    UINT pointerType, pointerId, frameId, pointerFlags;
    HANDLE sourceDevice;
    HWND hwndTarget;
    POINT ptPixelLocation, ptHimetricLocation, ptPixelLocationRaw, ptHimetricLocationRaw;
    DWORD dwTime;
    UINT historyCount;
    INT inputData;
    DWORD dwKeyStates;
    unsigned long long performanceCount;
    INT buttonChangeType;
} MtPointerInfo;

typedef struct {
    MtPointerInfo pointerInfo;
    UINT touchFlags, touchMask;
    RECT rcContact, rcContactRaw;
    UINT orientation, pressure;
} MtPointerTouchInfo;

typedef BOOL (__stdcall *MtInitializeTouch)(UINT, DWORD);
typedef BOOL (__stdcall *MtInjectTouch)(UINT, const MtPointerTouchInfo *);
typedef struct {
    MtInjectTouch inject; /* NULL selects the explicitly logged SendInput backend. */
    DWORD error;
    int need_update_before_up;
    int delivered_touch_down;
    unsigned cancel_attempt; /* Zero during normal input, 1..3 in terminal recovery. */
    int retried_up;
} MtOutput;

enum { MT_ERROR_INVALID_FUNCTION = 1, MT_ERROR_FILE_NOT_FOUND = 2, MT_ERROR_ACCESS_DENIED = 5,
       MT_ERROR_NOT_READY = 21, MT_ERROR_NOT_SUPPORTED = 50, MT_ERROR_INVALID_PARAMETER = 87,
       MT_ERROR_CALL_NOT_IMPLEMENTED = 120, MT_ERROR_MOD_NOT_FOUND = 126, MT_ERROR_PROC_NOT_FOUND = 127,
       MT_ERROR_ALREADY_EXISTS = 183, MT_ERROR_ENVVAR_NOT_FOUND = 203, MT_ERROR_PRIVILEGE_NOT_HELD = 1314,
       MT_ERROR_TIMEOUT = 1460 };
enum { MT_PT_TOUCH = 2, MT_INRANGE = 2, MT_INCONTACT = 4, MT_CANCELED = 0x8000,
       MT_FLAG_DOWN = 0x10000, MT_FLAG_UPDATE = 0x20000, MT_FLAG_UP = 0x40000 };
enum { MT_MASK_CONTACTAREA = 1, MT_MASK_ORIENTATION = 2, MT_MASK_PRESSURE = 4 };
enum { MT_MOUSE_MOVE = 1, MT_LEFT_DOWN = 2, MT_LEFT_UP = 4,
       MT_VIRTUAL_DESK = 0x4000, MT_MOUSE_ABSOLUTE = 0x8000 };

#if defined(_WIN32)
_Static_assert(sizeof(void *) == 4 && sizeof(WCHAR) == 2, "ARMNT Windows target");
_Static_assert(sizeof(MtPointerInfo) == 88 && sizeof(MtPointerTouchInfo) == 136, "winuser touch ABI");
_Static_assert(__builtin_offsetof(MtPointerInfo, ptPixelLocation) == 24 &&
               __builtin_offsetof(MtPointerInfo, performanceCount) == 72 &&
               __builtin_offsetof(MtPointerTouchInfo, rcContact) == 96, "winuser touch offsets");
_Static_assert(sizeof(INPUT) == 28 && __builtin_offsetof(INPUT, u.mouse.flags) == 16,
               "winuser ARMNT INPUT layout");
#endif

API void __stdcall Sleep(DWORD);
int mt_api_unavailable(DWORD error);
BOOL mt_start_output(MtOutput *out, MtInitializeTouch init, MtInjectTouch inject);
int mt_win_emit(void *context, MtAction action, MtPoint point, MtScreen screen);
void mt_log(const char *event, DWORD value);

#endif
