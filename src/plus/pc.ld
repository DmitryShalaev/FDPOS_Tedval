SECTIONS {
  .pc 0x4305dce0 : { *(.pc_api) *(.text*) *(.rodata*) *(.data*) *(.bss*) *(COMMON) }
  /DISCARD/ : { *(.comment) *(.ARM.attributes) *(.note*) }
}
__aeabi_ldivmod = 0x4003453c;
__aeabi_uldivmod = 0x40034590;
ASSERT(ADDR(.pc) + SIZEOF(.pc) <= 0x4305f870, "PC module overlaps voltmeter")
