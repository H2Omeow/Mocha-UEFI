# Windows physical submit ranges and GK20A channel addresses

The [5 December Windows inventory](<../2026-12-05-passive-state-origin-gpu.json>) still shows one exact board node, Code 28, no selected driver and no allocated resources. This component answers a narrower question: given an **already mapped, driver-built** command buffer, which part belongs in one private GK20A queue entry? It cannot install or start a driver.

## Which address?

The public [DXGKARG_SUBMITCOMMAND contract](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/d3dkmddi/ns-d3dkmddi-_dxgkarg_submitcommand) describes the physical address of the **whole** buffer, plus byte offsets for this submission. Segment zero means contiguous system memory; a nonzero segment gives a segment physical address. Neither identifies a GK20A channel mapping. The legacy packet's DmaBufferVirtualAddress member is reserved. This code does not interpret a WDDM virtual-submit packet.

The [typed helper](<span.c>) compares the packet against a separate, trusted mapping of the entire backing: adapter, context, live mapping identity, segment, physical base and length. Only the verified **channel base** is used in the result. Given the byte interval [start, end), it returns channel_base + start and (end - start) / 4 words. A mismatched or missing mapping leaves the output unchanged. Equal numerical physical and GPU addresses would not by themselves establish a mapping.

| Example from the ARM replay | Result |
| --- | --- |
| Segment 2, physical base 0x18001000, 4096 bytes; mapped channel base 0x109000000; submit bytes [64, 96) | GPU address 0x109000040, 8 words. The private queue entry is 40 00 00 09 01 20 00 00 (little endian). |
| Same backing and offsets, new live mapping at 0x210000000 | GPU address 0x210000040, not the segment physical address plus 64. |
| No mapping, wrong context, or an old mapping identity | Rejected; neither the output span nor the private queue shadow or proposed cursor changes. |

The [caller contract](<span.h>) is deliberately restricted to unflagged, context-owned private commands. The driver must supply and retain a live mapping in the correct address space; synchronized lookup, lifetime management, content validation and DMA coherency are outside the helper. This is not the DxgkDdiSubmitCommand callback. It does not accept paging, present, context-switch or other special packets; the public API does permit such packets. It checks the complete mapped extent and uses the [existing stager's](<../gpu-gpfifo/gpfifo.h>) conservative low address range and 16-bit private word count. These are not universal WDDM or GK20A limits. No user buffer, private data pointer, physical address, channel address or device register is dereferenced through the packet.

The [mapping lifetime tracker](<../gpu-submit-lifetime/README.md>) addresses the interval after a successful range check. It holds the mapping across private staging and possible publication; a matching completion for the same attempt can retire one hold. It still requires an independent mapping and completion provider.

## Reproduction

Run from the Mocha project root, with the project's staged 17763 ARM headers and toolchain:

~~~sh
/usr/bin/python3 -B triad-r7/gpu-submit-span/check.py
~~~

The [checker](<check.py>) compiles the real WDK declarations for ARM32 with NTDDI 0x0a000003 and WDDM header view 0x300e. The public packet in that view is 80 bytes; the adapter/context lease and mapping records are private types. Two clean builds yield byte-identical objects and a no-entry, import-free test DLL. The [receipt](<receipt.json>) identifies the 52 kit inputs and compiled layout. The runner executes the compiled descriptor and the [fixture calling the original private queue stager](<fixture.c>) on the same 194 cases: 388 top-level ARM calls. It compares the whole output page for every call, including on error. The vectors cover partial submits, segment zero, address carry, last valid word, stale/cross-context records, nonordinary packets, invalid intervals, and full queues.

The [15063 kit comparison](<../gpu-rs2-kit/README.md>) checks the same legacy packet and flag declarations against the public ARM32 RS2 kit. The [15035 inbox comparison](<../gpu-inbox-scope/README.md>) instead observes static callback tables in actual 15035 fallback drivers. Neither test observes which submit callback an adapter would use. The helper does not select a node or engine from packet metadata.

No Windows instance, mapping provider, real channel, submit callback, shader, fence or hardware ran. Public header compatibility is not proof that 15035 selected this DDI for a target adapter. The next hardware prerequisite is a board-bound display driver that can manage power, memory and a real GPU address space; the acceptance test remains a [draw and pixel readback attributed to that adapter](<../gpu-identity/README.md>).
