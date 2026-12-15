/* Extents exclude the original shared literal pools. */
SECTIONS {
  .rows 0x40037ed4 : { *(.readouts) *(.degrees) *(.angle) *(.calpoint) }
  .cursor 0x400381e8 : { *(.cursors) *(.interpolate) *(.advance) }
  .scale 0x40038788 : { *(.plot) *(.drawline) }
  .point 0x4003963c : { *(.measure) *(.value) }
  .dft 0x40039918 : { *(.project) *(.take) }
  .lookup 0x4003a130 : { *(.lookup) }
  .pages 0x4004597c : { *(.pages) *(.text*) *(.rodata*) }
  .unsupported : { *(.data*) *(.bss*) *(COMMON) }
  /DISCARD/ : { *(.comment) *(.ARM.attributes) *(.note*) }
}
ASSERT(ADDR(.pages) + SIZEOF(.pages) <= 0x40046680, "T4 gate overlap")
ASSERT(SIZEOF(.cursor) <= 388, "cursor overlap")
ASSERT(SIZEOF(.rows) <= 760, "rows overlap")
ASSERT(SIZEOF(.scale) <= 464, "scale overlap")
ASSERT(SIZEOF(.point) <= 672, "point overlap")
ASSERT(SIZEOF(.dft) <= 744, "DFT overlap")
ASSERT(SIZEOF(.lookup) <= 120, "calibration lookup overlap")
ASSERT(SIZEOF(.unsupported) == 0, "orphan data")
