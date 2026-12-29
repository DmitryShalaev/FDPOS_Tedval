/* ARM measure_channel stack frame. The acquisition writes one contiguous
   Q6 array. 0x558 samples share a displayed column; visiting each Nth
   sample separately aliases narrow pulses. Process the entire interval
   once, from raw index 10 to count-10 (exclusive). The longest possible
   span is 65515 Q15 sample periods and fits in a signed word. */
.section .timing_edges,"ax"
    mov r0,#10
    str r0,[sp,#0x30]          /* energy base */
    ldr r1,[sp,#8]
    str r1,[sp,#0x1c]          /* samples per display column */
    mov r1,#1
    str r1,[sp,#8]             /* unit stride for the energy pass */
    /* Keep a trigger strictly between the two extrema on its channel.
       For the other channel or a level at a rail use the exact midpoint.
       Work at twice the input precision to preserve half-code midpoints. */
    ldr r0,=0x40544e68
    ldr r5,[r0,#0x7bc]
    uxth r5,r5
    sub r5,r5,#20
    str r5,[sp,#0x18]
    ldrd r6,r7,[sp,#0x38]
    sub r1,r7,r6
    lsl r1,r1,#1
    str r1,[sp,#0x28]          /* full excursion x 2 */
    add r2,r6,r7
    ldrb r1,[r0,#0x27c]
    ldrb ip,[sp,#0x100]
    cmp r1,ip
    beq select_level
    b midpoint
manual_level:
    add ip,r0,#0x200
    ldrsh r1,[ip,#0x7e]
    ldr ip,[r0,#0x1c0]
    mul r1,ip,r1
    cmp r1,r6
    ble outside
    cmp r1,r7
    movlt r2,r1,lsl #1
    blt midpoint
outside:
    /* A triggered DPO segment with a centred trigger must contain its
       level. Never recenter on the ripple of an unrelated plateau.
       Preserve midpoint fallback for the other input, AUTO timeouts
       and for an intentionally displaced horizontal window. */
    ldrb ip,[r0,#0x279]        /* FPGA register 24 bit 0 */
    cmp ip,#0
    beq midpoint
    bl timing_segmented
    bls midpoint
    ldr ip,[r0,#0x570]
    cmp ip,#0
    ldreq ip,[r0,#0x574]
    cmpeq ip,#0
    beq partial
midpoint:
    /* Confirm a crossing after 1/10 of the smaller excursion. Matching
       both polarities rejects chatter without blanking narrow pulses. */
    sub r3,r2,r6,lsl #1
    rsb ip,r2,r7,lsl #1
    cmp r3,ip
    movhi r3,ip
    mov ip,#10
    udiv r3,r3,ip
    cmp r3,#0
    moveq r3,#1
    ldr r1,[r0,#0x1c0]
    ldr ip,[sp,#0x14]
    ldr ip,[ip,#24]             /* AutoSet gate, in display pixels */
    mul ip,r1,ip
    lsl ip,ip,#1
    /* For a manual trigger very close to a rail, a ring on one edge
       may cross the level several times. A negative gate marks this
       case only. Leave the positive AutoSet gate unchanged. */
    ldr lr,[sp,#0x28]
    cmp ip,#0
    cmpeq r3,lr,lsr #6
    movlo ip,lr,lsr #2
    rsblo ip,ip,#0
    str ip,[sp,#0x2c]
    cmp lr,r1,lsl #3            /* at most four pixels peak-to-peak */
    movhi lr,#0
    str lr,[sp,#0x40]
    mvn r1,#0
    str r1,[sp,#0x38]           /* shortest rising period */
    str r1,[sp,#0x68]           /* shortest falling period */
    mov r1,#0
    str r1,[sp,#0x3c]           /* longest rising period */
    str r1,[sp,#0x6c]           /* longest falling period */
    ldr r0,[sp,#0x74]          /* current input sample */
    mov r4,#0                  /* sample index */
    mov r6,#0                  /* confirmed crossings */
    mov r7,#0                  /* last crossing */
    mov r8,#0                  /* positive time */
    mov r10,#1                 /* looking for a rising edge */
initial:
    ldrh ip,[r0]
    rsb ip,r2,ip,lsl #1
    cmn ip,r3
    movle r1,ip
    ble seek
    cmp ip,r3
    mvnge r10,#0
    rsbge r1,ip,#0
    bge seek
    add r4,r4,#1
    add r0,r0,#2
    cmp r4,r5
    blo initial
    b partial
seek:
    add r4,r4,#1
    cmp r4,r5
    bhs finish_record
    ldrh ip,[r0,#2]!
    rsb ip,r2,ip,lsl #1
    mul r11,ip,r10
    cmp r11,r1
    movlt r1,r11
    cmp r11,#0
    blt seek
    /* The previous sample lies strictly on the opposite side.
       Q15 interpolation uses a nonzero unsigned difference <= 131070.
       Both the shifted numerator and the rounding term fit u32. */
    ldrh ip,[r0,#-2]
    sub ip,r2,ip,lsl #1
    mul ip,r10,ip
    add lr,r11,ip
    /* A direct step between the two rails contains no intermediate
       amplitudes. Keep its transition halfway between samples even
       with a noncentral trigger. Interpolate resolved slopes. */
    ldr r9,[sp,#0x28]
    cmp lr,r9
    moveq ip,#16384
    beq position
    lsl ip,ip,#15
    add ip,ip,lr,lsr #1
    udiv ip,ip,lr
position:
    sub lr,r4,#1
    add r9,ip,lr,lsl #15
    b check
pending:
    add r4,r4,#1
    cmp r4,r5
    bhs finish_record
    ldrh ip,[r0,#2]!
    rsb ip,r2,ip,lsl #1
    mul r11,ip,r10
    cmp r11,#0
    blt seek                    /* unconfirmed bounce */
check:
    cmp r11,r3
    blt pending
    cmp r6,#0
    streq r9,[sp,#0x44]
    streq r10,[sp,#0x48]        /* first polarity */
    beq accepted
    cmp r6,#1
    streq r9,[sp,#0x4c]
    beq width
    ldr ip,[sp,#0x50]
    sub ip,r9,ip
    cmp r10,#0
    addgt lr,sp,#0x38
    addlt lr,sp,#0x68
    str r0,[sp,#0x70]
    ldr r0,[lr]
    cmp ip,r0
    strlo ip,[lr]
    ldr r0,[lr,#4]
    cmp ip,r0
    strhi ip,[lr,#4]
    ldr r0,[sp,#0x70]
width:
    cmp r10,#0
    sublt ip,r9,r7
    addlt r8,r8,ip              /* rising to falling */
accepted:
    /* AutoSet (0x4004ce24) requires six transitions with sufficient
       swing. Test each excursion against the gate set at 0x4004cdac,
       not just the global max and min of the whole record. */
    ldr ip,[sp,#0x2c]
    cmp ip,#0
    beq next_edge
    bmi check_swing
    cmp r6,#0
    beq next_edge
    ldr lr,[sp,#0x34]
    sub lr,lr,r1
    cmp lr,ip
    ldrhs lr,[sp,#0x78]
    addhs lr,lr,#1
    strhs lr,[sp,#0x78]
next_edge:
    rsb r1,r1,#0
    str r1,[sp,#0x34]
    rsb r1,r11,#0
    str r7,[sp,#0x50]           /* penultimate edge */
    mov r7,r9
    add r6,r6,#1
    rsb r10,r10,#0
    b seek

finish_record:
    cmp r6,#3
    blo partial
    /* Suppress small, irregular excursions at a noisy DC level. A weak
       but periodic input can still be measured. Require two complete
       periods with longest same-polarity interval <= 4/3 shortest. */
    ldr ip,[sp,#0x40]
    cmp ip,#0
    beq large_signal
    cmp r6,#5
    blo partial
    ldrd r0,r1,[sp,#0x38]
    ldrd r2,r3,[sp,#0x68]
    cmp r0,r2
    movhi r0,r2
    cmp r1,r3
    movlo r1,r3
    sub r1,r1,r0
    adds r1,r1,r1,lsl #1
    bcs partial
    cmp r1,r0
    bhi partial
    b regular
large_signal:
    /* A large Vpp can result from sparse spikes on DC. With at least
       two intervals per polarity, reject extreme dispersion only if
       BOTH vary by more than 2:1. One regular edge suffices for PWM.
       Shifting the larger value avoids overflowing a long Q15 span. */
    cmp r6,#6
    blo regular
    ldrd r0,r1,[sp,#0x38]
    cmp r0,r1,lsr #1
    bhs regular
    ldrd r0,r1,[sp,#0x68]
    cmp r0,r1,lsr #1
    blo partial
regular:
    ldr ip,[sp,#0x2c]
    cmp ip,#0
    bmi check_coverage
swing_ok:
    streq r6,[sp,#0x78]
    /* With two intervals on each side, compare their dispersion. */
    ldr r3,[sp,#0x44]
    b select_period
span:
    sub ip,r7,r3
    cmp r8,ip
    bhs partial
    cmp r8,#0
    beq partial
    sub r6,r6,#1
    lsr r6,r6,#1
    /* A periodic input with one observed cycle has less than one
       incomplete period at each end. Reject an isolated pair of
       spikes in a much longer record. 1.5*span fits unsigned Q15. */
    add r0,ip,ip,lsr #1
    cmp r6,#1
    bne repeated
    cmp r0,r5,lsl #14
    addhs r0,ip,#32768
    cmphs r0,r4
    blo partial
repeated:
    /* Raw Q6 positions may have been digitally upsampled. Require a
       period of at least two ADC samples, independent of display zoom.
       SYS+55c is 10000 * Q6 rate / ADC rate. Compare in u64. */
    ldr r0,=0x40544e68
    ldr r1,[r0,#0x55c]
    movw r2,#10000
    cmp r1,r2
    movlo r1,r2
    lsl r0,r6,#16
    umull r4,r5,r0,r1
    umull r0,r1,ip,r2
    cmp r1,r5
    cmpeq r0,r4
    blo partial
    str r6,[sp,#0x20]
    str ip,[sp,#0x58]
    str r8,[sp,#0x5c]
    /* DC and RMS retain unsmoothed sample values, exclusive of the
       matching edge at the start of the next cycle. */
    movw r0,#32767
    add r2,r7,r0
    add r3,r3,r0
    lsr r2,r2,#15
    lsr r3,r3,#15
    cmp r2,r3
    bhi 0x4003357c
partial:
    mov r3,#0
    str r3,[sp,#0x20]
    str r3,[sp,#0x78]
    ldr r2,[sp,#0x18]
    b 0x4003357c
.ltorg

/* A PWM carrier can be locked to either edge. A complete period of
 * the other polarity may still be long or short by nearly a cycle.
 * The stack already holds the period extrema for the noise check.
 * Trim at most one edge on each side and subtract only whole HIGH
 * intervals removed from the sum. The retained boundaries also select
 * the exact DC/RMS sample window below. */
.section .timing_select,"ax"
select_period:
    /* Longest uncovered tail, measured from either polarity before
       trimming. For a single period allow a one-sample uncertainty.
       r4 (the search index) is dead until the physical rate check. */
    sub r4,r5,#1
    rsb r4,r7,r4,lsl #15
    cmp r4,r3
    movlo r4,r3
    cmp r6,#6
    blo short_train
    ldrd r0,r1,[sp,#0x38]      /* rising min, max */
    ldrd r10,r11,[sp,#0x68]    /* falling min, max */
    sub r1,r1,r0
    sub r11,r11,r10
    cmp r1,r11
    beq short_train
    movlo r9,#1
    mvnhi r9,#0
choose_start:
    ldr ip,[sp,#0x48]          /* first edge */
    cmp ip,r9
    beq selected_start
    ldr r0,[sp,#0x4c]
    cmp ip,#0
    subgt r8,r8,r0
    addgt r8,r8,r3
    mov r3,r0
    sub r6,r6,#1
selected_start:
    tst r6,#1
    bne span
    ldr r0,[sp,#0x50]
    cmp r9,#0
    subgt r8,r8,r7
    addgt r8,r8,r0
    mov r7,r0
    b span
short_train:
    /* Keep the longer train on ties. For equal counts retain the
       factory preference for rising-on-rising. */
    tst r6,#1
    bne span
    mov r9,#1
    b choose_start

/* Convert once for the full record. Missing periods must not dilute
   the measured duration or produce a fictitious 100% duty reading. */
.section .timing,"ax"
    ldr r4,[sp,#4]
    ldr r5,[sp,#0x20]           /* count of full cycles */
    ldr r6,[sp,#0x64]
    ldr ip,=0x40544e68
    ldrh r7,[ip,#0x1c]          /* pixels per division */
    ldr ip,[sp,#0x1c]
    mul r7,ip,r7                /* samples per division, including banks */
    cmp r5,#0
    cmpne r7,#0
    beq empty_timing
    ldrd r0,r1,[r6,#56]         /* timebase ps/div, signed positive */
    cmp r1,#0
    blt empty_timing
    orrs ip,r0,r1
    beq empty_timing
    blx 0x4003a5d8
    vmov d0,r0,r1
    lsl r5,r5,#15
    vmov s2,r5
    vmov s4,r7
    vcvt.f64.u32 d1,s2
    vcvt.f64.u32 d2,s4
    vmul.f64 d1,d1,d2
    vdiv.f64 d0,d0,d1
    ldrd r0,r1,[sp,#0x58]
    vmov s2,r0
    vmov s4,r1
    vcvt.f64.u32 d1,s2
    vcvt.f64.u32 d2,s4
    vmul.f64 d3,d0,d1           /* period before rounding */
    vmul.f64 d4,d0,d2           /* high width before rounding */
    vmov.f64 d7,#0.5
    vcmp.f64 d3,d7
    vmrs APSR_nzcv,fpscr
    blo empty_timing
    vldr d5,limit_ticks
    vcmp.f64 d3,d5
    vmrs APSR_nzcv,fpscr
    bhs empty_timing
    vldr d5,milli
    vdiv.f64 d5,d5,d3
    movw r2,#10000
    vmov s12,r2
    vcvt.f64.u32 d6,s12
    vmul.f64 d6,d6,d2
    vdiv.f64 d6,d6,d1
    vadd.f64 d3,d3,d7
    vadd.f64 d4,d4,d7
    vadd.f64 d5,d5,d7
    vadd.f64 d6,d6,d7
    vcvt.u32.f64 s12,d6
    vmov r0,s12
    mov r1,#0
    strd r0,r1,[r4,#80]
    sub r0,r2,r0
    strd r0,r1,[r4,#88]
    b output_timing
empty_timing:
    mov r0,#0
    mov r1,#0
    strd r0,r1,[r4,#48]
    strd r0,r1,[r4,#56]
    strd r0,r1,[r4,#64]
    strd r0,r1,[r4,#72]
    strd r0,r1,[r4,#80]
    strd r0,r1,[r4,#88]
    b 0x40033cf0
limit_ticks:
    .double 9223372036854775808.0
milli:
    .double 1000000000000000.0
.ltorg

/* Confirm one pair of completed excursions spanning at least Vpp/4.
   Ignore the initial partial excursion, which may be the step itself.
   Once confirmed, subsequent edges take the usual fast path. */
check_swing:
    cmp r6,#2
    blo next_edge
    ldr lr,[sp,#0x34]
    sub lr,lr,r1
    cmn lr,ip
    movhs lr,#0
    strhs lr,[sp,#0x2c]
    b next_edge
check_coverage:
    /* Keep a sustained small signal on a step. An isolated packet of
       ripple must not replace DC/RMS of the full acquisition. */
    ldr lr,[sp,#0x44]
    sub lr,r7,lr
    cmp lr,r5,lsl #14
    blo partial
    cmp r6,r6
    b swing_ok

/* The full voltmeter recentres both inputs independently of the Y-T
   trigger level. A manual threshold right on the zero rail can otherwise
   hide a slow input from its range check. Never alter the trigger itself. */
select_level:
    ldr ip,=0x430606dc          /* VMODE */
    ldr ip,[ip]
    cmp ip,#2
    bne manual_level
    b midpoint
.ltorg

/* Cross the original literal pool without overwriting it. The stock
   converter truncates double to int64. Form T- as T minus T+ to keep
   complementarity after rounding even at the shortest timebase. */
.section .timing_output,"ax"
output_timing:
    vstr d3,[sp,#0x38]
    vstr d4,[sp,#0x40]
    vmov r0,r1,d5
    blx 0x4003df94
    strd r0,r1,[r4,#48]
    ldrd r0,r1,[sp,#0x38]
    blx 0x4003df94
    strd r0,r1,[r4,#56]
    ldrd r0,r1,[sp,#0x40]
    blx 0x4003df94
    strd r0,r1,[r4,#64]
    ldrd r2,r3,[r4,#56]
    subs r2,r2,r0
    sbc r3,r3,r1
    strd r2,r3,[r4,#72]
    b 0x40033cf0
