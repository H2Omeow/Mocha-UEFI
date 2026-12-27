# MochaTouch for ARMNT WinPE

[MochaTouch.exe](stage/MochaTouch.exe) runs once per interactive Windows session. It reads the built-in digitizer through the EFI runtime variable and injects one Windows touch contact. Windows handles normal touch-to-mouse promotion for legacy controls. The process uses a hidden window to receive display and shutdown notifications while the desktop keeps foreground focus.

## Launch

Stage the executable at \Windows\System32\MochaTouch.exe in the coordinating RAM image. Launch it from that image's interactive desktop startup. For a hardware run in cmd.exe use

~~~bat
start "" "%SystemRoot%\System32\MochaTouch.exe"
~~~

For a QEMU run with the firmware fixture deliberately enabled, use

~~~bat
start "" "%SystemRoot%\System32\MochaTouch.exe" --allow-qemu-fixture
~~~

The switch permits source 127 through the same firmware read and validation path. Hardware sources 1 and 2 are enabled by default. An unknown argument exits with status 2. The per-session mutex prevents two readers from injecting the same press.

The process requests SeSystemEnvironmentPrivilege on its own token, checks for ERROR_NOT_ALL_ASSIGNED after AdjustTokenPrivileges, and restores the previous state at exit. A token without that privilege exits with status 3. The staged application is unsigned. Execution and input delivery are subject to the image's existing code-integrity and interactive-desktop policies. [GetFirmwareEnvironmentVariableW](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-getfirmwareenvironmentvariablew) · [AdjustTokenPrivileges](https://learn.microsoft.com/en-us/windows/win32/api/securitybaseapi/nf-securitybaseapi-adjusttokenprivileges)

## Input and recovery

