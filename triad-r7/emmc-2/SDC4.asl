/* The internal storage of the Xiaomi Mi Pad 1 (Tegra K1), for SdhciEmmc.sys. A table of its own, the firmware does not know it. */
DefinitionBlock ("", "SSDT", 2, "XIAOMI", "MOCHEMMC", 1)
{
    Scope (\_SB)
    {
        Device (SDC4)
        {
            Name (_HID, "MOCH0004")
            Name (_CID, "EMMC0001")
            Name (_UID, 4)
            Name (_STA, 0x0F)
            Name (_CRS, ResourceTemplate () {
                Memory32Fixed (ReadWrite, 0x700B0600, 0x200)
                Interrupt (ResourceConsumer, Level, ActiveHigh, Exclusive) { 63 }
            })
            /* As in the device tree of Linux for this tablet. gpt-sector is what its boot loader tells the kernel of Android. */
            Name (_DSD, Package () {
                ToUUID ("daffd814-6eba-4d8c-8a91-bc9bbf4aa301"),
                Package () {
                    Package () { "compatible", "nvidia,tegra124-sdhci" },
                    Package () { "bus-width", 8 },
                    Package () { "nvidia,default-tap", 4 },
                    Package () { "nvidia,default-trim", 4 },
                    Package () { "gpt-sector", 4095 }
                }
            })
            /* Clock and reset of the Tegra. SDMMC4 is bit 15 in each of them. */
            OperationRegion (SRCR, SystemMemory, 0x60006164, 4)
            Field (SRCR, DWordAcc, NoLock, Preserve) { SRC4, 32 }
            OperationRegion (RSTR, SystemMemory, 0x60006300, 8)
            Field (RSTR, DWordAcc, NoLock, Preserve) { RSET, 32, RCLR, 32 }
            OperationRegion (ENBR, SystemMemory, 0x60006320, 4)
            Field (ENBR, DWordAcc, NoLock, Preserve) { ESET, 32 }
            /* Switches the clock on, resets the controller and returns the frequency: 408 MHz of PLLP / 8.5 */
            Method (SDCK, 0, Serialized)
            {
                RSET = 0x8000
                Stall (10)
                SRC4 = 0x0F
                ESET = 0x8000
                Sleep (2)
                RCLR = 0x8000
                Sleep (2)
                Return (48000000)
            }
            /* The chip is soldered in. */
            Device (EMMC)
            {
                Name (_ADR, 8)
                Name (_RMV, Zero)
            }
        }
    }
}
