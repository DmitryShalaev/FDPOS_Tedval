/* Extents exclude the original shared literal pools. */
SECTIONS {
  .drawline 0x4002a55c : { *(.drawline) }
  .flags 0x40037c44 : { *(.flags) *(.slope) *(.choice) }
  .rows 0x40037ed4 : { *(.readouts) *(.degrees) *(.angle) *(.boxes) }
  .cursor 0x400381e8 : { *(.cursors) *(.interpolate) }
  .scale 0x40038788 : { *(.plot) *(.waiten) }
  .level 0x40038c08 : { *(.level) *(.take) *(.value) *(.guides) }
  .hertz 0x40038e48 : { *(.hertz) *(.fmt_data) *(.transfer) *(.energy) }
  .point 0x4003963c : { *(.measure) }
  .dft 0x40039918 : { *(.project) }
  .cal 0x40039c08 : { *(.calpoint) *(.lookup) *(.advance) }
  .phase_bin 0x40039f20 : { *(.phase_bin) }
  .phase_ref 0x40039f88 : { *(.phase_ref) }
  .phase_guard 0x4003a130 : { *(.phase_guard) *(.phase_distance) }
  .extra 0x40048c88 : { *(.extra) *(.sweep) }
  .pages 0x4004597c : { *(.pages) *(.reference) *(.text*) *(.rodata*) }
  .unsupported : { *(.data*) *(.bss*) *(COMMON) }
  /DISCARD/ : { *(.comment) *(.ARM.attributes) *(.note*) }
}
ASSERT(ADDR(.pages) + SIZEOF(.pages) <= 0x40046680, "T4 gate overlap")
ASSERT(SIZEOF(.cursor) <= 388, "cursor overlap")
ASSERT(ADDR(.flags) + SIZEOF(.flags) <= 0x40037ed4, "flag overlap")
ASSERT(ADDR(.drawline) + SIZEOF(.drawline) <= 0x4002a59c, "caption hook overlap")
ASSERT(SIZEOF(.rows) <= 760, "rows overlap")
ASSERT(SIZEOF(.scale) <= 464, "scale overlap")
ASSERT(ADDR(.level) + SIZEOF(.level) <= 0x40038dac, "level overlap")
ASSERT(ADDR(.hertz) + SIZEOF(.hertz) <= 0x40039238, "frequency overlap")
ASSERT(SIZEOF(.point) <= 672, "point overlap")
ASSERT(SIZEOF(.dft) <= 744, "DFT overlap")
ASSERT(ADDR(.cal) + SIZEOF(.cal) <= 0x40039eac, "calibration overlap")
ASSERT(ADDR(.phase_bin) + SIZEOF(.phase_bin) <= 0x40039f40, "phase bin overlap")
ASSERT(ADDR(.phase_ref) + SIZEOF(.phase_ref) <= 0x40039fb8, "phase reference overlap")
ASSERT(ADDR(.phase_guard) + SIZEOF(.phase_guard) <= 0x4003a1a8, "phase guard overlap")
ASSERT(ADDR(.extra) + SIZEOF(.extra) <= 0x40048e00, "caption overlap")
ASSERT(SIZEOF(.unsupported) == 0, "orphan data")
