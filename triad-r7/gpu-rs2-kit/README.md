# Mocha: public RS2 ARM32 display kit evidence

The [legacy WDK release table](https://learn.microsoft.com/en-us/windows-hardware/drivers/legacy-wdk-downloads) identifies Windows 10 1703 (RS2), **15063.0**. Its [EWDK link](https://go.microsoft.com/fwlink/p/?LinkID=846038) resolves to Microsoft's [EnterpriseWDK_rs2_release_15063_20170317-1834.zip](https://download.microsoft.com/download/0/7/1/0716C68A-DE38-40FF-A375-D13E32153878/EnterpriseWDK_rs2_release_15063_20170317-1834.zip). These results concern that ZIP only. No matching 15035 release was identified in the table, or 15035/15063 kit retained in the scoped workspace inventory. An OS image is not a WDK.

## Payload identities

All paths below are relative to the ZIP's `Program Files/Windows Kits/10/`. The five SHA-256 values were computed from the actual uncompressed payloads, in memory; they are observed hashes, not a Microsoft-published digest or an Authenticode verification. ZIP CRC-32 and lengths independently matched the directory and local headers.

| Member | Bytes | CRC-32 | SHA-256 |
| --- | ---: | --- | --- |
| `Lib/10.0.15063.0/km/arm/displib.lib` | 605480 | d0bbba50 | 74b85cc61a0d9222095d4698fa3cea7c2ba1dbb733120ae49986097c07c84551 |
| `Include/10.0.15063.0/km/dispmprt.h` | 101657 | 6c510b6a | 036607d289f946eecad51f27f25cf63ecfcb5bc56dfd2b278e955a32dc05cdd8 |
| `Include/10.0.15063.0/shared/d3dkmddi.h` | 315954 | 50c0106e | 4c5af2875caf205b5ae5b31997d8a5edac53d8ceaa0f4552f2a82217b2bb0968 |
| `Include/10.0.15063.0/shared/d3dkmdt.h` | 88113 | 7ddf128f | 26af267e577a2ea3d229674292691dd3913dd4d898393f7a915f4d5eb449375e |
| `Include/10.0.15063.0/shared/d3dukmdt.h` | 67430 | 3a07405c | 6605122156e4ca73c9a45665aee2d1d9d4c068a71a3a7248724f9796c5db99e4 |

The ordinary library objects are `libsup.obj` and `displib.obj`, both machine 0x01c4 (IMAGE_FILE_MACHINE_ARMNT), not ARM64. Both API names are defined external symbols (storage class 2) in executable code sections in `displib.obj`: `DxgkInitialize` in section 118 and `DxgkInitializeDisplayOnlyDriver` in section 120, both named `.text$mn`. The public declarations are in the RS2 `dispmprt.h` at lines 2231 and 2240 respectively. No instructions were disassembled.

## Submit contract at 0x300e

For the legacy, non-virtual `DXGKARG_SUBMITCOMMAND`, compare RS2 `d3dkmddi.h` lines 3108-3144 with [the local RS5 declaration](../../.deps/wdk-rs5/Include/10.0.17763.0/shared/d3dkmddi.h#L3305). Compare `DXGK_SUBMITCOMMANDFLAGS` at RS2 lines 3073-3104 with [the local RS5 flags](../../.deps/wdk-rs5/Include/10.0.17763.0/shared/d3dkmddi.h#L3270). The declaration tokens, including their gates, match for these two types. RS2 `d3dukmdt.h` identifies WIN7=0x2005, WIN8=0x300e, WDDM2_0=0x5023 and WDDM2_2=0x700a.

- At the selected WIN8/WDDM 1.2 interface, both kits include `DmaBufferPhysicalAddress`, the separate `DmaBufferVirtualAddress` (WIN7 gate), and `NodeOrdinal` (WIN8 gate). `EngineOrdinal` is already part of the ungated declaration. Field presence does not specify usable GPU addresses or how to submit work on this hardware.
- The flag word has bits 0-6 named Paging, Present, RedirectedPresent, NullRendering, Flip, FlipWithNoWait, ContextSwitch; bits 7-31 are reserved. Resubmission (WDDM2_0) and VirtualMachineData (WDDM2_2) are absent at 0x300e. This is not the distinct virtual-submit contract.
- This is a public source-declaration comparison, not a compiled ABI, loader, hardware, or signed-driver test. It does not establish the exact 15035 runtime contract or fix the physical GPU's Code 28. No build, load, device, or media operation was performed.

## Reproduce

With Python 3.8+ and HTTPS access to the Microsoft host, from the workspace root:

~~~sh
python3 -B mocha-uefi/triad-r7/gpu-rs2-kit/verify.py --fetch --compare-rs5
~~~

[The verifier](verify.py) is opt-in: without `--fetch` it makes no network request. Exact recorded ranges cover only five ZIP local headers plus their compressed payloads (280,780 HTTP body bytes in one successful run). It uses normal certificate/hostname verification and accepts only a matching `206 Partial Content`, range, total object length, content length and identity encoding. On a redirect, full-body response, short read, or digest mismatch it stops; there is no full-download fallback. It neither extracts members to disk nor executes them. Omit `--compare-rs5` if the local comparison header is unavailable.

For independent directory verification: the last 22 bytes, range `2055050562-2055050583` of 2,055,050,584 bytes, yield the ZIP end record (26,527 entries). The 3,632,164-byte directory is range `2051418398-2055050561`, inclusive, SHA-256 `b939f113569d545aa8637b9a8fcdb36d8b153a50c838ad224552e3cd7e8ca66c`. Require matching 206 responses before reading bodies. Directory listings identify members, not their hashes or COFF definitions; those require the narrow payload reads above.
