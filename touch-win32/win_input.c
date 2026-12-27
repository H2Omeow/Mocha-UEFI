#include "win_input.h"

int mt_api_unavailable(DWORD error) {
    return error == MT_ERROR_INVALID_FUNCTION || error == MT_ERROR_NOT_SUPPORTED ||
           error == MT_ERROR_CALL_NOT_IMPLEMENTED || error == MT_ERROR_PROC_NOT_FOUND;
}

static void mouse_backend(MtOutput *out, DWORD reason) {
    out->inject = NULL;
    out->need_update_before_up = 0;
    mt_log("BACKEND_SENDINPUT_MOUSE_FALLBACK", reason);
}

BOOL mt_start_output(MtOutput *out, MtInitializeTouch init, MtInjectTouch inject) {
    if (!init || !inject) {
        mouse_backend(out, MT_ERROR_PROC_NOT_FOUND);
        return TRUE;
    }
    SetLastError(0);
    if (!init(1, 1)) { /* TOUCH_FEEDBACK_DEFAULT */
        out->error = GetLastError();
        mt_log("TOUCH_INITIALIZE_ERROR", out->error);
        if (!mt_api_unavailable(out->error)) return FALSE;
        mouse_backend(out, out->error);
        return TRUE;
    }
    out->inject = inject;
    mt_log("BACKEND_TOUCH_INJECTION", 1);
    return TRUE;
}

static int touch_frame(MtOutput *out, UINT flags, MtPoint p, MtScreen screen) {
    MtPointerTouchInfo touch = {0};
    touch.pointerInfo.pointerType = MT_PT_TOUCH;
    touch.pointerInfo.pointerId = 0; /* First and only contact slot. */
    touch.pointerInfo.pointerFlags = flags;
    touch.pointerInfo.ptPixelLocation.x = p.x;
    touch.pointerInfo.ptPixelLocation.y = p.y;
    /* Use explicit, nonempty contact geometry for WinPE. Clip the half-open
       rectangle to the physical desktop even at its last pixel. */
    LONG right = screen.left + screen.width, bottom = screen.top + screen.height;
    touch.touchMask = MT_MASK_CONTACTAREA | MT_MASK_ORIENTATION | MT_MASK_PRESSURE;
    touch.rcContact.left = p.x - 2 < screen.left ? screen.left : p.x - 2;
    touch.rcContact.top = p.y - 2 < screen.top ? screen.top : p.y - 2;
    touch.rcContact.right = p.x + 3 > right ? right : p.x + 3;
    touch.rcContact.bottom = p.y + 3 > bottom ? bottom : p.y + 3;
    touch.orientation = 90;
    touch.pressure = 512;
    for (int attempt = 0; attempt < 3; ++attempt) {
        if (attempt) Sleep(1);
        SetLastError(0);
        if (out->inject(1, &touch)) {
            out->error = 0;
            return TRUE;
        }
        out->error = GetLastError();
        if (out->error != MT_ERROR_NOT_READY) break;
    }
    mt_log("TOUCH_REJECTED_FLAGS", flags);
    mt_log("TOUCH_REJECTED_XY", ((DWORD)(WORD)p.x << 16) | (WORD)p.y);
    mt_log("TOUCH_API_ERROR", out->error);
    return FALSE;
}

static int mouse_frame(MtOutput *out, MtAction action, MtPoint p, MtScreen s) {
    INPUT input = {0}; /* INPUT_MOUSE = 0 */
    if (action == MT_CANCEL) {
        /* Release the button even if the display topology or cursor moved. */
        input.u.mouse.flags = MT_LEFT_UP;
    } else {
        input.u.mouse.dx = (LONG)mt_absolute(p.x, s.left, s.width);
        input.u.mouse.dy = (LONG)mt_absolute(p.y, s.top, s.height);
        input.u.mouse.flags = MT_MOUSE_MOVE | MT_MOUSE_ABSOLUTE | MT_VIRTUAL_DESK;
        if (action == MT_DOWN) input.u.mouse.flags |= MT_LEFT_DOWN;
        if (action == MT_UP) input.u.mouse.flags |= MT_LEFT_UP;
    }
    SetLastError(0);
    if (SendInput(1, &input, sizeof(input)) != 1) {
        out->error = GetLastError();
        return FALSE;
    }
    out->error = 0;
    return TRUE;
}

