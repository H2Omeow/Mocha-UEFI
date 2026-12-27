/* QEMU virt addresses, NOT Tegra physical addresses. Code, reset data, three isolated fixture pages. */
ENTRY(_start)
PHDRS { boot PT_LOAD FLAGS(5); dispatch PT_LOAD FLAGS(5); guards PT_LOAD FLAGS(5); }
SECTIONS {
  . = 0x40200000;
  .boot : { *(.boot) *(.text) } :boot
  . = 0x40f00000;
  .dispatch : { *(.lab_reset) } :dispatch
  . = 0x41100000;
  .guards : { *(.lab_guards) } :guards
  /DISCARD/ : { *(.note*) *(.ARM.attributes) }
}
