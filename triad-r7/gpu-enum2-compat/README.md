# EnumAdapters2: take one board-bound display candidate

The measured Windows ARM32 build 15035 exports `D3DKMTEnumAdapters2` but not `D3DKMTEnumAdapters3`. The pinned Switch KMT backend requests Enum3's include-compute filter. [This helper](<selector.c>) covers a narrower case: take a display-source adapter whose full LUID is **already bound to the board**. Enum2 has no equivalent filter here. The helper does not establish compute-only visibility, port the backend, start a driver, or demonstrate a usable GPU.

## Call and ownership

Supply the synchronous Enum2 and CloseAdapter thunks, a current successful [GPU identity witness](<../gpu-identity/binding.h>), and an aligned, initially zero handle slot. Pass the witness's LUID, not a logged value, enumeration result, adapter index, vendor ID or hardcoded board number. The helper compares both halves. This is a same-process, same-session snapshot, not a hardware identifier; a caller attributing later work must recheck identity as in the [existing board binding](<../gpu-identity/README.md>).

- Count with a null array; require exact status zero and a count of 1 through 16. Zero means no match. Sixteen is our work bound, **not** an Enum2 API maximum.
- Fill once with a fresh, zeroed array of that capacity. Both statuses must be exactly zero. No retry, no previous buffer and no use of failed-call outputs. A changed returned count or rewritten pointer refuses selection. An unchanged count is not a lock against topology changes.
- On a stable batch, require nonzero handles and LUIDs, no duplicate handle or LUID anywhere, and exactly one full LUID match. That row must report at least one display source. The move-regions flag is not an identity or capability test. A reported source is not evidence of an attached monitor, drawing or compute support.
- On a successful fill, attempt one close per distinct nonzero handle in the **reported prefix of the supplied buffer**, bounded by capacity. Ignore a stale tail or replacement pointer. On success only the candidate is exempt: it stays open and transfers to the caller after all other closes succeed. The caller owns its one subsequent close.
- If a close fails, attempt the remaining distinct handles and roll back any withheld candidate. Return `MOCHA_ENUM2_CLOSE_FAILED` with no transfer; do not retry an uncertain close. This reports uncertain disposition, not proof that all resources were released. A helper cannot account for unreported handles or a provider writing beyond its advertised capacity.

With a valid initially empty slot, only `MOCHA_ENUM2_TAKEN` sets it; all refusals leave it zero. An already occupied slot is rejected untouched, without any callback. The [public declaration and results](<selector.h>) use the actual WDK callback types. The [held thunk header](<../../.deps/wdk-rs5/Include/10.0.17763.0/km/d3dkmthk.h#L2018-L2036>) supplies the 20-byte row and 8-byte ARM32 Enum2 request; the close request is 4 bytes. The compilation checks the field offsets as well as sizes.

## Reproduce offline

From the Mocha project root:

~~~sh
/usr/bin/python3 -B triad-r7/gpu-enum2-compat/verify.py --verify
~~~

The [verifier](<verify.py>) uses the already-held clang/LLD 18, WDK 10.0.17763.0 headers and distro Python with pefile and Unicorn. The test build selects the Win8 thunk declaration (graphics DDI 0x300e) and RS2 NTDDI. The trimmed kit needs a forward declaration for an unrelated palette pointer; none of the enum, row, LUID or close declarations are recreated. The verifier links two import-free ARMNT PE32 test DLLs with no entry point in a temporary directory and compares their bytes. It does not run Windows, load GDI32, start a VM, access a device or network, change trust, or package a binary.

Two 2,560-byte images matched: SHA-256 `a11a6af1847798525dbed9a9cdb236b8a7cb67cf18b8a5686335d774530e2464`. [CPU replay](<replay.py>) with Unicorn 2.1.4 passed **205 cases: 146 caller-owned live handles and 59 refusals**, with 390 modeled enumeration calls and 1,457 helper close attempts. Coverage includes all candidate positions at capacities 1 through 16, signed/high-only/low-only LUIDs, both kinds of duplicate, missing sources, poisoned old rows and tails, clobbered counts/pointers, failed and informational statuses, and close failures that either consume or retain the token. The mock checks every close against issued, still-live tokens and checks the output remains unpublished during cleanup. These results exercise the compiled selector and modeled contract, not the behavior of live 15035 callbacks.
