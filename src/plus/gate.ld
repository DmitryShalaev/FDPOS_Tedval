/* Same signed division routine as the verified Math image. */
__aeabi_ldivmod = 0x4003453c;
stock_present = 0x4003442c;
SECTIONS{
 .gate 0x40046680 : { *(.hooks) *(.text*) *(.rodata*) *(.data*) *(.bss*) *(COMMON) }
 /DISCARD/ : { *(.comment) *(.ARM.attributes) *(.note*) }
}
ASSERT(ADDR(.gate)+SIZEOF(.gate)<=0x40047800,"overlap T3 strings")
