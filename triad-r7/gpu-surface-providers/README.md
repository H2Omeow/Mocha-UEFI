# Does the Surface RT donor provide Mocha's GPU rail?

**No matching provider was demonstrated.** The retained [Surface RT WIM](<../../.deps/windows-media/surface-rt-80-cn/sources/Install.wim>) is Windows RT 8.0, index 1, build 9200, ARM (WIM ARCH=5). It contains a real NVIDIA I2C controller driver, a power framework plug-in and a board PMU driver. Their NTARM model IDs and PE debug records identify donor components, not a demonstrated Tegra124/TPS65913 stack. All six primary packages declare DriverVer 09/12/2012, 9.17.13.0653.

| Donor role and evidence | Exact model(s) and binding | Limit |
| --- | --- | --- |
| [I2C controller](<result.json#L44>) | `ACPI\NVD_I2C` or `ACPI\NVDA0101` associates `tegrai2c` with `tegrai2c.sys`. It declares `Dependencies=SpbCx`; both binaries exist. The I2C INF sets `ControllerSettings / Processor series = 3`. | `SpbCx.sys` is the class extension, not the controller, a PMIC client, or an identified rail. |
| [Runtime power](<result.json#L97>) | `ACPI\NVDA0120` associates the boot-start `nvpep` service. [The binary](<result.json#L352>) imports `PoFxRegisterPlugin` and exports `DispatchPowerControl`; its T30 diagnostics name CPU/core voltage and EMC/system frequencies. | Evidence for a donor power plug-in, not a named Mocha GPU clock/reset provider. The I2C driver imports `PoFxPowerControl`; that shared framework does not prove which hardware is managed. |
| [Board PMU](<result.json#L130>) | `ACPI\NVDAF241` associates `NVidiaPmu` with `pmu.sys`, labeled "Tegra PMU Driver". [Its CodeView record](<result.json#L377>) contains `power\pmu\cardhu\_out\T30_win8_ARMv7_release`. | Not a chip-specific TPS65913/Palmas model, SMPS45 owner, or GK20A Falcon PMU firmware. No I2C dependency is declared by this service. |
| [System timer](<result.json#L163>) | `ACPI\NVDA000A` registers `HalExtTegra2.dll` in the OS extension database. The associated-service flag is set with an **empty service name**. | A timer HAL extension, not a GPU clock or a named function service. |
| [USB power](<result.json#L201>) | `ACPI\NVDA0103` and the explicit `\0`, `\1` and `\2` variants register `UsbPowerFilter` as a lower filter (no association flag). The included EHCI Services section associates `usbehci`. | A USB-host filter, not a board power controller. |
| [Display, for context](<result.json#L292>) | `ACPI\NVDA0105` is labeled **NVIDIA Tegra 3** and associates `nvlddmkm`; `UserModeDriverName` names `nvd3dum.dll`. | Not the R7 display ID `ACPI\MOCH0016`. The INF does not declare a service dependency on the three board drivers above. |

The [binary inventory](<result.json#L336>) records nine System32 PEs, all PE32/ARMNT (0x010b/0x01c4); all seven checked primary-package copies have the same SHA-256 as their System32 counterparts. I2C, PEP, PMU and display-kernel RSDS records all name `T30_win8_ARMv7_release`. A PDB path identifies a build, not every supported board. Neither a shared CPU architecture nor the presence of a file is evidence of PnP binding, a compatible 15035 ABI, or a running device.

**Comparison boundary.** The [existing board audit](<../gpu-stock-supply/README.md#L3>) identifies the stock TPS65913/SMPS45 `vdd_gpu` alias. R7 base/GPU tables name no Tegra I2C bus or PMIC device to join to these donor models. The [R7 GPU identity](<../gpu-identity/README.md#L9>) is not an I2C/rail identity. No donor ID substitution, ACPI edit, or rail operation follows from this evidence. The absence of a named match does not establish absence of physical hardware or pre-OS power.

**Reproduce offline** from the project root:

~~~sh
/usr/bin/python3 -B triad-r7/gpu-surface-providers/audit.py --check
~~~

The [generator](<audit.py>) reuses the [R6 reader](<../../gpu-r6/board/audit_media.py#L16>). It uses random-access wimlib extraction under a temporary directory, with no mount, WIM change or Windows code execution. Omit `--check` to emit the JSON on stdout. The [receipt](<result.json#L2>) pins the WIM, INFs and payloads. Of 347 listed DriverStore INFs, it screens 26 named platform INFs and INF/SYS/DLL leaf names for the [recorded case-insensitive terms](<result.json#L9>); none matched. This is not an exhaustive semantic search for every possible ACPI ID, embedded PMIC implementation, or third-party package. The active USB include is resolved separately. No extracted donor files are retained.
