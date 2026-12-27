# Mocha GPU supply: Linux name lookup

**The stock board describes a global alias, not a GPU supply phandle.** The [packaged MIUI DT](<../../build/windows-avwifi-15035/wifi-board/miui-cn-board.dtb>) contains `/i2c@7000d000/tps65913/pmic/regulators/smps45/consumers/c1`: `regulator-consumer-supply = "vdd_gpu"`, no `regulator-consumer-device`. The regulator itself is `vdd-gpu` (hyphen). Those are distinct byte strings. The [RAM control DT](<../../build/windows-triad-r7/passive-board/board-touch.dtb>) has no SMPS45 entry among its six declared PMIC rails.

## Source trail

Git blobs below are members of [MiCode 79b4898e25fe3b506ff902e182b47068598c838a](<https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/79b4898e25fe3b506ff902e182b47068598c838a>). Paths below point to that revision or byte-identical retained files.

| Linux source | Git blob | Evidence |
| --- | --- | --- |
| [Mocha DTS:6](<../../build/windows-avwifi-15035/wifi-board/xiaomi-tegra124-mocha.dts#L6>); [PMIC include:213-225](<../../build/windows-avwifi-15035/wifi-board/xiaomi-tegra124-tn8-pmic-e1736-1000-a00.dtsi#L213-L225>) | `68375212bf6446d5daa43391987e446bf2ef2c6c`; `4e15186d5297122ead3e447bc019f2b8f94e319a` | The board includes the TN8 PMIC fragment. SMPS45 supplies the hyphenated provider name and the separate underscore alias. |
| [palmas-regulator.c:1154-1159](<https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/79b4898e25fe3b506ff902e182b47068598c838a/drivers/regulator/palmas-regulator.c#L1154-L1159>) | `403fb8312bfba01ffa419be1bfacd3bb1c2b693e` | `smps45` is a match-table entry. Lines 1202-1221 match `regulators` and keep `init_data`. Lines 1306-1312 use DT when a node exists and PMIC platform data does not. Lines 1379-1388 distinguish SMPS45/457; 1478-1484 and 1503 pass the data to `regulator_register` for an eligible rail. This is conditional, not a probe observation. |
| [drivers/regulator/of_regulator.c:19-69](<upstream/of_regulator.c#L19-L69>) | `bd460951e7c497ce4e7e354dfc7cd14448f35496` | `of_get_regulator_consumer_list`: zero-allocate the array, skip a child without a supply string; on absent device only warn, then still increment the count. `dev_name` stays NULL. Lines 151-153 attach this list; 195-217 match `regulator-compatible` or the child name and obtain init data. |
| [drivers/regulator/core.c:4160-4173](<upstream/core.c#L4160-L4173>) | `ab8a773e35f4608fc7225e1425d01caa4b3aa8f1` | Each `(dev_name, supply)` calls `set_consumer_device_supply` (1264-1316): reject duplicate pairs, save the provider and supply, copy a device name only if present, add the map. `regulator_get` (1588-1590) goes through `_regulator_get` (1495-1499) to [regulator_dev_lookup:1428-1475](<upstream/core.c#L1428-L1475>): a phandle lookup requires both a device and its OF node; next try exact provider name, then exact alias. A map with no device restriction matches even when the caller is NULL; a device-scoped map does not. |
| [tegra12_dvfs.c:118-140](<../../.deps/mocha-touch-kernel-temp/arch/arm/mach-tegra/tegra12_dvfs.c#L118-L140>); [tegra12_clocks.c:8130](<../../.deps/mocha-touch-kernel-temp/arch/arm/mach-tegra/tegra12_clocks.c#L8130>) | `4bfdfaf56802d85557f5e415c2785e6175632c50`; `d528f2c519ca45cb44ca4d0522fb89ca8f605c71` | The GPU rail has `.reg_id = "vdd_gpu"` and is in the rail array. GPU DVFS binds `gbus` to it (431-435); init passes the rail array (1099-1100) and GPU clock entry (1113). The shared GK20A `gpu` clock uses that bus. |
| [dvfs.c:517-533](<../../.deps/mocha-touch-kernel-temp/arch/arm/mach-tegra/dvfs.c#L517-L533>); [clock.c:1056](<../../.deps/mocha-touch-kernel-temp/arch/arm/mach-tegra/clock.c#L1056>) | `67c406eedfe2b3718a302a1e697aa0c3a00f42cc`; `ba26313026a375c96162a4a15d0f3abcb4751562` | DVFS adds rails to its list (147-154). Late clock init (1076-1084) reaches the rail walk (DVFS 1989-1998). For an unbound rail the request is exactly `regulator_get(NULL, rail->reg_id)`. Errors can try a separate `_fixed` name (447-459); the test does not execute acquisition or fallback. |
| [MiCode board defconfig:335-338](<../../build/windows-avwifi-15035/wifi-board/xiaomi-mocha_user_defconfig#L335-L338>) | `b2125da5d7c9947b74d3ef3f221dd83f9e36a128` | GPU DVFS and GK20A are enabled; lines 310, 1154, 2524, 2560, 2583 select Tegra12, OF, Palmas and regulators. The separate [community board config](<../../.deps/mocha-touch-kernel-temp/arch/arm/configs/mocha_user_defconfig>) at `3a331b14caf0394a4b25365cbc2c9b237393ff9c` is a different blob (`63163a2caee3f2acae6fff2c80efa9b0c0c29b1c`), not evidence of the MiCode configuration. Neither file identifies which kernel was running. |

## Host check

From the project root, with Python 3, Git, a C compiler and host libfdt development headers/library:

```sh
python3 -B triad-r7/gpu-stock-supply/test_lookup.py
```

The [runner](<test_lookup.py#L25-L64>) checks both raw regulator sources against their Git tree entries (transport and lazy fetch disabled), verifies both DT SHA-256 hashes, and compiles the original consumer parser, alias-registration block, map insertion, provider-name helper and lookup function in a temporary directory. The [host adapter](<host.c#L34-L91>) provides OF properties/child iteration via libfdt, allocation and linked lists. It treats only the declared children of the selected PMIC `regulators` node as candidate providers; it does **not** run the Palmas probe or build an inventory of all Linux regulators. The scoped and missing-supply controls modify only one property returned by the adapter, never the input DTB.

| Declared PMIC metadata | `NULL, "vdd_gpu"` result | Cross-check |
| --- | --- | --- |
| Stock MIUI, 19 rails | SMPS45 | `NULL, "vdd-gpu"` independently matches the provider name. The real global alias also works with a non-NULL caller. |
| RAM control, 6 rails | No match | The declared RAM name `vdd_1v8_gen` does resolve. |
| Stock with a device added to just that alias | No match | The exact device resolves; another named caller does not. |
| Stock without the required supply on that child | No match | The SMPS45 provider name still resolves; the alias does not. |

An unrelated supply string misses in every case. A matching test object means only that **these declarations can resolve under this lookup algorithm**. It is not live Linux registration, a regulator handle, power/clock state, GPU execution or a Windows ARM32 driver contract. No device or boot image is touched.

## What a successful recovery power call means

The [nine ARM calls](<recovery-power.json>) distinguish finding a DVFS rail by name from enabling its regulator. The input is the hash-pinned STOCK Android **recovery** kernel, not the ordinary MIUI boot kernel, Windows, or the firmware installed on the tablet. The [replay](<recovery_power.py#L222>) executes the linked partition dispatcher, rail lookup, rail power-up and profiling prologue. The rail list and handles are test inputs. External routines (including regulator, clock, reset, delay and recovery) are modeled; the clamp store touches only a private emulator word.

| Input to the recovery function | Signed return | Observed calls and modeled clamp |
| --- | ---: | --- |
| Empty DVFS rail list, or a list containing only another name | 0 | Two warnings, no regulator or clock enable, no clamp write. |
| First match for the GPU name, but no regulator handle | 0 | Caches the rail and does **not** request regulator or reference-clock enable. Asserts reset, clears the clamp, deasserts reset and calls MC flush-done. |
| Immediately repeat on that same cached object, still without a handle | -2 | Now takes the rail power-up path and fails before clock enable. No new clamp write; the first call's modeled clear remains. |
| Cached rail with a handle and successful enable responses | 0 | Calls both regulator enable and reference-clock enable before the clamp clear. |

With a cached rail the [fault controls](<recovery_power.py#L241>) also distinguish in-band PM unavailable (-38), regulator rejection (-5), and a reference-clock failure (-110). For the last case the binary calls the recovery routine; the model does **not** demonstrate what that routine restores. Suspending timekeeping omits the accounting callbacks, not the regulator enable. These are injected states and responses, not observed failures or voltages on a board.

In the [matching source path](<../../.deps/mocha-touch-kernel-temp/arch/arm/mach-tegra/powergate-t12x.c#L449>), the first lookup assumes earlier setup. The separate [DVFS connection step](<../../.deps/mocha-touch-kernel-temp/arch/arm/mach-tegra/dvfs.c#L517>) requests regulator enable and reads voltage; it is **not** executed by this replay. Neither a zero return, a name match nor a [PMIC status sample](<../gpu-smps45-state/state.h#L32>) gives Windows a live regulator hold. The [Windows clock candidate](<../gpu-clock-owner/ref.c#L47>) requires that hold from its board provider before accessing CAR. Without the provider, [display startup](<../gpu-start-handoff/start_handoff.c#L59>) still returns not ready.

To reproduce from the project root, set `stock_zip` to the existing local STOCK archive. The verifier checks the input and compares the report byte for byte; it does not boot the kernel or contact the tablet.

~~~sh
/usr/bin/python3 -B triad-r7/gpu-stock-supply/recovery_power.py "$stock_zip" --verify
~~~
