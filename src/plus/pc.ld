SECTIONS {
  .pc 0x4305dce0 : { *(.pc_api) *(.text*) *(.rodata*) *(.data*) *(.bss*) *(COMMON) }
  /DISCARD/ : { *(.comment) *(.ARM.attributes) *(.note*) }
}
/* Native GEN code. Entry is checked by base_fixes.ld and the ISO packer. */
gen_channel = 0x4004e201;
__aeabi_ldivmod = 0x4003453c;
__aeabi_uldivmod = 0x40034590;
ASSERT(ADDR(.pc) + SIZEOF(.pc) <= 0x4305f360, "PC module overlaps sync")
