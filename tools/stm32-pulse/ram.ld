/* Blue Pill F103C8. Deliberately no FLASH output region. */
ENTRY(Reset_Handler)
MEMORY {
    SRAM (rwx) : ORIGIN = 0x20000000, LENGTH = 16K
    BUS (rw) : ORIGIN = 0x20004000, LENGTH = 2K
    MAIL (rw) : ORIGIN = 0x20004800, LENGTH = 256
    STACK (rw) : ORIGIN = 0x20004900, LENGTH = 1792
}
SECTIONS {
    .vectors : { KEEP(*(.vectors)) } > SRAM
    .text : { *(.text*) *(.rodata*) *(.data*) } > SRAM
    .bss (NOLOAD) : { *(.bss*) *(COMMON) } > SRAM
    .bus (NOLOAD) : { KEEP(*(.pulsebus)) } > BUS
    .mailbox (NOLOAD) : { KEEP(*(.mailbox)) } > MAIL
    /DISCARD/ : { *(.ARM.attributes) *(.comment) *(.note*) *(.ARM.exidx*) }
}
ASSERT(SIZEOF(.vectors) == 64, "bad vectors")
ASSERT(SIZEOF(.bss) == 0, "no C startup")
ASSERT(SIZEOF(.bus) == 1280, "unexpected DMA word count")
ASSERT(SIZEOF(.mailbox) == 32, "bad mailbox")
