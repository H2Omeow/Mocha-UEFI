# SDIO startup candidate for Windows 10 ARM32 15035 (0.2.0.2)

The original linked R2b F1 miniport wrote the same FIFO values after enabling F2 on every modeled SDIO core. The pinned Mocha DHD uses the *SDIO core* revision, not the BCM4354A1 chip revision, for these decisions. This candidate corrects the sequence and the F2 ready wait. It is an offline-tested, unsigned pair of function drivers, not evidence of working Wi-Fi on a tablet.

## Changes and evidence

| Startup decision | R2b | Candidate | Fixed upstream |
| --- | --- | --- | --- |
| SDIO core revision | Discarded the revision in the EROM's component information B word. | Keeps bits 31:24 for the enumerated SDIO core and refuses a second SDIO entry after a base has been identified. Does not assume any specific revision is present on a real unit. | [CIB mask/shift](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/net/wireless/bcmdhd/include/aidmp.h#L71-L72), [bus-core selection](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/net/wireless/bcmdhd/siutils.c#L295-L304), [SDIO revision assignment](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/net/wireless/bcmdhd/siutils.c#L339-L347) |
| Keep SDIO on | Did not initialize the KSO bit. | For core rev >=12, read F1 SLEEPCSR (0x1001f) and set bit 0 only if clear; preserve the other bits. No SLEEPCSR access below 12. | [revision gate](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/net/wireless/bcmdhd/dhd_sdio.c#L7137-L7140), [KSO operation](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/net/wireless/bcmdhd/dhd_sdio.c#L820-L846), [register/mask](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/net/wireless/bcmdhd/include/sbsdio.h#L63-L74) |
| RX FIFO | On every core, after F2 ready, wrote WM=64, set the DEVCTL F2 watermark bit, and wrote MES=0xc0. | For rev >=15, before firmware download, set WM=96, preserve DEVCTL and set bit 0x10, then write MES=80 OR 0x80 (0xd0). The Windows F2 helper only opens after reading back a 512-byte block length. On older cores use only WM=8 after F2 ready. Unsupported or failed I/O does not advance startup. | [512-byte constants](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/net/wireless/bcmdhd/dhd_sdio.c#L202-L203), [revision gate and writes](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/net/wireless/bcmdhd/dhd_sdio.c#L607-L643), [query block size before tuning](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/net/wireless/bcmdhd/dhd_sdio.c#L7350-L7362), [legacy default](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/net/wireless/bcmdhd/dhd_sdio.c#L427), [legacy write after ready](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/net/wireless/bcmdhd/dhd_sdio.c#L4457-L4477) |
| F2 ready | Checked only IOR2 for up to 200 nominal 1 ms sleeps. A failed enable could leave IOEx2 set before the caller recorded F2 as enabled. | While enabling F2, poll both F1 and F2 ready bits, with a 3000 ms elapsed-time limit before starting another poll and a finite attempt cap. A known-removed device is not accessed again by this helper. On other failed enables, best-effort clear only the requested bit using a fresh IOEx read; return the original error. An initial failed IOEx read does not trigger a write. This wait is separate from the subsequent SDPCM firmware-ready wait. | [timeout](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/net/wireless/bcmdhd/dhd_sdio.c#L136-L137), [F1/F2 ready](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/net/wireless/bcmdhd/dhd_sdio.c#L4439-L4458), [disable F2 on failure](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/drivers/net/wireless/bcmdhd/dhd_sdio.c#L4496-L4500) |

Product code: [core enumeration and setup](chip.c), [portable CCCR transition](wire.c), [Windows SD bus commands and block negotiation](sdbus_ops.c), [F1 miniport INF](../wifi-ndis/MochaWlan.inf) and [F2 helper INF](MochaSdio.inf). The [Mocha configuration](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/arch/arm/configs/mocha_linux_defconfig#L585-L591) selects BCM4354/SDIO and the station firmware/NVRAM. The [board file's conditional embedded-SDIO identity](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/arch/arm/mach-tegra/board-ardbeg-sdhci.c#L159-L186) is not a physical CIS observation; do not add 0x4329 to either INF based on it. The same [board file](https://github.com/MiPadLinux/android_kernel_xiaomi_mocha/blob/8e2ed51f321777d3e1f21d9d72effaa9420ddd4e/arch/arm/mach-tegra/board-ardbeg-sdhci.c#L304-L385) obtains a per-unit MAC. No change here to MAC provisioning, firmware bytes, NVRAM calibration, channels, RF settings, credentials, host controller or ACPI.

## Private build and regressions

Run from the project root. Use the existing stock inputs and ARM import libraries under the original build as **read-only** inputs. Required locally: the existing clang/lld 18, WDK 17763 ARM libraries and headers, KMDF 1.21, 15035 index 1 WIM and wimlib, a host C compiler, and a Python environment with pefile and Unicorn. No Internet, VM, WIM repack or device is needed for this recipe. Only named provider files are extracted to temporary build directories to check PE imports. Do not run historical guest or release scripts for this candidate.

```sh
df -h . /var/tmp
set -e
export PYTHONDONTWRITEBYTECODE=1
MOCHA_WIFI_BUILD_ROOT="$(mktemp -d /var/tmp/mocha-wifi-15035.XXXXXXXX)"
export MOCHA_WIFI_BUILD_ROOT
python3 -B wifi/build.py --only driver
python3 -B wifi-ndis/build.py
python3 -B wifi/model.py
python3 -B wifi-ndis/tests/sdio_startup.py --r2b build/windows-avwifi-15035/wifi-ndis
python3 -B wifi-ndis/tests/ndis_regression.py
python3 -B wifi-ndis/tests/power_15035.py
```

Both .sys files are real ARMNT/PE32 Thumb native images. Both INF DriverVer values are 03/01/2017,0.2.0.2. The hashes below are for the **unsigned linked outputs**; signing may change the SYS hash. No CAT, certificate, signature or installation is provided by these builders.

| Output relative to the private root | SHA-256 |
| --- | --- |
| wifi-ndis/MochaWlan.sys (582656 bytes) | 5f52225118d2475bc71e37c557a3f5a37e94f13fe6cd6606e16475b823cbc2bd |
| wifi-ndis/MochaWlan.inf | 22086368c464c14d92c0ee5b222beb5789c9f3d49ad1d69c8d57744aacd4104f |
| wifi/driver/MochaSdio.sys (15872 bytes) | 37709565b17547b322704e8215f662a9236cff4a14d508516f9f4c7eb6a4627d |
| wifi/driver/MochaSdio.inf | 6f2219d79d43ea86aa47b9b7c9708e712fcadb65e2acfd9dedee5e6bfbf433fb |
| wifi/backend/MochaFullmac.lib (link input, not a driver package) | ecc59ceab4b8256b38712bbf1658e4996debddac040299bd4e8f2880bd707f90 |

- The [portable C regression](model.py) checks synthetic core revisions 11, 12, 14, 15 and 16, seven injected startup I/O failures, duplicate SDIO core rejection and failure cleanup. F2 ready at 2999 ms passes; still not ready at 3000 ms times out. F2 without F1 ready does not pass. A 16 ms modeled sleep overshoot takes 188 readiness reads, not 3000 sleeps. Stalled and wrapped time, changing unrelated IOEx bits and removal are covered. The model stages/reads back the 529913-byte firmware but does not execute the card firmware.
- The [linked driver comparison](../wifi-ndis/tests/sdio_startup.py) runs the original unsigned R2b miniport (ca4aa5e3e576df26adad82e0b4c5159b6c5aefc74e6925719119156d42194033) and candidate on identical simulated cores (11, 14 and 15). All six traces match the table above. The actual F1 ARM instructions execute; the F2 enable callback, card and Windows services are modeled. The portable regression exercises the real CCCR algorithm separately.
- The [NDIS regression](../wifi-ndis/tests/ndis_regression.py) recorded 109 OID submissions, 108 completions and 61 indications over two modeled boots. The [power regression](../wifi-ndis/tests/power_15035.py) recorded three modeled firmware starts and release of three distinct F2 references, including D3/D0 and late sibling arrival. These are offline harness results, never RF or IP outcomes.

Receipts under the private root: wifi/evidence/driver-build.json, wifi-ndis/build.json, wifi/evidence/model.json, wifi-ndis/validation/sdio-startup-armnt.json, wifi-ndis/validation/ndis-regression.json and wifi-ndis/validation/power-armnt.json. For integration, stage both SYS/INF pairs into a **new** package; create new catalogs and use the release owner's signing/verification process. Do not reuse R2b catalogs. Keep unsigned receipts separate from signing receipts. No tablet, physical CIS/EROM, Windows guest, RF scan, association or DHCP was tested in this change.
