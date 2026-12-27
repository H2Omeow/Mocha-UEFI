# What the 5 December Mocha RAM image can test

The [tablet inventory](<../2026-12-05-passive-state-origin-gpu.json>) found one present `ACPI\MOCH0016` node: Code 28, not started, no selected INF and no allocated resources. That is a board observation. The [image comparison](<field_compare.json>) below is a host readback of the image named in the [boot receipt](<../2026-12-05-passive-state-origin-boot.json>), not a live driver or draw test.

| Question | Result |
| --- | --- |
| Is the inbox graphics kernel stack identical for the inspected components? | Five files match the stock ARM32 Enterprise 15035 index byte for byte: both root fallback INFs, their BasicDisplay and BasicRender miniports, and the graphics kernel. The separate desktop Display-class INF is absent by name throughout the field WIM. Neither root INF is a model for the Mocha ACPI ID. |
| What do the fallback drivers offer? | BasicDisplay prepares a 168-byte display-only callback table with `PresentDisplayOnly`; it has no submit slot. BasicRender prepares a 516-byte table with separate legacy and virtual submit callbacks. Both set `Version=0x700a`. These are static initialization tables: not proof of registration, dispatch, adapter capabilities, GPU power, or hardware rendering. |
| Can the current pixel test run from the staged field files? | No. DXGI, D3D11 and the shader compiler needed by this test are all absent by filename in the field WIM (15,347 paths). The desktop control (58,585 paths) has all three System32 providers and their required local ARMNT exports. This is a separate issue from the missing board driver. |

The [test source](<../../cpu-gpu-check/display.c#L72>) loads DXGI to obtain `CreateDXGIFactory1`; its [draw routine](<../../cpu-gpu-check/display.c#L12>) looks up `D3D11CreateDevice` and `D3DCompile`. The compiler is a requirement of **this test**, not a prerequisite for Windows to recognize the GK20A. Adding three libraries alone would neither bind the board nor establish a complete or working user-mode graphics stack.

## Reproduce

From the Mocha project root:

```sh
/usr/bin/python3 -B triad-r7/gpu-inbox-scope/check.py
/usr/bin/python3 -B triad-r7/gpu-inbox-scope/field_compare.py --verify
```

The [desktop checker](<check.py>) inspects index 1 of the stock 15035 desktop WIM and checks public ARM32 callback offsets against WDK 17763. The [field checker](<field_compare.py>) pins the photographed session, transport receipt, entire RAM image, packaged WIM and desktop control, then compares the actual file bytes. Two separate reads of the packaged WIM produced comparison SHA-256 `5cfc840f293f93b7dfff5c673e6a8623040723a34137dd99ef3b46ab5de1f0ea`. Neither check runs a Windows component or modifies a field image.

The [nearby Microsoft 15063 WDK comparison](<../gpu-rs2-kit/README.md>) verifies an ARM32 display support library, not a Tegra driver or an exact 15035 kit. Its legacy submit packet and flag declarations agree with 17763 at the `0x300e` header setting used in the [private span test](<../gpu-submit-span/README.md>). That header setting is not the `0x700a` initialization value seen in the fallback drivers and does not establish which submission model Mocha would use.

## Next board evidence

A matching trusted ARM32 board/display driver must start the exact Mocha node and obtain resources, with the board power, clock and reset dependencies accounted for. A compatible user-mode driver and an independent RAM environment with working draw providers are needed for the pixel check. Only a [draw and pixel readback attributed to that same board adapter](<../gpu-identity/README.md>) count. A visible desktop, fallback driver, or software draw does not. Running the same field menu again will not supply either missing prerequisite.
