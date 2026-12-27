#!/usr/bin/env python3
"""Build and audit the interactive ARMNT WinPE touch companion."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
DESKTOP = ROOT.parent / "desktop"
BUILD = ROOT / ".build"
STAGE = ROOT / "stage"
PE = runpy.run_path(str(DESKTOP / "build.py"))["PE"]

STATIC = {
    "kernel32": "CloseHandle CreateFileW CreateMutexW ExitProcess FreeLibrary GetCommandLineW "
                "GetCurrentProcess GetFirmwareEnvironmentVariableW GetLastError GetModuleHandleW "
                "GetProcAddress GetTempPathW GetTickCount LoadLibraryExW OutputDebugStringA "
                "SetFilePointer SetLastError Sleep WriteFile",
    "user32": "CreateWindowExW DefWindowProcW DestroyWindow DispatchMessageW GetMessageW "
              "GetSystemMetrics IsWindow KillTimer PostQuitMessage RegisterClassW SendInput SetTimer",
}
DYNAMIC = {
    "user32": "InitializeTouchInjection InjectTouchInput SetProcessDpiAwarenessContext "
              "SetThreadDpiAwarenessContext SetProcessDPIAware IsProcessDPIAware",
    "advapi32": "OpenProcessToken LookupPrivilegeValueW AdjustTokenPrivileges",
    "shcore": "SetProcessDpiAwareness GetProcessDpiAwareness",
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def publish(name, data):
    destination = STAGE / name
    if destination.is_file() and destination.read_bytes() == data:
        return
    # A coordinating image builder may read this file while we rebuild it.
    with tempfile.NamedTemporaryFile(dir=STAGE, delete=False) as temporary:
        temporary.write(data)
        path = Path(temporary.name)
    path.chmod(0o644)
    path.replace(destination)


def run(*args):
    subprocess.run(list(map(str, args)), check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clang", type=Path, default=DESKTOP / ".build/tools/usr/bin/clang-18")
    parser.add_argument("--link", type=Path, default=DESKTOP / ".build/tools/usr/lib/llvm-18/bin/lld-link")
    parser.add_argument("--system32", type=Path, default=DESKTOP / ".build/witness")
    parser.add_argument("--extra-witness", type=Path, default=BUILD / "witness")
    args = parser.parse_args()
    BUILD.mkdir(exist_ok=True)
    STAGE.mkdir(exist_ok=True)
    witness = {}
    exports = {}
    for dll in sorted(STATIC.keys() | DYNAMIC.keys()):
        name = dll + ".dll"
        path = next((directory / name for directory in (args.system32, args.extra_witness)
                     if (directory / name).is_file()), None)
        if path is None and dll in STATIC:
            raise SystemExit(f"Missing required ARMNT witness {name}")
        if path is not None:
            pe = PE(path)
            if pe.machine != 0x1c4:
                raise SystemExit(f"{path} must be ARMNT")
            witness[name] = sha(path)
            exports[dll] = pe.exports()

    objects = []
    libraries = []
    for dll, approved in STATIC.items():
        names = sorted(approved.split())
        missing = set(names) - exports[dll]
        if missing:
            raise SystemExit(f"{dll} missing static exports {sorted(missing)}")
        definition = BUILD / (dll + ".def")
        definition.write_text(f"LIBRARY {dll}.dll\nEXPORTS\n" + "\n".join(names) + "\n")
        lib = BUILD / (dll + ".lib")
        run(args.link, "/lib", "/machine:arm", f"/def:{definition}", f"/out:{lib}")
        libraries.append(lib)
    for source in (ROOT / "contact.c", ROOT / "win_input.c", ROOT / "session.c", DESKTOP / "common.c"):
        obj = BUILD / (source.stem + ".obj")
        run(args.clang, "--target=armv7-pc-windows-msvc", "-mcpu=cortex-a15", "-mthumb", "-Os",
            "-std=c11", "-ffreestanding", "-fno-builtin", "-fno-stack-protector", "-mno-stack-arg-probe",
            "-ffunction-sections", "-fdata-sections", "-Wall", "-Wextra", "-Werror", "-c", source, "-o", obj)
        objects.append(obj)

    target = BUILD / "MochaTouch.exe"
    run(args.link, "/machine:arm", "/nodefaultlib", "/entry:mainCRTStartup", "/subsystem:windows,6.02",
        "/dynamicbase", "/nxcompat", "/timestamp:0", "/opt:ref", "/opt:icf", f"/out:{target}", *objects, *libraries)
    pe = PE(target)
    if (pe.machine, pe.subsystem) != (0x1c4, 2) or not pe.entry & 1 or pe.u16(pe.optional + 70) & 0x140 != 0x140:
        raise SystemExit("Expected ARMNT/PE32/Thumb, GUI subsystem, ASLR and NX")
    imports = pe.imports()
    for dll, names in imports.items():
        allowed = set(STATIC.get(dll.removesuffix(".dll"), "").split())
        if not set(names) <= allowed:
            raise SystemExit(f"Unexpected imports {dll} {set(names) - allowed}")
    audit = {dll + ".dll": {sym: sym in exports[dll] if dll in exports else None
                            for sym in symbols.split()} for dll, symbols in DYNAMIC.items()}
    digest = sha(target)
    report = {"file": target.name, "sha256": digest, "bytes": target.stat().st_size,
              "machine": "0x01c4", "format": "PE32 / ARMNT / Thumb-2 / Windows GUI",
              "entry_rva": hex(pe.entry), "aslr": True, "nx": True,
              "imports": imports, "witness_sha256": witness, "dynamic_exports": audit,
              "runtime": "Export audit only. Token grant and delivery require an interactive Windows session."}
    publish(target.name, target.read_bytes())
    publish("imports.json", (json.dumps(report, indent=2) + "\n").encode())
    publish("SHA256SUMS", f"{digest}  {target.name}\n".encode())
    print(f"{target.name} {report['bytes']} bytes ARMNT GUI, {sum(map(len, imports.values()))} verified imports")
    print(f"SHA256 {digest}")


if __name__ == "__main__":
    main()
