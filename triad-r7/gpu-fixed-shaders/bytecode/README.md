# Offline Shader Model 4 bytecode

[shaders.h](shaders.h) defines two four-byte-aligned C11 arrays, `_Alignas(4) static const unsigned char MochaVS[]` and `MochaPS[]`. Use each array as the corresponding D3D11 shader-creation buffer and `sizeof(MochaVS)` / `sizeof(MochaPS)` as its byte count. Neither a shader compiler nor the raw CSO files are needed at runtime.

| Stage | Raw compiler output | Bytes | SHA-256 |
|---|---|---:|---|
| `vs_4_0` | [MochaVS.cso](MochaVS.cso) | 700 | `04527a84d54fa9068f3341226a33e38a32f0a8969bbf554480a5dc22434635f8` |
| `ps_4_0` | [MochaPS.cso](MochaPS.cso) | 400 | `1f0c0be69313252646890276ec23cef98409918c4a1e8598b79182f5a2597234` |

## Reproduce

From this directory:

~~~sh
python3 -B generate.py          # recompile; compare five files, never overwrite them
python3 -B verify.py            # independent parser + narrow interpreter, no compiler
python3 -B test_verify.py -v    # negative controls in memory, no compiler
~~~

Use `python3 -B generate.py --write` only to intentionally replace the two CSOs, two listings, and header. [generate.py](generate.py) extracts the exact ASCII C literals from [the frozen display probe](../../../cpu-gpu-check/display.c#L8), refuses escapes, duplicate declarations, or digest changes, and excludes quotes, terminating NUL and newline. The VS is 87 bytes (SHA-256 `8ea1f76d004c5fc4e2efe18f5e366be177bc870b549aa656e3fc420dac2ddc76`); the PS is 51 bytes (SHA-256 `7ebbc65db3d9147a846cd13a2420790e3a5ae799a5e0de8e14b4124212870777`). The compiler receives source bytes and size, NULL source name/macros/include handler, entry point `main`, stage profile and both flag words zero, matching the original calls. A diagnostic-output pointer does not affect the source or flags. The generator compiles each shader in **two fresh processes**, requires identical bytes, asks the public disassembler to read each blob, then derives the header from those raw bytes.

### Host requirements

Reproduction here used native x86-64 Linux, Python 3.12, GCC 13.3.0, and an already installed Steam Linux Runtime 3.0 (sniper) library set. No Wine process, Windows guest, D3D device, network, downloaded package or guest image was used. [host_compile.c](host_compile.c) calls only vkd3d-utils' public `D3DCompile` and `D3DDisassemble` with the x86-64 Microsoft calling convention. Loading the core library satisfies a link dependency; the adapter never calls a device API. It receives source or DXBC via stdin and emits the result on stdout. Temporary build files are confined to this directory and removed on exit.

The shader library reports `vkd3d-shader 2.1 (Debian 2.1+ds-1~steamrt3.1+bsrt3.1)`. The original library directory was:

~~~text
$HOME/.local/share/Steam/steamapps/common/SteamLinuxRuntime_sniper/sniper_platform_3.0.20261021.266025/files/lib/x86_64-linux-gnu
~~~

The generator discovers installed sniper builds at that standard Steam location, or accepts `--lib-dir DIRECTORY` / `VKD3D_LIBDIR`. All three native files must match the SHA-256 values pinned in [generate.py](generate.py). No headers, SDK install or running Steam client are required. If the exact compiler set is absent, regeneration stops instead of pretending another compiler is byte-identical. The compiler-free checks still run with Python alone.

## Evidence and limits

- [Vertex disassembly](MochaVS.asm): `dcl_input_sgv v0.x, vertex_id` and position output; two `ieq`/`movc` pairs select integer X/Y, `itof` converts them, Z/W are set to 0/1, then the four lanes are written to `o0`.
- [Pixel disassembly](MochaPS.asm): `dcl_output o0.xyzw`, one immediate RGBA move of (1, 0, 0, 1), then return.
- [verify.py](verify.py) does not consume either listing or call the compiler. It checks DXBC chunk bounds, nonoverlap, ISGN/OSGN element names, types and masks, SHDR stage/model, lengths, declarations and register operands. It evaluates the narrow instruction subset directly from little-endian tokens. VS IDs 0, 1 and 2 must produce (-1,1,0,1), (3,1,0,1) and (-1,-3,0,1); IDs 3 and UINT_MAX must produce the default position. The PS must have no inputs and write exactly opaque red to target 0. Finally the verifier compares the actual header bytes with the CSOs and their pinned digests.
- [test_verify.py](test_verify.py) bypasses the hash checks and changes a stage token, signature name, VS selection immediate, and PS color separately. All four must fail the corresponding semantic/structural check even with unchanged blob sizes.

This verifies the offline artifacts, not shader creation or pixels on any driver or device. It is not a general DXBC validator.
