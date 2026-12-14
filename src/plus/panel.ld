SECTIONS{
 .panel 0x43054d30 : { *(.api) *(.text*) *(.rodata*) *(.data*) *(.bss*) *(COMMON) }
 /DISCARD/ : { *(.comment) *(.ARM.attributes) *(.note*) }
}
ASSERT(ADDR(.panel)+SIZEOF(.panel)<=0x4305ae74,"panel overflow")
