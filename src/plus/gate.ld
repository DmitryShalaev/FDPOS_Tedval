SECTIONS{
 .gate 0x40046680 : { *(.hooks) *(.text*) *(.rodata*) *(.data*) *(.bss*) *(COMMON) }
 /DISCARD/ : { *(.comment) *(.ARM.attributes) *(.note*) }
}
ASSERT(ADDR(.gate)+SIZEOF(.gate)<=0x40047800,"overlap T3 strings")
