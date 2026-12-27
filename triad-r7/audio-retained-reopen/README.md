# Stock 15035 post-GetDevice boundary

**Proved:** after a successful supplied `GetDevice` result, ordinary Builder
classifies the exact ID string, and an ordinary render-shaped ID selects
`IMMDevice::OpenPropertyStore(STGM_READWRITE = 2)`. **Unproved:** the real
MMDevAPI `GetDevice` implementation resolving that ID, the returned COM identity,
endpoint eligibility/ACTIVE state, and any stream initialization or playback.

The [runner](proof.py) executes the pinned stock ARMNT instructions in Unicorn.
The [evidence](evidence.json) contains exact instruction bytes, RVAs, import/export
metadata, source/DLL hashes, dependency versions, and observed control results.
All RVAs below are relative to the named DLL, whose preferred base is `0x10000000`.

From the workspace root:

```sh
/usr/bin/python3 -B mocha-uefi/triad-r7/audio-retained-reopen/proof.py --verify
```

`--check` runs the same assertions without comparing the receipt. No flags prints
fresh JSON. `--record` exclusively creates the receipt and refuses to overwrite
it. The installed Python `pefile`, `capstone`, and `unicorn` packages, existing
15035 ARM32 media, and existing host `wimlib-imagex` are required. The read-only
[pinned loader](../audio-host-decision/inputs.py) extracts DLL bytes to stdout;
the runner neither modifies the media nor writes out DLLs. It pins both that
loader and the earlier [retained-host probe](../audio-retained-host/probe.py).

| Stock evidence | Exact behavior |
| --- | --- |
| Builder `0x209e6` / `0x209f4` | Loads enumerator vtable offset `0x14` (slot 5, `GetDevice`); arguments are the unchanged ID and `&helper[+0x0c]`. |
| Builder `0x209f8` / `0x209fa` | Signed HRESULT comparison; negative result branches to `0x20c9c`. |
| Builder `0x20a00` → `0x2af88` | Calls a native import thunk using IAT RVA `0x69000`; its PE descriptor imports `MMDevAPI.DLL` ordinal 7. |
| MMDevAPI export ordinal 7 | Export RVA `0x25211` (Thumb bit), code RVA `0x25210`. |
| MMDevAPI `0x25216` / `0x25218` | `ldrh r3,[r0,#2]`; `sub.w r0,r3,#0x30`. Returns unsigned UTF-16 code unit `ID[1]` minus ASCII `0`, modulo 32 bits; no format/length/null validation. |
| Builder `0x20a04` / `0x20a06` | Stores the classifier result at helper offset `0x10`; **zero** selects the ordinary property-store branch. Any nonzero value, even `0xffffffff`, selects `0x20a22`. |
| Builder `0x20a0c` / `0x20a1e` | Uses returned device vtable offset `0x10` (slot 4, `OpenPropertyStore`), `r1 = 2`, `r2 = helper + 0x14`. |
| Builder `0x20a32` / `0x20a34` / `0x20a36` | Saves the property-store HRESULT in `r8`, compares signed against zero, and branches negative results to `0x20c9c`; nonnegative results reach `0x20a3a`. |

The local public [MMDevice API header](../../build/windows-avwifi-15035/check/sdk/usr/share/mingw-w64/include/mmdeviceapi.h)
confirms those COM slot layouts; [objbase.h](../../build/windows-avwifi-15035/check/sdk/usr/share/mingw-w64/include/objbase.h)
defines `STGM_READWRITE` as `0x00000002`. This classifier is not a render/capture
decoder: both ordinary `{0.0.0...}` render-shaped and `{0.0.1...}` capture-shaped
strings return zero. Even the invalid string `x0` returns zero. No test asserts
that real `GetDevice` accepts any of these fixture strings.

The eight classifier value controls cover ordinary render/capture shapes,
second characters `1`, `9`, `/`, U+0100, invalid prefix, and a one-character
string. A separate null input faults at the actual halfword load,
`0x25216`, with `UC_ERR_READ_UNMAPPED`. Every returning classifier control
checks the exact five executed instructions, unchanged input, balanced stack,
and preserved callee-saved registers.

The eight Builder controls cover successful render open; supplied lookup
`0x80070490`; supplied property-open `0x80070005`; positive HRESULT `1` from
each COM boundary; nonzero and negative classifier results; and an invalid
prefix whose second character is `0`. Positive HRESULT cases test the signed
branch only and do not assert that real COM methods return `S_FALSE`.

Builder starts at `0x209de` with a supplied local frame and helper, after the
earlier COM activation boundary. `GetDevice` and `OpenPropertyStore` are
explicit synthetic callbacks. The stock Builder indirect-call guard executes
unmodified. Only its ordinal-7 IAT entry is bound to an emulator bridge, which
runs the actual MMDevAPI classifier in a separate CPU because the DLL preferred
bases overlap. No classifier formula is substituted into the running code.
Stock code writes are rejected; calls, output members, guards, unchanged ID,
stack, instruction budget, and exact stop edges are checked. Execution stops
**before** the alternate helper (`0x20a22`), subsequent work (`0x20a3a`), or
failure cleanup (`0x20c9c`). Full helper return/cleanup is not demonstrated.

The true lookup remained outside this bounded proof. A short independent
inspection found MMDevAPI `DllGetClassObject` at `0x24f30` tail-calling
`0x15208`; that factory path reads module state at `0x48bf8` and a registered
class range, then follows cached/factory interface calls. IID literals and the
CLSID registration record alone did not establish a callable `GetDevice`
implementation with valid service/cache state. No registration, registry,
service, or identity model was invented to turn a fixture into a true lookup.
The older probe explicitly stubs `GetDevice` and stops success at `0x209fe`;
this proof extends the **conditional** native branch, not its lookup coverage.

The existing [inspector](inspect_stock.py) reproduces the narrow static views:

```sh
/usr/bin/python3 -B mocha-uefi/triad-r7/audio-retained-reopen/inspect_stock.py mm d:25210:10 d:24f30:14 d:15208:34
/usr/bin/python3 -B mocha-uefi/triad-r7/audio-retained-reopen/inspect_stock.py builder d:209de:5c d:2af88:c
```

Only regular host files in this directory are written. Shared source, devices,
boards, TF media, boot/trust/signing, network, VMs and audio streams are untouched.
