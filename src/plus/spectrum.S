/* DPOS350P FFT display. Keep the transform, vertical colour table
   and native marker coordinates separate from the caption. */
.syntax unified
.arm

.section .fft_caption,"ax"
    b fft_caption

/* An absolute level uses dBmV. Subtracting the levels cancels the 1 mV
   reference. Use the existing dB formatter for the difference alone. */
.section .fft_delta_units,"ax"
    bl 0x40038dac
.section .fft_delta_name,"ax"
    .asciz "dC "

/* Max and Auto measure the whole capture, independent of the viewport.
   A global maximum outside it must be distinguishable from a local peak.
   At either projected endpoint, less than 2.5 bins of separation makes
   a single-tone interpretation unsafe (in particular, a PWM harmonic
   can sit inside the main lobe). Never claim a precise peak there. */
.section .fft_peak_msg,"ax"
    b fftQuality
.section .fft_peak_guard,"ax"
fftQuality:
    ldr r2,=0x400902c0            /* stock Max label */
    ldr r1,[r4,#0xf8]
    cmp r1,#4096
    blo 0x40062a78
    ldr r0,[r4,#8]
    ldr r3,[r4,#0x108]           /* Fs/2 <= 500 MHz */
    add ip,r3,r3,lsl #2
    udiv ip,ip,r1
    sub r3,r3,r0
    cmp r0,ip
    cmphi r3,ip
    bls fftUnresolved
    ldr r1,[r4,#0x120]
    ldr r3,[r4,#0x128]
    cmp r0,r1
    cmphs r3,r0
    bhs 0x40062a78
    ldr r1,=0x40545614
    ldrb r1,[r1]
    cmp r1,#3
    ldreq r2,=fftOutsideRu
    ldrne r2,=fftOutsideEn
    b 0x40062a78
fftUnresolved:
    ldr r3,=0x40545614
    ldrb r3,[r3]
    cmp r3,#3
    ldreq r2,=fftUnclearRu
    ldrne r2,=fftUnclearEn
    b fftNote
.ltorg
.section .fft_status_text,"ax"
fftNote:
    cmp r0,#0
    ldreq r2,=fftEmpty
    uxth r0,r5
    uxth r1,r6
    add sp,sp,#4
    pop {r4,r5,r6,r7,lr}
    b 0x4002ce7c
.ltorg
fftEmpty:     .asciz "Max --"
fftOutsideRu: .asciz "Вне "
fftOutsideEn: .asciz "Out "
.balign 4
.section .fft_peak_text,"ax"
fftUnclearRu: .asciz "Низкое разрешение БПФ"
fftUnclearEn: .asciz "Low FFT resolution"
.balign 4

/* The 966 px plot has room for three non-overlapping readout slots.
   Each marker spans x-8..x+8. Use the first slot clear of both markers,
   even when the user has dragged C1 to the right of C2. */
.section .fft_position,"ax"
fft_caption:
    add r5,r2,#8
    ldr ip,[r4,#0x58]
    cmp ip,#0
    beq 0x40062a48
    ldr r6,[r4,#0x5c]
    ldr r7,[r4,#0x60]
    add r6,r6,#4
    add r7,r7,#4
    cmp r6,#316
    cmphs r7,#316
    bhs 0x40062a48
    add r5,r5,#316
    sub r6,r6,#316
    sub r7,r7,#316
    cmp r6,#316
    cmphs r7,#316
    addlo r5,r5,#316
    b 0x40062a48

.section .fft_limits,"ax"
    b fft_limits

/* At this point all saved registers, including d8/d9, are on the stack.
   Guard the target and skip empty graphs before evaluating the gradients. */
.section .fast,"ax"
fft_limits:
    movw r0,#1022
    ldr ip,[r4,#0xb0]
    subs r0,r0,ip
    blo 0x40062c7c
    ldr ip,[r4,#0xb8]
    cmp ip,r0
    bhi 0x40062c7c
    ldr ip,[r4,#0xb4]
    rsbs r0,ip,#600
    blo 0x40062c7c
    cmp r5,r0
    bhi 0x40062c7c
    cmp r5,#0
    beq 0x40062c7c
    ldr ip,[r4,#0x168]
    cmp ip,r5
    bge 0x40062c7c
    ldr r3,[r4,#0x160]
    cmp r3,r5
    moveq r3,#0
    b 0x40062b48

/* 0x40062c20 has set an opaque RGB colour for this entire scanline.
   Read the exact RGB565 halfword used by stock_pixel, once per row.
   r9 points to the signed vertical positions. Keep the plot background
   above each bin intact, including the grid and the reference marks. */
.section .fft_row,"ax"
    ldr r0,[r4,#0xb8]
    cmp r0,#0
    ble 0x40062c6c
    ldr r1,[r4,#0xb4]
    add r1,r1,r6
    rsb r1,r1,r1,lsl #9
    ldr r2,[r4,#0xb0]
    add r1,r2,r1,lsl #1
    ldr r2,[pc,#0x340]         /* 0x40062f8c -> native target pointer */
    ldr r2,[r2]
    add r2,r2,r1,lsl #1
    ldrh r3,[r4,#-8]
1:  ldrsh r1,[r9],#2
    cmp r6,r1
    strhge r3,[r2]
    add r2,r2,#2
    subs r0,r0,#1
    bne 1b
