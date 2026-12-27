/* Addresses here are within the synthetic virt machine's 64 MiB RAM. */
ENTRY(_start)
SECTIONS
{
    . = 0x40010000;
    .boot : { *(.boot) }
    . = 0x40800000;
    .image : { *(.image) }
    /DISCARD/ : { *(.comment) *(.note*) }
}
