/* All public entries retain the factory ARM ABI. Interior code lives in
   the former interpolation regions, including the old spline workhorse. */
.syntax unified
.arm

.macro bridge section, target
.section .re_\section,"ax"
    ldr pc,=\target
    .ltorg
.endm

bridge margin, align_margin
bridge coarse, align_coarse
bridge fine, align_fine

/* Do not stretch every half cycle to the strongest peak. This erased
   amplitude modulation and generated spurious spectral components. */
.section .re_level,"ax"
    bx lr

/* Normalized polyphase coefficients require no startup sine table. */
.section .re_init,"ax"
    nop

/* Pan and magnification use one continuous projection. Avoid the second
   integer clipping by z which shortened noninteger time scales. */
.section .re_clip,"ax"
    b 0x4003bcd0

bridge pan, project_trace
bridge window, project_math
bridge capture, project_capture

/* The factory call at 0x373F8 is inside a two-word save frame. A
   completely off-screen or one-point selection cannot make a CAP file.
   Do not reserve a record or publish an index for an empty selection. */
.section .re_append,"ax"
    bl capture_append
.section .re_guard,"ax"
capture_append:
    ldr ip,=0x40544e68 + 0x3da53c
    ldr ip,[ip]
    cmp ip,#2
    bhs 0x40036de4
    add sp,sp,#4
    pop {pc}
    .ltorg
.section .re_zoom,"ax"
    bx lr

/* Convert exactly the valid extent. 0x4005f778 itself still takes an
   inclusive last distance, as required by its direct callers. */
.section .re_whole,"ax"
    mov r1,#0
    ldr pc,=project_span
    .ltorg
.section .re_slice,"ax"
    mov r1,#1
    ldr pc,=project_span
    .ltorg

bridge linear, expand_linear
bridge acquire, expand_acquisition
bridge spline, expand_spline
bridge sinc, expand_sinc

/* Q23 phase row. LDM for fixed coefficients, unsigned halfword loads
   for either alignment of the original ADC. All rows have 4k taps. */
.section .re_dot,"ax"
.global phase_dot
.type phase_dot,%function
phase_dot:
    push {r4-r8,lr}
    mov ip,#0x400000
    mov r3,#0
1:  ldm r1!,{r4-r7}
    ldrh r8,[r0],#2
    smlal ip,r3,r4,r8
    ldrh r8,[r0],#2
    smlal ip,r3,r5,r8
    ldrh r8,[r0],#2
    smlal ip,r3,r6,r8
    ldrh r8,[r0],#2
    smlal ip,r3,r7,r8
    subs r2,r2,#4
    bne 1b
    lsr r0,ip,#23
    orr r0,r0,r3,lsl #9
    usat r0,#16,r0
    pop {r4-r8,pc}
.size phase_dot,.-phase_dot
