/* The USB port of the Xiaomi Mi Pad 1 (Tegra K1), as a host for the EHCI driver of Windows. A table of its own, the firmware does not know it.
 *
 * PORT switches the controller and its transceiver on, in the order of U-Boot's ehci-tegra.c, with the numbers of the stock kernel for this board
 * (board-ardbeg.c, tegra_ehci1_utmi_pdata). If the clock is not what the numbers are for, or the transceiver does not come up, Windows does not see
 * the device: an EHCI driver that reads a controller without a clock would stop the tablet. The 5 V for devices are not switched here, see src/. */
DefinitionBlock ("", "SSDT", 2, "XIAOMI", "MOCHUSB1", 2)
{
    Scope (\_SB)
    {
        Device (USB1)
        {
            Name (_HID, EisaId ("PNP0D20"))
            Name (_UID, Zero)
            Name (_HRV, 2)
            Name (_CCA, Zero)
            Name (_CRS, ResourceTemplate ()
            {
                /* The registers of EHCI begin at 0x100. */
                Memory32Fixed (ReadWrite, 0x7D000100, 0x1700)
                Interrupt (ResourceConsumer, Level, ActiveHigh, Exclusive) { 52 }
            })

            /* Clock and reset of the Tegra. USB1 is bit 22 in each of them. */
            OperationRegion (CARR, SystemMemory, 0x60006000, 0x530)
            Field (CARR, DWordAcc, NoLock, Preserve)
            {
                Offset (0x050), OSCC, 32,
                Offset (0x0C0), PLLU, 32,
                Offset (0x300), RSET, 32, RCLR, 32,
                Offset (0x320), ESET, 32, ECLR, 32,
                Offset (0x484), PCF1, 32, PCF2, 32,
                Offset (0x52C), PPWR, 32
            }

            OperationRegion (REGS, SystemMemory, 0x7D000000, 0x0840)
            Field (REGS, DWordAcc, NoLock, Preserve)
            {
                Offset (0x130), UCMD, 32, USTS, 32,
                Offset (0x154), TXFL, 32,
                Offset (0x15C), ICUS, 32,
                Offset (0x1B4), HSPC, 32,
                Offset (0x1F8), UMOD, 32,
                Offset (0x400), SUSP, 32, VBSE, 32,
                Offset (0x808), XCV0, 32, BIA0, 32, HRX0, 32, HRX1, 32,
                Offset (0x820), TXC0, 32, MSC0, 32, MSC1, 32, DEBN, 32, BATC, 32, SPAR, 32, XCV1, 32, BIA1, 32
            }

            /* 0: not tried yet, 1: works, 2: does not */
            Name (DONE, Zero)
            Method (_STA, 0, Serialized)
            {
                If (DONE == Zero)
                {
                    DONE = 2
                    If (PORT ())
                    {
                        DONE = One
                    }
                }
                If (DONE == One)
                {
                    Return (0x0F)
                }
                Return (Zero)
            }

            Method (PORT, 0, Serialized)
            {
                /* 12 MHz in, times N / M = 80, over 2: 480 MHz. The boot ROM or the boot loader has set it, and others may use it: it is only looked at.
                 * Bypass, reference off, and post divider have to be 0. With the override of the hardware's own control it has to be on. */
                If ((OSCC >> 26) != 0x20)
                {
                    Return (Zero)
                }
                Local0 = PLLU
                Local1 = Local0 & 0xFF
                If ((Local0 & 0xA0100000) || (Local1 == Zero) || (((Local0 >> 8) & 0x03FF) != (Local1 * 80)))
                {
                    Return (Zero)
                }
                If ((Local0 & 0x01000000) && ((Local0 & 0x40200000) != 0x40200000))
                {
                    Return (Zero)
                }

                ESET = 0x00400000
                Stall (2)
                RSET = 0x00400000
                Stall (2)
                RCLR = 0x00400000
                Stall (2)
                SUSP = SUSP | 0x0800                            /* transceiver in reset */
                SUSP = SUSP | 0x1000                            /* and on */
                MSC1 = MSC1 & 0xBFFFFFFF                        /* its crystal clock off */
                Stall (1)
                VBSE = VBSE & 0xFFFFE7FF                        /* no forced B session: that is for a device */

                /* Delays of the clock for a crystal of 12 MHz: stable 0x2F, active 8, enable 2, crystal 0x76 */
                PCF2 = (PCF2 & 0xFF80003F) | 0x00200BC0
                PCF1 = (PCF1 & 0x07FFF000) | 0x10000076
                PCF1 = PCF1 & 0xFFFEAFFF                        /* none of its three parts is forced off */

                XCV0 = (XCV0 & 0x01FFF0CF) | 0x06000320         /* slopes: high speed 14, low speed 3 and 0 */
                XCV1 = (XCV1 & 0xFFC3FFFF) | 0x00180000         /* range of the termination 6 */
                BIA0 = (BIA0 & 0xFFFFFFF0) | 0x01000006         /* squelch 2, disconnect 5 */
                MSC0 = MSC0 & 0xFFBFFFFF
                BIA1 = (BIA1 & 0xFFFFFF07) | 0x28               /* 5 us for the calibration */
                DEBN = (DEBN & 0xFFFF0000) | 0x7530
                TXC0 = TXC0 | 0x00080000
                BATC = BATC | One                               /* detection of chargers off, src/port.c uses it when power comes */
                XCV0 = XCV0 & 0xFFDFFFFF
                SPAR = SPAR | 0x18                              /* strength and termination as measured in the factory */
                HRX0 = (HRX0 & 0xFFF003FF) | 0x0008C000         /* idle wait 17, elastic limit 16 */
                HRX1 = HRX1 & 0xFFFFFFC1
                Stall (1)
                MSC1 = MSC1 | 0x40000000
                PCF2 = PCF2 & 0xFFFFFFFE
                PPWR = (PPWR & 0xFFFFFFFD) | One                /* the clock of the transceivers is not switched off */
                SUSP = SUSP & 0xFFFFF7FF

                /* Its clock is good, and the controller has it: usually after 3.5 ms */
                Local1 = Timer + 1000000
                While ((SUSP & 0xC0) != 0xC0)
                {
                    If (Timer > Local1)
                    {
                        RSET = 0x00400000
                        Stall (2)
                        ECLR = 0x00400000
                        Return (Zero)
                    }
                    Sleep (1)
                }
                ICUS = ICUS & 0xFFFFFFF7
                UMOD = UMOD | 0x03                              /* host */
                HSPC = HSPC & 0x1FFFFFFF                        /* this transceiver, */
                HSPC = HSPC & 0xEFFFFFFF                        /* and a parallel one */
                XCV0 = XCV0 & 0xFFFABFFF                        /* power on */
                XCV1 = XCV1 & 0xFFFFFFEA
                BIA0 = BIA0 & 0xFFFFFBFF
                Stall (25)
                BIA1 = BIA1 & 0xFFFFFFFE
                Return (One)
            }

            /* The driver of Windows calls function 1 after each reset of the controller, which then has forgotten that it is a host. As in
             * ../../mocha_usb1.asl, which has been tried with that driver. */
#pragma disable 3115
#pragma disable 3107
            Method (_DSM, 4, Serialized)
            {
                If ((Arg0 != ToUUID ("ce2ee385-00e6-48cb-9f05-2edb927c4899")) || (Arg1 != Zero) || (Arg2 > One))
                {
                    Return (Buffer (One) { 0x00 })
                }
                If (Arg2 == Zero)
                {
                    Return (Buffer (One) { 0x03 })
                }
                Local1 = Timer + 1000000
                While (((SUSP & 0x1800) == 0x1000) && ((SUSP & 0xC0) != 0xC0) && (Timer < Local1))
                {
                    Sleep (One)
                }
                If (((SUSP & 0x18C0) == 0x10C0) && ((UCMD & 0x03) == Zero) && !((XCV0 & 0x00054000) | (XCV1 & 0x15)))
                {
                    Local0 = UMOD
                    If ((Local0 & 0x03) == Zero)
                    {
                        /* Only once after a reset */
                        UMOD = (Local0 & 0xFFFF0000) | 0x03
                    }
                    If (((UMOD & 0x03) == 0x03) && (USTS & 0x1000))
                    {
                        Local0 = HSPC
                        If (Local0 & 0xF0000000)
                        {
                            HSPC = Local0 & 0x0FFFFFFF
                        }
                        Local0 = TXFL
                        If ((Local0 & 0x003F0000) != 0x00100000)
                        {
                            TXFL = (Local0 & 0xFF) | 0x00100000
                        }
                    }
                }
            }
        }
    }
}
