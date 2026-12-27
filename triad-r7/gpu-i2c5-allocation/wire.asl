// Uninstalled host test. These private IDs are not driver matches.
DefinitionBlock ("", "SSDT", 2, "TEST", "I2C5WIRE", 1)
{
    Scope (\_SB)
    {
        Device (I2C5)
        {
            Name (_HID, "MKAL0001")
            Name (_CRS, ResourceTemplate ()
            {
                Memory32Fixed (ReadWrite, 0x7000D000, 0x00000100)
                Interrupt (ResourceConsumer, Level, ActiveHigh, Exclusive) {85}
            })

            Device (PMIC)
            {
                Name (_HID, "MKAL0002")
                Name (_CRS, ResourceTemplate ()
                {
                    I2cSerialBusV2 (0x0058, ControllerInitiated, 400000,
                        AddressingMode7Bit, "\\_SB.I2C5", 0, ResourceConsumer, , Exclusive)
                    Interrupt (ResourceConsumer, Level, ActiveHigh, Exclusive) {118}
                })
            }
        }
    }
}
