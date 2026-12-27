/* The same table is built twice, with Microsoft's ARM compiler and SDK, and
   with the freestanding ARMNT compiler and the companion's declarations. */
#ifdef MT_MICROSOFT_SDK
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#define PICK(sdk, app) sdk
#define OFFSET(type, member) FIELD_OFFSET(type, member)
#else
#include "../win_input.h"
#define PICK(sdk, app) app
#define OFFSET(type, member) __builtin_offsetof(type, member)
#endif

#define PI PICK(POINTER_INFO, MtPointerInfo)
#define TI PICK(POINTER_TOUCH_INFO, MtPointerTouchInfo)
#define FIELD(structure, member) OFFSET(structure, member)

#ifdef MT_MICROSOFT_SDK
/* Type-check the documented entry points in the actual SDK. */
BOOL (WINAPI * const mt_ref_init)(UINT, DWORD) = InitializeTouchInjection;
BOOL (WINAPI * const mt_ref_inject)(UINT, const TI *) = InjectTouchInput;
UINT (WINAPI * const mt_ref_mouse)(UINT, INPUT *, int) = SendInput;
#endif

#pragma section(".mtabi", read)
__declspec(allocate(".mtabi")) const unsigned int mt_win32_abi[] = {
    sizeof(void *), sizeof(POINT), sizeof(RECT), sizeof(PI), sizeof(TI), sizeof(INPUT),
    FIELD(PI, pointerType), FIELD(PI, pointerId), FIELD(PI, frameId), FIELD(PI, pointerFlags),
    FIELD(PI, sourceDevice), FIELD(PI, hwndTarget), FIELD(PI, ptPixelLocation),
    FIELD(PI, ptHimetricLocation), FIELD(PI, ptPixelLocationRaw), FIELD(PI, ptHimetricLocationRaw),
    FIELD(PI, dwTime), FIELD(PI, historyCount), FIELD(PI, PICK(InputData, inputData)),
    FIELD(PI, dwKeyStates), FIELD(PI, PICK(PerformanceCount, performanceCount)),
    FIELD(PI, PICK(ButtonChangeType, buttonChangeType)),
    FIELD(TI, pointerInfo), FIELD(TI, touchFlags), FIELD(TI, touchMask), FIELD(TI, rcContact),
    FIELD(TI, rcContactRaw), FIELD(TI, orientation), FIELD(TI, pressure),
    FIELD(INPUT, type), FIELD(INPUT, PICK(mi.dx, u.mouse.dx)), FIELD(INPUT, PICK(mi.dy, u.mouse.dy)),
    FIELD(INPUT, PICK(mi.mouseData, u.mouse.data)), FIELD(INPUT, PICK(mi.dwFlags, u.mouse.flags)),
    FIELD(INPUT, PICK(mi.time, u.mouse.time)), FIELD(INPUT, PICK(mi.dwExtraInfo, u.mouse.extra)),
    PICK(PT_TOUCH, MT_PT_TOUCH), PICK(POINTER_FLAG_INRANGE, MT_INRANGE),
    PICK(POINTER_FLAG_INCONTACT, MT_INCONTACT), PICK(POINTER_FLAG_CANCELED, MT_CANCELED),
    PICK(POINTER_FLAG_DOWN, MT_FLAG_DOWN), PICK(POINTER_FLAG_UPDATE, MT_FLAG_UPDATE),
    PICK(POINTER_FLAG_UP, MT_FLAG_UP), PICK(TOUCH_MASK_CONTACTAREA, MT_MASK_CONTACTAREA),
    PICK(TOUCH_MASK_ORIENTATION, MT_MASK_ORIENTATION), PICK(TOUCH_MASK_PRESSURE, MT_MASK_PRESSURE),
    PICK(INPUT_MOUSE, 0), PICK(MOUSEEVENTF_MOVE, MT_MOUSE_MOVE), PICK(MOUSEEVENTF_LEFTDOWN, MT_LEFT_DOWN),
    PICK(MOUSEEVENTF_LEFTUP, MT_LEFT_UP), PICK(MOUSEEVENTF_VIRTUALDESK, MT_VIRTUAL_DESK),
    PICK(MOUSEEVENTF_ABSOLUTE, MT_MOUSE_ABSOLUTE), PICK(TOUCH_FEEDBACK_DEFAULT, 1)
};
