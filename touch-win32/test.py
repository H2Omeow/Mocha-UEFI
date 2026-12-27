#!/usr/bin/env python3
"""Run the production decoder, state machine and mocked Windows session on the host."""
import argparse
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cc", default="cc")
    args = parser.parse_args()
    build = ROOT / ".build"
    build.mkdir(exist_ok=True)
    flags = [args.cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-fsanitize=undefined"]
    output = build / "contact-test"
    subprocess.run([*flags, "contact.c", "tests/contact_test.c", "-o", output], cwd=ROOT, check=True)
    subprocess.run([output], check=True)
    output = build / "session-test"
    # This suite substitutes host pointers for HANDLEs. ABI size assertions run
    # separately in build.py on the actual ARMNT target; runtime assertions run here.
    subprocess.run([*flags, "-fshort-wchar", "-fno-builtin", "-D_Static_assert(...)=",
                    "-D__stdcall=", "-D__declspec(x)=",
                    "-Wno-int-to-pointer-cast", "contact.c", "win_input.c", "tests/session_test.c",
                    "-o", output], cwd=ROOT, check=True)
    subprocess.run([output], check=True)


if __name__ == "__main__":
    main()