- Each poll requests exactly 24 bytes of MochaTouchState from vendor GUID {885735A1-B302-48D0-8920-4D4F43485450}. The decoder checks MTCH, version 1, length, source, ready and tip flags, inclusive bounds and zero reserved bits. It decodes little-endian fields explicitly.
- Acquisition polls at most once per 20 ms, including while an identified controller is waiting for its first finger. A not-ready report or an ambiguous firmware read error keeps that interval. A missing variable, unsupported firmware API, denied access or malformed report selects a 500 ms interval. A read failure releases an active contact at its last confirmed pixel. After losing a held contact, the companion waits for a trusted lift before allowing another press.
- A fresh sequence can move or lift the contact. The reader handles 32-bit wrap, rejects older sequences and conflicting contents at the same sequence. Repeated samples cannot generate a second DOWN. A held touch receives stationary UPDATEs every 60 ms to support press-and-hold.
- Firmware coordinates are already in portrait axes. Zero maps to the virtual desktop origin. Each inclusive maximum maps to the last physical pixel on its axis. The companion requests per-monitor DPI awareness before creating its window. Windows cancels touch on WM_DISPLAYCHANGE, and the companion releases any fallback mouse button on that event. [The virtual screen](https://learn.microsoft.com/en-us/windows/win32/gdi/the-virtual-screen)
- A quick tap receives an UPDATE at the DOWN point before UP. A lift always uses the last successful pixel. A transient ERROR_NOT_READY retries the same Windows frame at most twice with a 1 ms delay. [InjectTouchInput](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-injecttouchinput)
- When an active UPDATE times out or Windows rejects its state with ERROR_INVALID_PARAMETER, the reader attempts CANCELED|UP at the last confirmed pixel. It also uses this terminal cancellation if the preparatory UPDATE for a quick lift fails. After three unsuccessful recovery frames, it logs an unconfirmed release and waits for a trusted lift. Future presses continue through the native touch API.
- Each touch frame uses contact ID 0, a nonempty contact rectangle clipped to the desktop, orientation 90 and pressure 512. [Microsoft single-contact sample](https://github.com/microsoft/Windows-classic-samples/blob/main/Samples/InjectTouchPointerInput/cpp/InjectTouch.cpp)
- Missing or unsupported touch APIs select the logged SendInput mouse backend. If Windows initializes touch but rejects the very first DOWN with ERROR_INVALID_PARAMETER, an unsupported-API error, or ERROR_NOT_READY after the bounded retries, the companion sends that press once through SendInput. It maps physical pixels onto the absolute virtual desktop and holds one left button across drags. After Windows accepts a touch DOWN, the session uses touch for subsequent contacts. An access-denied error ends or suppresses delivery through the rejected API. [MOUSEINPUT](https://learn.microsoft.com/en-us/windows/win32/api/winuser/ns-winuser-mouseinput)

## Guest evidence

Diagnostics go to OutputDebugStringA and to %TEMP%\mocha-touch.log when TEMP resolves to an X: RAM-disk path. Each process run starts a new file capped at 64 KiB. A second instance leaves the running instance's log alone.

| Event | Interpretation |
| --- | --- |
| SYSTEM_ENV_PRIVILEGE_ENABLED | The existing process token granted the read privilege. |
| PRIVILEGE_UNAVAILABLE | Hex Win32 error. 0x514 means the privilege was not assigned. |
| BACKEND_TOUCH_INJECTION / BACKEND_SENDINPUT_MOUSE_FALLBACK | The selected backend. The fallback value gives its reason. |
| SOURCE_RMI4 / SOURCE_MAXTOUCH / SOURCE_QEMU_FIXTURE | Accepted source and its first or recovered sequence. |
| TOUCH_DOWN / TOUCH_UP / TOUCH_CANCEL | A successful Windows touch delivery. The high and low 16 bits hold signed screen X and Y. |
| MOUSE_DOWN / MOUSE_UP / MOUSE_CANCEL | A successful fallback mouse delivery. |
| FIRMWARE_READ_ERROR / REPORT_REJECTED | Win32 read error or [decoder result](contact.h). Repeated identical read errors are coalesced. |
| TOUCH_REJECTED_FLAGS / TOUCH_REJECTED_XY / TOUCH_API_ERROR | Windows rejected this touch frame. The events record its full flags, signed physical pixel and Win32 error. |
| TOUCH_DOWN_UNAVAILABLE | The first DOWN failed. Its Win32 error precedes selection of the mouse backend. |
| TOUCH_CANCEL_RECOVERY / TOUCH_CANCEL_UNCONFIRMED | The first value gives the error that initiated terminal recovery. The second records the last error when all three recovery attempts failed. Only TOUCH_CANCEL records a confirmed cancellation. |
| INPUT_DELIVERY_ERROR | Hex Win32 delivery error. A zero return from SendInput with error 0 can also reflect UIPI. |

For an end-to-end check, tap a legacy Win32 button, observe its normal action, and correlate the DOWN/UP with the source and backend in the log. The source distinguishes QEMU timing/geometry checks from physical-controller verification. The [export audit](stage/imports.json) records static and optional symbols against the available base ARMNT DLLs. In the 1809 witness, user32 exports both touch APIs and the preferred DPI APIs. Advapi32 exports all three token APIs. The older optional Shcore path is unnecessary on this witness.

## Rebuild and test

From this directory use

~~~sh
python3 -B test.py
python3 -B build.py
~~~

[The build](build.py) uses the workspace's local Clang 18 and lld-link, a read-only PE parser, ARMNT witness exports and the existing freestanding memory/string helpers. It stages a PE32 Thumb-2 GUI executable with ASLR and NX. To use another legitimate ARMNT System32 witness, pass --system32 PATH. Optional DLLs for an extended export audit can be supplied with --extra-witness PATH. The build writes beneath this directory. [Executable checksum](stage/SHA256SUMS)

[The host tests](test.py) run the production decoder and contact handling with undefined-behavior checks, then call the real companion entry point using Windows API doubles. They exercise privilege grant/restore and absence, polling limits, an 80 ms first tap after transient firmware errors, hardware and fixture samples, sequence wrap, duplicate and conflicting frames, negative desktop origins, absolute pixel mapping, lift, read and output errors, shutdown, transient injection retries and fallback selection. Timeout tests check confirmed cancellation, exhausted terminal recovery and the next native press after a trusted lift. The production ARM compiler checks the key structure sizes at build time. Microsoft’s RS5 Hostx64-to-ARM compiler also checked the documented touch and mouse API signatures against SDK 10.0.17763.0. Its compiled definitions and the production Clang 18 declarations agreed on all 53 checked sizes, field offsets and constants. POINTER_TOUCH_INFO is 136 bytes and INPUT is 28 bytes. [ABI test](verify_sdk_abi.py) · [Checked values](tests/rs5-armnt-abi.json) · [Windows 1809 EWDK](https://download.microsoft.com/download/9/F/9/9F9F709B-C0E6-4B89-90C2-CDE3059C61CF/EWDK_rs5_release_svc_prod2_17763_190129-1747.iso)

To reproduce the ABI check with the local RS5 compiler and Wine, run `python3 -B verify_sdk_abi.py --um PATH --ucrt PATH`. Supply the user-mode and UCRT include directories from SDK 10.0.17763.0.
