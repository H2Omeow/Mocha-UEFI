# Stock ARMNT 15035: which GetDevice, and what does it look up?

For one ordinary render ID and a session-zero process fixture, the public
**IMMDeviceEnumerator::GetDevice** is the Thumb function at MMDevAPI RVA
**0x181b0**. Its first endpoint-specific external lookup on this route is
**RegOpenKeyExW** at **0x1cc42**, not a search of a supplied endpoint list.
Stock instructions produce the GUID-specific key name and consume the supplied
registry result. This does not establish that the key or endpoint exists.

## Reproduce

From the workspace root, using the existing Python packages and WIM tools:

~~~sh
/usr/bin/python3 -B mocha-uefi/triad-r7/audio-enumerator-lookup/proof.py --verify
~~~

The [runner](proof.py) hashes the WIM and uses the read-only
[loader](../audio-host-decision/inputs.py) to extract the two DLLs from image 1
to stdout. It does not mount the WIM or write out the DLLs. The
[receipt](evidence.json) contains the source, image and DLL hashes; exact key
code/data bytes; import module and IAT identities; runtime versions; ordered
landmarks; and an executed-instruction digest for each control. No flags emits
fresh JSON; `--record` creates the receipt exclusively. No Windows services,
hives, devices, VMs or boards are opened. No package, trust, boot or network
changes are made.

## Why slot 5 is this code

The [SDK header](../../build/windows-avwifi-15035/check/sdk/usr/share/mingw-w64/include/mmdeviceapi.h#L620)
names slot 0 QueryInterface and slot 5 GetDevice. All addresses here are MMDevAPI
RVAs; odd function pointers carry the Thumb bit. The distinction between the
registered creator and the factory's singleton path matters:

| Selection | Evidence in pinned stock image |
| --- | --- |
| Class registration | `0x464f4` points to `0x48568`. That record has CLSID_MMDeviceEnumerator at `0x3094`, factory builder `0xdc91` at +8 and object creator `0x33301` at +12. The lookup loop compares all four CLSID words; `0x152da` loads +8/+12 and `0x152f4` invokes the builder with the creator pointer. |
| Registered object creator | `0x33300 -> 0x33328` allocates 0x108 bytes; `0x325c0 -> 0x18cd8` constructs the base and `0x325de` installs primary table `0x1cf4`. Slot 0 is `0x34291`, slot 5 is `0x181b1`. |
| Factory singleton | The factory builder stores the creator at factory+0x24 and installs table `0x10c4`. Its actual slot 3 CreateInstance is `0x15401`. The uncached path at `0x15448` calls `0xda84`, whose 0x108-byte allocation uses constructor `0x15550`. The store at `0x15562` installs primary table `0x1058`. Slot 0 is `0x155f1`; slot 5 is **also** `0x181b1`. The factory caches an IUnknown in +0x2c and queries it for the requested IID; its `0x154b6` fast path uses the same map directly. |
| Interface identity | Both slot-0 entries load `0x1c54` and tail-call `0xf8ec`. The first record is `[&IID_IMMDeviceEnumerator at 0x32e8, offset 0, simple 1]`. The checker executes the matching 16-byte comparison, refcount increment 2 to 3, and S_OK return of the original pointer on both tables. It then reads slot 5 **from the returned interface**. |

The class/factory wiring is static evidence. Both constructor-to-table stores,
both public QI routes, and the lookup calls are executed. The creator runs only
through the table stores; the harness starts a separate held-object QI call with
a supplied reference count, without running the rest of COM activation or
claiming a live registered instance. The earlier [Builder proof](../audio-retained-reopen/README.md)
showed the caller selecting slot 5 but supplied its result. This check does
not stub either enumerator's GetDevice, its QI, or its primary vtable.

## Native lookup and controls

All four runs pass the same `{0.0.0.00000000}.{12345678-89ab-4cde-8123-456789abcdef}`.
The public method clears its output, calls parser `0x17b48`, and receives
S_OK, four zero fields, and a pointer to the braced GUID at UTF-16 index 17.
The process/session imports are supplied with successful session 0. On this
path the method constructs a second enumerator with primary table `0x1354`,
queries it for the same public IID, and dispatches its slot 5 at `0x184f0`.
That method (`0x1cb20`) receives the **GUID suffix**, not the full ID.

At `0x1cc42` the normal import is `api-ms-win-core-registry-l1-1-0.dll!RegOpenKeyExW`
(IAT `0x4d160`). Observed arguments are HKLM (`0x80000002`), options 0,
and access mask `0x20119`. The initial relative key is:

~~~text
SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render\{12345678-89ab-4cde-8123-456789abcdef}
~~~

| Supplied registry result | Executed public behavior |
| --- | --- |
| Render `ERROR_FILE_NOT_FOUND` (2), Capture 2; both public tables | Native code retries the same GUID under Capture, then returns `0x80070490` with null output. |
| Render `ERROR_ACCESS_DENIED` (5); singleton table | No Capture retry. Public return is `0x80070005`, with null output. |
| Render `ERROR_SUCCESS` (0); singleton table | Takes the success edge to `0x1cc54`. Stops **before** allocating a device. Public output is still null; no public success HRESULT or COM identity is claimed. |

The DLL code and the CRT's wcslen, wcsncmp, memcmp and memset run in Unicorn.
The host supplies heap storage, no-op critical-section calls, PID/session,
ordinary eight-zero wcstoul conversion, and a checked fixed-format CRT
_vsnwprintf for the three UTF-16 prefix components. **The format, components,
order, suffix pointer, suffix copy, final path and registry arguments all come
from stock MMDevAPI.** Registry calls are recorded fixtures returning only the
statuses above. No alternative session route, real cache membership, actual
registry ACL/content, returned device, ACTIVE state, property store, or audio
stream/playback is demonstrated.

For an independent static view using the [existing inspector](../audio-retained-reopen/inspect_stock.py):

~~~sh
/usr/bin/python3 -B mocha-uefi/triad-r7/audio-retained-reopen/inspect_stock.py mm w:48568:4 d:325d8:14 w:1cf4:8 d:1555a:18 w:1058:8 d:34290:14 d:155f0:14 w:1c54:3
/usr/bin/python3 -B mocha-uefi/triad-r7/audio-retained-reopen/inspect_stock.py mm d:18212:40 d:184de:18 w:1354:8 d:1cc2e:26 i:4d160
~~~
