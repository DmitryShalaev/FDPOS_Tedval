/* FNIRSI measure_channel. The timing pass selects complete periods.
   All banks contribute samples at their original Q
   resolution. Accumulate before division and take a single square root. */
.syntax unified
.arm
.section .energy_entry,"ax"
    b valid_input
.section .energy_banks,"ax"
    ble 0x40034048
.section .energy_bounds,"ax"
    b minmax
.section .energy_peaks,"ax"
    /* Keep whole-code geometry for the stock trigger display. Save the
       unrounded extrema for crossing interpolation and voltages. */
    ldr r2,[r5,#0x1c0]
    ldrh r3,[r5,#0x20]
    mul r10,r2,r3
    ldr r11,[sp,#0xc8]
    mul r11,r11,r2
    ldrd r8,r9,[sp,#0xc0]
    ldr r6,[r4,#4]
    str r6,[sp,#0x38]
    str r0,[sp,#0x3c]
    udiv r7,r0,r2
    str r7,[r4]
    ldr r1,[r4,#8]
    udiv r1,r1,r2
    str r1,[r4,#8]
    ldr r1,[r4,#12]
    udiv r1,r1,r2
    str r1,[r4,#12]
    bl peak_voltage
    strd r0,r1,[sp,#0x80]
    ldr ip,[sp,#4]
    strd r0,r1,[ip]
    mov r0,r6
    ldr r2,[r5,#0x1c0]
    udiv r6,r6,r2
    str r6,[r4,#4]
    bl peak_voltage
    ldr ip,[sp,#4]
    strd r0,r1,[ip,#8]
    ldrd r2,r3,[sp,#0x80]
    subs r8,r2,r0
    sbc r9,r3,r1
    strd r8,r9,[ip,#0x28]
    b 0x40032ff8
.section .fast,"ax"
peak_voltage:
    sub r2,r0,r11
    umull r0,r1,r2,r8
    asr r3,r2,#31
    mla r1,r3,r8,r1
    mla r1,r9,r2,r1
    /* Divide signed microvolts, rounding symmetrically at the last bit. */
    asr r3,r1,#31
    eor r2,r3,r10,lsr #1
    sub r2,r2,r3
    adds r0,r0,r2
    adc r1,r1,r2,asr #31
    mov r2,r10
    mov r3,#0
    b 0x4003453c

minmax:
    add r2,r2,#20
    cmp r3,#4
    blo 0x40032f04
    tst r2,#3
    bne 0x40032f04
    /* r0 = 0, r1 = ~0. Compare independent unsigned halfwords using the
       GE bits. Fold the two lanes once, then let stock handle the tail. */
1:
    .rept 2
    ldr lr,[r2],#4
    usub16 ip,lr,r0
    sel r0,lr,r0
    usub16 ip,lr,r1
    sel r1,r1,lr
    .endr
    sub r3,r3,#4
    cmp r3,#4
    bhs 1b
    uxth lr,r0
    cmp lr,r0,lsr #16
    movlo lr,r0,lsr #16
    mov r0,lr
    uxth lr,r1
    cmp lr,r1,lsr #16
    movhi lr,r1,lsr #16
    mov r1,lr
    cmp r3,#0
    bne 0x40032f04
    b 0x40032f24

valid_input:
    cmp r0,#1
    bxhi lr
    ldr r1,=0x40544e68
    ldr r2,[r1,#0x7bc]
    /* The original count field is 32-bit. A corrupt high half must
       never turn a long or negative span into a different record. */
    lsrs r3,r2,#16
    bxne lr
    subs r2,r2,#20
    bxle lr
    ldr ip,[r1,#0x558]
    cmp ip,#1
    bxlo lr
    cmp ip,r2
    bxhi lr
    ldr r2,[r1,#0x1c0]
    cmp r2,#0
    bxeq lr
    cmp r2,#0x8000
    bxhi lr
    /* Reject corrupt scale/zero combinations before the wide MAC.
       (2^23 + 65535)^2 * 65535 fits in signed 64 bits. */
    add r3,r0,r0,lsl #1
    add r3,r1,r3,lsl #6
    ldr r3,[r3,#0x60]
    smull r2,ip,r3,r2
    cmp ip,r2,asr #31
    bxne lr
    cmp r2,#0
    rsblt r2,r2,#0
    cmp r2,#0x800000
    bxhi lr
    ldrh r2,[r1,#0x20]
    cmp r2,#0
    bxeq lr
    add r1,r1,r0,lsl #2
    ldr r2,[r1,#0x7b4]
    cmp r2,#0
    bxeq lr
    push {r0,r4-r11,lr}
    b 0x40032e10
.ltorg

/* sp+0x54 = bank index, +8 = bank stride in samples, +0x30 = base,
   +0x10 = data, +0xc8 = electrical zero. D8 is callee-saved by the
   stock prologue. Its low half carries the sample count across banks.
   +0xe8 and +0xf0 are the original zero-initialized accumulators. */
.section .energy,"ax"
    ldr ip,[sp,#8]
    ldr r1,[sp,#0x30]
    mla r1,ip,r3,r1
    ldr lr,[sp,#0x10]
    add lr,lr,r1,lsl #1
    ldr r0,=0x40544e68
    ldr r0,[r0,#0x1c0]
    ldr r1,[sp,#0xc8]
    mul r0,r1,r0
    ldr r1,[sp,#0x54]
    vmov r7,s16
    cmp r1,#0
    moveq r7,#0
    /* r2 is the matching edge at the start of the NEXT period, or
       the number of available samples. Both are exclusive endpoints. */
    /* In the no-period fallback the last column may be incomplete.
       Include just the banks with a remaining sample before the guard. */
    cmp r3,#0
    ldreq r4,[sp,#0x18]
    cmpeq r2,r4
    bne 2f
    ldr r4,=0x40544e68
    ldr r4,[r4,#0x7bc]
    uxth r4,r4
    sub r4,r4,#20
    mls r4,ip,r2,r4
    cmp r1,r4
    addlo r2,r2,#1
2:  subs r2,r2,r3
    ble 0x40034048
    add r7,r7,r2
    vmov s16,r7
    ldrd r4,r5,[sp,#0xe8]
    ldrd r8,r9,[sp,#0xf0]
    lsl ip,ip,#1
    b energy_bulk
scalar:
    ldrh r3,[lr],ip
    sub r3,r3,r0
    smlal r8,r9,r3,r3
    adds r4,r4,r3
    adc r5,r5,r3,asr #31
    subs r2,r2,#1
    bne scalar
totals:
    add r1,r1,#1
    str r1,[sp,#0x54]
    strd r4,r5,[sp,#0xe8]
    strd r8,r9,[sp,#0xf0]
    ldr r3,[sp,#0x74]
    add r3,r3,#2
    str r3,[sp,#0x74]
    ldr r3,[sp,#8]
    cmp r1,r3
    blt 0x400331bc

    ldr r2,[sp,#0x78]
    ldr r4,[sp,#0x14]
    sdiv r3,r2,r3
    str r3,[r4,#0x10]
    /* Convert the 64-bit totals once. Units for both output fields are
       microvolts. Keep double precision through the final rounding. */
    ldrd r0,r1,[sp,#0xf0]
    blx 0x4003a5d8
    vmov d0,r0,r1
    vmov s2,r7
    vcvt.f64.u32 d1,s2
    vdiv.f64 d0,d0,d1
    vsqrt.f64 d8,d0
    ldrd r0,r1,[sp,#0xc0]
    blx 0x4003a5d8
    vmov d0,r0,r1
    ldr ip,=0x40544e68
    ldrh r2,[ip,#0x20]
    ldr r3,[ip,#0x1c0]
    mul r2,r2,r3
    vmov s2,r2
    vcvt.f64.u32 d1,s2
    vdiv.f64 d0,d0,d1
    vmul.f64 d8,d8,d0
    vmov.f64 d2,#0.5
    vadd.f64 d2,d8,d2
    vmov.f64 d8,d0
    vmov r0,r1,d2
    blx 0x4003df94
    ldr r4,[sp,#4]
    strd r0,r1,[r4,#0x18]
    ldrd r0,r1,[sp,#0xe8]
    blx 0x4003a5d8
    vmov d0,r0,r1
    vmov s2,r7
    vcvt.f64.u32 d1,s2
    vdiv.f64 d0,d0,d1
    vmul.f64 d0,d8,d0
    vmov.f64 d2,#0.5
    vcmp.f64 d0,#0
    vmrs APSR_nzcv,fpscr
    vneglt.f64 d2,d2
    vadd.f64 d0,d0,d2
    vmov r0,r1,d0
    blx 0x4003df94
    strd r0,r1,[r4,#0x10]
    ldrd r6,r7,[sp,#0x58]
    b 0x40033700
.ltorg

/* Multi-bank samples are separated by an arbitrary stride. Keep all bits
   of every signed difference, including when the electrical zero lies
   outside the 16-bit range. No speculative load past the exclusive end. */
.section .fast,"ax"
energy_bulk:
    cmp ip,#2
    beq contiguous
strided:
    cmp r2,#4
    blo scalar
1:
    .rept 4
    ldrh r3,[lr],ip
    sub r3,r3,r0
    smlal r8,r9,r3,r3
    adds r4,r4,r3
    adc r5,r5,r3,asr #31
    .endr
    sub r2,r2,#4
    cmp r2,#4
    bhs 1b
    cmp r2,#0
    bne scalar
    b totals

/* For a single bank, XOR converts the unsigned samples to signed lanes
   x = sample - 32768. The sample count is at most 65515, so sum(x) and
   count*z each fit s32 when z=32768-zero and 0 <= zero <= 65535.
   The offset is restored once using sum((x+z)^2) = sum(x^2) + 2*z*sum(x)
   + z*(count*z). Combine only in 64 bits. Keep partial groups scalar. */
contiguous:
    cmp r2,#16
    blo strided
    lsrs r3,r0,#16
    bne strided
    tst lr,#1
    bne strided
    tst lr,#2
    beq 1f
    ldrh r3,[lr],#2
    sub r3,r3,r0
    smlal r8,r9,r3,r3
    adds r4,r4,r3
    adc r5,r5,r3,asr #31
    sub r2,r2,#1
1:  push {r1,r6,r10,r11}
    bic r1,r2,#7
    movw r6,#0x8000
    movt r6,#0x8000
    movw r10,#1
    movt r10,#1
    mov r11,#0
2:
    .rept 4
    ldr r3,[lr],#4
    eor r3,r3,r6
    smlad r11,r3,r10,r11
    smlald r8,r9,r3,r3
    .endr
    sub r2,r2,#8
    cmp r2,#8
    bhs 2b
    rsb r6,r0,#32768
    mul r10,r6,r1
    smlal r8,r9,r6,r10
    smlal r8,r9,r6,r11
    smlal r8,r9,r6,r11
    adds r4,r4,r10
    adc r5,r5,r10,asr #31
    adds r4,r4,r11
    adc r5,r5,r11,asr #31
    pop {r1,r6,r10,r11}
    cmp r2,#0
    bne scalar
    b totals

#include "timing.inc"
