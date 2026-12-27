// SPDX-License-Identifier: GPL-2.0+
DefinitionBlock ("", "SSDT", 2, "MOCHA", "TOUCHSRC", 1)
{
    Scope (\_SB)
    {
        Device (MTCH)
        {
            Name (_HID, "MCHA0001")
            Name (_UID, Zero)
            Name (_STA, 0x0F)
        }
    }
}
