# Mocha native touchscreen for Windows 10 ARM32 build 15035

The 15035 driver binds the firmware device `ACPI\MCHA0001` to the inbox Virtual HID Framework (VHF). It exposes one HID touchscreen contact to Windows. The release inputs are the two files in the 15035 build directory. [ARMNT driver](<.build/15035/MochaTouchVhf.sys>) · [15035 INF](<.build/15035/MochaTouchVhf.inf>) · [Board installation and gesture check](<../WINDOWS-15035.md>)

## Build 15035

From the repository root, use Python 3, Wine, `wineserver` and the project's verified Microsoft EWDK 17763 ARM compiler and kernel libraries. The 15035 build uses the kit's versioned KMDF 1.21 headers and ARM client stubs, with `NTDDI_WIN10_RS2`. The staging command is needed once per clean checkout. It fetches 44 files (1,677,529 bytes) from the same Microsoft kit. The build verifies both manifests before compiling. [Kit instructions](<../../touch-platform/README.md>) · [KMDF staging](<stage_kmdf.py>) · [Build script](<build.py>)

~~~sh
python3 touch/vhf/stage_kmdf.py
python3 touch/vhf/build.py --target 15035
~~~

| 15035 catalog input | SHA-256 before signing |
| --- | --- |
| [MochaTouchVhf.sys](<.build/15035/MochaTouchVhf.sys>) · PE32 ARMNT, native, 20,992 bytes | `13a598d91d4dfe619a8764929d3c0c848390f5fc3e0f34d7ae9a07d14669691e` |
| [MochaTouchVhf.inf](<.build/15035/MochaTouchVhf.inf>) · `DriverVer=06/02/2024,0.2.1.0` | `5dfcdade4869502f549778bac1349cf8ddd39398a2b0f811e74d3cfc89fe5368` |

The release keeps the generated INF byte for byte, adds an embedded signature to the ARMNT driver and includes both files in its signed catalog. The release manifest records their packaged hashes. [Signed release hashes](<../package/release-0.2.1.0/SHA256SUMS>) The generated INF selects ARM builds starting at 15035, installs the demand-start kernel service `MochaTouchVhf`, requests KMDF 1.21 and appends `vhf` to the device's `LowerFilters`. The firmware publishes `ACPI\MCHA0001`. The second hardware ID, `ROOT\MCHA0001`, is for a separately created development device. [15035 INF](<.build/15035/MochaTouchVhf.inf>)

## Install and check

On a 15035 desktop that trusts the package signature, open an administrator prompt in the directory containing the signed INF, SYS and CAT. In a running 15035 Windows Setup PE, use the second command to load the driver for that PE session. [Desktop package layout, trust and hardware checks](<../WINDOWS-15035.md>)

~~~bat
pnputil /add-driver .\MochaTouchVhf.inf /install
~~~

~~~bat
drvload .\MochaTouchVhf.inf
~~~

In Device Manager, inspect the Mocha touchscreen source under System devices and its HID-compliant touchscreen child. Use the board's gesture checker to confirm one completed tap and one drag ending in a lift. Run only the native reader when using this driver, so it owns the firmware sample stream. [Gesture checker](<../check/touch_check.c>) · [User-mode reader](<../../touch-win32/README.md>)

## Target stack and validation

The original ARM Enterprise VL installation WIM (index 1) and Microsoft Windows Setup boot WIM (index 2) report `10.0.15035.0`. Both ship the ARMNT VHF filter, HIDCLASS, HID parser and Microsoft HID KMDF minidriver at `10.0.15035.0`. The KMDF loader and runtime are `1.21.15035.0`. The inbox VHF INF maps `HID_DEVICE_SYSTEM_VHF` to `mshidkmdf`, and the input INF maps digitizer page `0x0D`, usage `0x04` to the raw touchscreen collection. Both INFs declare `DriverVer=06/21/2006,10.0.15035.0`. [Read-only target test](<tests/target_15035.py>)

Run the following from the repository root. The media test uses the project WIM reader, the system Python packages for pefile, hivex, Capstone and Unicorn, and the link map produced by the 15035 build. [Target test](<tests/target_15035.py>) · [Report and contact regression](<tests/test_vhf.c>)

~~~sh
/usr/bin/python3 touch/vhf/tests/target_15035.py
/usr/bin/python3 touch/vhf/tests/target_15035.py \
    --wim .deps/windows-media/15035-arm32/sources/boot.wim --index 2

