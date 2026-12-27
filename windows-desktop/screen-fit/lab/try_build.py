import sys, tempfile, json
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, '<workspace>/mocha-uefi/windows-desktop/screen-fit')
import build
raw, receipt = build.build()
Path('/tmp/claude-1000/s/559886509137/scratchpad/ScreenFit.exe').write_bytes(raw)
print(receipt['output']); print({k: len(v) for k, v in receipt['imports_found_in_15035'].items()})
