// Host-test SSDT only. Never included in board firmware or delivered to an OS.
DefinitionBlock ("", "SSDT", 2, "TEST", "PWR5TEST", 1)
{
    Scope (\_SB)
    {
        Device (PWR5)
        {
            Name (_HID, "MKPW0001")
            Name (_CRS, ResourceTemplate ()
            {
                Memory32Fixed (ReadOnly, 0x6000667C, 0x00000004)
            })
        }
    }
}