gcc -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined \
    -fno-omit-frame-pointer -no-pie touch/vhf/report.c touch/vhf/tests/test_vhf.c \
    touch-win32/contact.c -o touch/vhf/.build/test-vhf
touch/vhf/.build/test-vhf
gcc -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined -no-pie \
    touch/vhf/poll.c touch/vhf/tests/test_poll.c touch-win32/contact.c -o touch/vhf/.build/test-poll
touch/vhf/.build/test-poll
python3 touch/check/test.py
/usr/bin/python3 touch/vhf/tests/target_15035.py --package-dir touch/package/release-0.2.1.0/driver
~~~

- The delivered SYS binds KMDF `1.21.0` with 448 function slots. All 29 PE imports resolve against the original NT kernel, HAL and WDF loader. The INF and the SYSTEM hive supply the VHF lower filter and the HID child stack. The linked VHF client and target filter agree on the create request (`0xB0324`, 56-byte input, 16-byte output).
- The original Microsoft ARM HID parser ran under Unicorn with kernel pool allocation and free supplied by the test. It accepted the linked 128-byte descriptor and read the tip switch, coordinates, scan time, contact ID and count from actual ARM-generated down, drag and lift reports (ID 1, 10 bytes). It read maximum contacts = 1 from the feature report (ID 2, 2 bytes).
- The address- and undefined-behavior-sanitized host tests passed for RMI4 and maXTouch, invalid sources, submission failure, lift retry, suspension and firmware sequence restart. An ARM32 15035 WinPE guest running the signed package started the ACPI source, VHF and HID touchscreen child under test signing. Each had problem code 0. Physical coordinates, suspend/resume and removal with a waiting reader still need a board run. [Local tests](<tests/test_vhf.c>) · [Native Windows PnP result](<../../build/touch-15035-native/development/report.json>) · [Board acceptance steps](<../WINDOWS-15035.md>)

## Input, concurrency and power

The firmware owns controller discovery and I²C. The driver requests the 24-byte `MochaTouchState` EFI variable on a 20 ms target cadence, accepts RMI4 or maXTouch samples, and rejects the fixture-only source. X and Y map to 0–32766 over the OEM 120 × 160 mm panel. A lift uses the last successfully submitted coordinates. [Firmware ABI and decoder](<../../touch-win32/contact.c>) · [Report descriptor](<report.c>) · [OEM panel dimensions](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/mocha-kk-oss/arch/arm/mach-tegra/panel-s-wqxga-7-9.c)

A passive one-shot KMDF timer serializes reads and submits. Each interval includes the time already spent in firmware. The next delay has a 1 ms floor. A missing variable backs off to 500 ms. The driver requests a high-resolution timer and falls back to a standard timer on unsupported systems. The diagnostic snapshot records the measured read duration and interval. [Polling and callbacks](<driver.c>)

The 15035 HAL converts EFI busy to `0xC00000A3`. A second NT conversion path returns `0xC0000225` for busy and can return positive `0x102` for an EFI timeout. The driver decodes a sample only for exact success. A transient busy read gives an active contact up to 80 ms from its last valid sample before a terminal report. On submission failure it keeps one staged sample and retries it before another firmware read. A held finger across D0 exit or interruption waits for a confirmed lift. VHF buffers submitted input and owns the HID reads. [Poll state machine](<poll.c>) · [Regression tests](<tests/test_poll.c>) · [Original 15035 converters](<tests/target_15035.py>)

The source exposes the read-only per-device `MHVS` v1 diagnostic interface. Its 128-byte snapshot includes poll timing, NTSTATUS, decoded source and coordinates, sample changes, successful reports and failed submissions. Reading it copies published state. The companion checker automatically shows this data, PnP status, raw HID and originating pointer events. [Diagnostic ABI](<diagnostics.h>) · [Automatic screen and original PE details](<../check/README.md>)

## RS5 compatibility

The historical RS5 target uses KMDF 1.27 and `NTDDI_WIN10_RS5`. Running `python3 touch/vhf/build.py` or passing `--target rs5` retains that build and its original output location. The historical 0.2.0.0 RS5 regression build produced an ARMNT native SYS with SHA-256 `a2b8e87f794864d0d0c33b4f964c679dfd24a0e4c9b99083ade1e2e71ba51b83` and an INF with SHA-256 `73a7d152195f29642a00039d3a696209595eee9cbb4b964ad04bcca45207b9d1`. Both target builds report the same WDK CRT macro-redefinition warnings. [RS5 driver](<.build/MochaTouchVhf.sys>) · [RS5 INF](<.build/MochaTouchVhf.inf>)