static int expired_frame(DWORD error) {
    return error == MT_ERROR_TIMEOUT || error == MT_ERROR_INVALID_PARAMETER;
}

static void begin_cancel(MtOutput *out) {
    if (!out->cancel_attempt) {
        out->cancel_attempt = 1;
        mt_log("TOUCH_CANCEL_RECOVERY", out->error);
    }
}

static int end_touch(MtOutput *out, MtAction action, MtPoint p, MtScreen screen) {
    if (out->need_update_before_up && !out->cancel_attempt) {
        /* A quick tap may have only a DOWN. UP uses the previous UPDATE's pixel. */
        if (touch_frame(out, MT_INRANGE | MT_INCONTACT | MT_FLAG_UPDATE, p, screen))
            out->need_update_before_up = 0;
        else
            begin_cancel(out);
    }
    if (out->cancel_attempt) action = MT_CANCEL;
    UINT flags = MT_FLAG_UP | (action == MT_CANCEL ? MT_CANCELED : 0);
    if (touch_frame(out, flags, p, screen)) {
        out->cancel_attempt = out->need_update_before_up = out->retried_up = 0;
        mt_log(action == MT_CANCEL ? "TOUCH_CANCEL" : "TOUCH_UP",
               ((DWORD)(WORD)p.x << 16) | (WORD)p.y);
        return MT_EMIT_DELIVERED;
    }
    if (!out->cancel_attempt) {
        if (action == MT_UP && !expired_frame(out->error) && !out->retried_up)
            out->retried_up = 1;
        else
            begin_cancel(out);
    } else if (++out->cancel_attempt > 3) {
        /* A late update can time out after Windows has expired the contact.
           Suppress this press until a trusted lift. Keep future contacts on touch. */
        mt_log("TOUCH_CANCEL_UNCONFIRMED", out->error);
        out->cancel_attempt = out->need_update_before_up = out->retried_up = 0;
        return MT_EMIT_RELEASE_UNCONFIRMED;
    }
    return MT_EMIT_FAILED;
}

int mt_win_emit(void *context, MtAction action, MtPoint p, MtScreen screen) {
    MtOutput *out = context;
    DWORD xy = ((DWORD)(WORD)p.x << 16) | (WORD)p.y;
    if (out->inject) {
        if (action == MT_UP || action == MT_CANCEL) return end_touch(out, action, p, screen);
        UINT flags = MT_INRANGE | MT_INCONTACT | (action == MT_DOWN ? MT_FLAG_DOWN : MT_FLAG_UPDATE);
        if (touch_frame(out, flags, p, screen)) {
            out->need_update_before_up = action == MT_DOWN;
            if (action == MT_DOWN) {
                out->delivered_touch_down = 1;
                mt_log("TOUCH_DOWN", xy);
            }
            return MT_EMIT_DELIVERED;
        }
        if (action == MT_UPDATE && expired_frame(out->error)) begin_cancel(out);
        /* A rejected first DOWN can be delivered once by SendInput. Retain the
           native backend after a successful DOWN or an access failure. */
        if (action != MT_DOWN || out->delivered_touch_down ||
            !(mt_api_unavailable(out->error) || out->error == MT_ERROR_INVALID_PARAMETER ||
              out->error == MT_ERROR_NOT_READY)) return MT_EMIT_FAILED;
        mt_log("TOUCH_DOWN_UNAVAILABLE", out->error);
        mouse_backend(out, out->error);
    }
    if (!mouse_frame(out, action, p, screen)) return MT_EMIT_FAILED;
    if (action != MT_UPDATE)
        mt_log(action == MT_DOWN ? "MOUSE_DOWN" : action == MT_UP ? "MOUSE_UP" : "MOUSE_CANCEL", xy);
    return MT_EMIT_DELIVERED;
}
