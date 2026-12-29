/* Two FFT consumers share a bounded Q6 -> float front end and a symmetric
   Hann window. Keep the existing transform, trace positions, tone correction
   tables, peak hold and touchscreen servicing inside the radix-2 loop. */
.syntax unified
.arm
.equ SYS_F, 0x40544e68
.equ FFT_F, 0x42e68668
.equ CH1_F, 0x42ac7cf4
.equ CH2_F, 0x42b29f44

.section .fft_input,"ax"
    push {r4-r6,lr}
    ldr r4,=SYS_F
    ldr r5,[r4,#0x7f8]
    cmp r5,#2048
    popne {r4-r6,pc}
    mov r6,#0
1:  add r0,r4,r6
    ldrb r1,[r0,#0x3e]
    cmp r1,#0
    ldrbne r1,[r0,#0x42]
    cmpne r1,#0
    beq 2f
    cmp r6,#0
    ldreq r1,=CH1_F
    ldrne r1,=CH2_F
    ldreq r2,=0x42e49eb4
    ldrne r2,=0x42e4deb4
    mov r0,r5
    ldr r3,[r4,#0x454]
    udiv ip,r3,r5
    bl real_input
2:  cmp r6,#0
    moveq r6,#0xc4
    beq 1b
    pop {r4-r6,pc}

/* r0 = transform length, r1 = Q6, r2 = floats, r3 = live samples,
   ip = requested stride. Subtract the measured DC before zero padding.
   At most 32768 unsigned halfwords are accumulated in r7. */
real_input:
    push {r4-r8,lr}
    movw r4,#51000
    cmp r3,r4
    movhi r3,#0
    cmp ip,#0
    moveq ip,#1
    mul r4,r0,ip
    subs r4,r3,r4
    bic r4,r4,#1
    addhs r1,r1,r4
    cmp r3,r0
    movhi r3,r0
    sub r4,r0,r3
    mov r5,r4,lsr #1
    sub r4,r4,r5
    mov r7,#0
    cmp r5,#0
    beq 1f
0:  str r7,[r2],#4
    subs r5,r5,#1
    bne 0b
1:  cmp r3,#0
    beq 4f
    cmp r0,#2048
    bhi pair_sum
    mov r6,r1
    mov r5,r3
    lsl ip,ip,#1
2:  ldrh r8,[r6],ip
    subs r5,r5,#1
    add r7,r7,r8
    bne 2b
    vmov s0,r7
    vmov s1,r3
    vcvt.f32.u32 s0,s0,#6
    vcvt.f32.u32 s1,s1
    vdiv.f32 s0,s0,s1
3:  ldrh r8,[r1],ip
    subs r3,r3,#1
    vmov s2,r8
    vcvt.f32.u32 s2,s2,#6
    vsub.f32 s2,s2,s0
    vstmia r2!,{s2}
    bne 3b
4:  cmp r4,#0
    popeq {r4-r8,pc}
    str r3,[r2],#4
    subs r4,r4,#1
    bne 4b
    pop {r4-r8,pc}
.ltorg

.section .fft_full_input,"ax"
    push {r4,lr}
    bl fft_axis
    pop {r4,lr}
    ldr r0,=FFT_F
    ldr r0,[r0,#0xf8]
    ldr r3,=SYS_F
    ldr r3,[r3,#0x454]
    cmp r0,#4096
    bxlo lr
    cmp r0,#32768
    bxhi lr
    tst r0,#1
    bxne lr
    cmp r3,r0
    movlo r3,#0
    ldr r1,=CH1_F
    ldr r2,=0x42d164b4
    mov ip,#1
    b real_input
.ltorg

/* For even N the DC and Fs/2 basis vectors are 1 and (-1)^i.
   Project both out before Hann by removing the even and odd means.
   In this branch there are N valid, contiguous samples and no padding.
   r7 starts at zero in real_input, r3 is the full (even) length. */
pair_sum:
    mov r6,r1
    mov r8,#0
    mov r5,r3
1:  ldrh r0,[r6],#2
    ldrh ip,[r6],#2
    add r7,r7,r0
    subs r5,r5,#2
    add r8,r8,ip
    bne 1b
    b pair_mean

.section .fft_run,"ax"
    push {r4-r8,lr}
    ldr r4,=SYS_F
    ldr r5,[r4,#0x7f8]
    cmp r5,#2048
    popne {r4-r8,pc}
    mov r6,#0
1:  add r0,r4,r6
    ldrb r1,[r0,#0x3e]
    cmp r1,#0
    ldrbne r1,[r0,#0x42]
    cmpne r1,#0
    beq 2f
    cmp r6,#0
    ldreq r1,=0x42e49eb4
    ldrne r1,=0x42e4deb4
    ldreq r7,=0x42e2db08
    ldrne r7,=0x42e31b08
    ldreq r8,=0x42e4beb4
    ldrne r8,=0x42e4feb4
    mov r0,r5
    mov r2,r7
    bl hann
    mov r0,r5
    mov r1,r7
    bl 0x400665a8
    mov r0,r7
    mov r1,r8
    lsr r2,r5,#1
    bl 0x40066538
2:  cmp r6,#0
    moveq r6,#0xc4
    beq 1b
    pop {r4-r8,pc}

/* w[i] = sin^2(pi*i/(N-1)), D[i] = w[i+1]-w[i].
   D[i+1] = D[i] + 4*w[1]*(0.5-w[i+1]). Use binary64 and mirror
   each pair to guarantee exactly equal weights at the two ends. */
hann:
    push {r4-r6,lr}
    mov r4,r0
    mov r5,r1
    mov r6,r2
    sub r3,r0,#1
    vmov s2,r3
    vcvt.f64.u32 d1,s2
    vldr d0,pi
    vdiv.f64 d0,d0,d1
    blx 0x40066534
    vmul.f64 d1,d0,d0
    vmov.f64 d2,#4.0
    vmul.f64 d2,d1,d2
    vmov.f64 d3,#0.5
    vsub.f64 d0,d0,d0
    mov r0,#0
    add r1,r5,r4,lsl #2
    add r2,r6,r4,lsl #3
    lsr r4,r4,#1
1:  vldmia r5!,{s8}
    vldmdb r1!,{s10}
    vcvt.f32.f64 s12,d0
    vadd.f64 d0,d0,d1
    vmov s9,r0
    vmov s11,r0
    vsub.f64 d7,d3,d0
    vmul.f32 s8,s8,s12
    vmul.f32 s10,s10,s12
    vmla.f64 d1,d2,d7
    subs r4,r4,#1
    vstmia r6!,{s8,s9}
    vstmdb r2!,{s10,s11}
    bne 1b
    pop {r4-r6,pc}
.balign 8
pi: .double 3.14159265358979323846
.ltorg

.section .fft_window,"ax"
    sub sp,sp,#8
    ldr r0,[r8,#0xf8]
    ldr r1,[r8,#0xf4]
    cmp r1,#3
    bhi 1f
    mov r2,#4096
    cmp r0,r2,lsl r1
    bne 1f
    ldr r1,=0x42d164b4
    ldr r2,=0x42befe74
    bl hann
    b 0x40060e74
1:  mov r0,#0
    strb r0,[r8,#4]
    b 0x40060fd8
.ltorg

pair_out:
    ldrh r0,[r1],#2
    ldrh ip,[r1],#2
    vmov s2,r0
    vmov s3,ip
    vcvt.f32.u32 s2,s2,#6
    vcvt.f32.u32 s3,s3,#6
    vsub.f32 s2,s2,s0
    vsub.f32 s3,s3,s1
    subs r3,r3,#2
    vstmia r2!,{s2,s3}
    bne pair_out
    pop {r4-r8,pc}

/* The magnitude pass has produced only the positive frequencies.
   Only the first N/2 bins exist. No log10(0) on empty bins. */
.section .fft_trace,"ax"
    push {r4-r8,lr}
    ldr r4,=SYS_F
    ldr r6,[r4,#0x7f8]
    cmp r6,#2048
    popne {r4-r8,pc}
    ldrh r8,[r4,#0xa]
    lsr r8,r8,#1
    mov r5,#0
1:  add r0,r4,r5
    ldrb r1,[r0,#0x3e]
    cmp r1,#0
    ldrbne r1,[r0,#0x42]
    cmpne r1,#0
    beq 4f
    cmp r5,#0
    ldreq r6,=0x42e4beb4
    ldrne r6,=0x42e4feb4
    ldreq r7,=0x42e5b010
    ldrne r7,=0x42e5c010
    mov r3,#1024
    push {r3,r4}
2:  vldmia r6!,{s0}
    vmov.f32 s1,#1.0
    vcmp.f32 s0,s1
    vmrs APSR_nzcv,fpscr
    movls r0,#0
    bls 3f
    vcvt.f64.f32 d0,s0
    blx 0x4005dad0
    vldr d2,trace_scale
    vmul.f64 d0,d0,d2
    vcvt.s32.f64 s0,d0
    vmov r0,s0
    cmp r0,r8
    movhi r0,r8
3:  sub r0,r8,r0
    strh r0,[r7],#2
    ldr r3,[sp]
    subs r3,r3,#1
    str r3,[sp]
    bne 2b
    pop {r3,r4}
4:  cmp r5,#0
    moveq r5,#0xc4
    beq 1b
    pop {r4-r8,pc}
.balign 8
trace_scale: .double 45.0
.ltorg

.section .fft_modulus,"ax"
    cmp r2,#0
    bxeq lr
1:  vldmia r0!,{s0,s1}
    vmul.f32 s0,s0,s0
    subs r2,r2,#1
    vmla.f32 s0,s1,s1
    vsqrt.f32 s0,s0
    vstmia r1!,{s0}
    bne 1b
    bx lr

/* Reset a malformed length selector before shifting or indexing a table. */
.section .fft_selector,"ax"
    ldr r0,[r8,#0xf4]
    cmp r0,#3
    movhi r0,#0
    strhi r0,[r8,#0xf4]
    mov r3,#4096
    lsl r3,r3,r0
    b 0x40061358

pair_mean:
    vmov s0,r7
    vmov s1,r8
    vmov s2,r3
    /* Q6 sum / (N/2) = Q5 sum / N. */
    vcvt.f32.u32 s0,s0,#5
    vcvt.f32.u32 s1,s1,#5
    vcvt.f32.u32 s2,s2
    vdiv.f32 s0,s0,s2
    vdiv.f32 s1,s1,s2
    b pair_out

.section .fft_axis,"ax"
    bl fft_axis
    pop {r4-r10,pc}
fft_axis:
    push {r4,lr}
    ldr r4,=FFT_F
    ldr r2,=SYS_F+0x538
    ldrd r0,r1,[r2]
    mov r2,#2000
    mov r3,#0
    bl 0x40034590
    cmp r1,#0
    ldreq r2,=500000000
    cmpeq r0,r2
    ldrhi r0,=500000000
    cmp r0,#0
    ldreq r0,=500000000
    mov r1,#0
    add r2,r4,#0x100
    mov r3,#0
    str r3,[r2]
    str r3,[r2,#4]
    strd r0,r1,[r2,#8]
    strd r0,r1,[r2,#16]
    lsr r0,r0,#1
    strd r0,r1,[r2,#24]
    pop {r4,pc}
.ltorg

.section .fft_cal,"ax"
    ldr pc,=fftCalibrate
.ltorg
.section .fft_adjust,"ax"
    blx fftCorrect
    b 0x40060fd8
.section .fft_levels,"ax"
    ldr pc,=fftLevels
.ltorg
.section .fft_pixels,"ax"
    ldr pc,=fftPixels
.ltorg

.section .fft_view,"ax"
    ldr pc,=fftView
.ltorg

/* Convert the just-computed Y before reading both markers. An aborted
   transform must not turn old data into a new waterfall row. */
.section .fft_current,"ax"
    ldr r0,=0x42e68bc7
    ldrb r1,[r0]
    cmp r1,#0
    bxne lr
    ldr r0,=0x42e68668
    ldrb r1,[r0,#4]
    cmp r1,#0
    bxeq lr
    push {r4,lr}
    bl 0x40061db0
    bl 0x40061a70
    bl 0x400621ec
    bl 0x4006053c
    bl 0x40062284
    pop {r4,lr}
    b 0x4006233c
.ltorg

.section .fft_pick,"ax"
    ldr pc,=fftPick
.ltorg

.section .fft_factory,"ax"
    ldr pc,=fftFactory
.ltorg

/* Preserve the current axes and history if acquisition failed. */
.section .fft_auto_frame,"ax"
    bl 0x40060fe8
    cmp r0,#0
    strbne r0,[r6,#5]
    blne 0x40060dc8
    b fftAutoDone

/* A stopped, valid spectrum may be redrawn without a new capture. */
.section .fft_live_frame,"ax"
    ldrb r0,[r4]
    ldrb r1,[r4,#4]
    ands r0,r0,r1
    bne 0x40062f20
    bl 0x40060fe8
    cmp r0,#0
    popeq {r4,pc}
    bl 0x40060dc8
    b fftDone

/* Reuse the now retired peak decimator, leaving its literals intact. */
.section .fft_done,"ax"
fftDone:
    ldrb r0,[r4,#4]
    cmp r0,#0
    popeq {r4,pc}
    blx fftHistory
    bl 0x40061f10
    b 0x40062f20
fftAutoDone:
    ldrb r0,[r6,#4]
    cmp r0,#0
    beq 0x40062e3c
    blx fftHistory
    bl 0x40061f10
    b 0x40062e3c

/* Touch coordinates can be outside the plot on either side. */
fftDrag:
    sub r2,r0,r2
    cmp r2,#0
    movlt r2,#0
    ldr r0,[r3,#0xb8]
    cmp r0,#0
    subne r0,r0,#1
    cmp r2,r0
    movhi r2,r0
    bx lr
/* Localized row 97 is success, row 101 is generic failure. Each
   descriptor uses 0x1a0 bytes, including the language-specific offsets. */
fftReport:
    cmp r0,#0
    addne r6,r6,#0x680
    movw r0,#0x335
    b 0x40056a04
.section .fft_report,"ax"
    b fftReport
.section .fft_drag1,"ax"
    bl fftDrag
.section .fft_drag2,"ax"
    bl fftDrag
