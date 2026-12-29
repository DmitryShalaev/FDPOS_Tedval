/* Stock AUTO, after the next/current V/div ratio in percent is in r0.
   The final centring pass, trigger search and range commit remain native.
   r4 is SYS, r5/r6 candidate zeroes. A finished input keeps its live
   range while the other one continues scanning. */
.syntax unified
.arm
.section .autoset,"ax"
    mov r7,r0
    cmp r9,#0
    bne .Lauto_second
    ldr r0,[r4,#0xb28]
    ldr r1,[r4,#0xb2c]
    mov r2,r5
    add r3,sp,#44
    bl .Lauto_fit
    mov r5,r2
.Lauto_second:
    ldr r0,[sp,#40]
    cmp r0,#0
    bne .Lauto_next
    ldr r0,[r4,#0xb44]
    ldr r1,[r4,#0xb48]
    mov r2,r6
    add r3,sp,#40
    bl .Lauto_fit
    mov r6,r2
.Lauto_next:
    b 0x4004cbd0

/* r0/r1 are the measured extrema, r2 the zero and r3 the address
   of this input's "finished" word. Do not change sp. */
.Lauto_fit:
    sub r8,r0,r2
    sub r11,r2,r1
    sub r9,r0,r1
    /* One side spans at least 3/4 of Vpp. Stop before Vpp grows
       beyond 360 px (5.71 div). At 10% overshoot and 20 px centre
       displacement the expected peak stays above ADC code zero
       and below full scale (about 11 px of spare upper range).
       Restrict the cap to a real swing, never to a DC pedestal. */
    cmp r9,#51
    blt .Lauto_native
    cmp r8,r11
    movge r0,r8
    movlt r0,r11
    add r1,r9,r9,lsl #1
    cmp r1,r0,lsl #2
    bgt .Lauto_native
    mul r0,r9,r7
    movw ip,#36000
    cmp r0,ip
    ble .Lauto_native
    ldrb ip,[r4,#0x1b0]
    cmp ip,#2
    bne .Lauto_done
    /* Only the affected input moves. A single input already targets
       the centre, a normal sine keeps its native quarter-screen target. */
    add ip,sp,#44
    cmp r3,ip
    ldrh r1,[r4,#10]
    lsr r1,r1,#1
    addeq r1,r1,#20
    subne r1,r1,#20
    str r1,[r3,#-12]
    b .Lauto_done

.Lauto_native:
    /* Same 30 px rails and integer floor when moving zero as stock.
       Comparing products avoids both divisions in the fit test. */
    cmp r8,#0
    movlt r8,#0
    cmp r11,#0
    movlt r11,#0
    mul r8,r7,r8
    mul r11,r7,r11
    ldrh r0,[r4,#10]
    sub r0,r0,#30
    sub r1,r0,r2
    sub r9,r2,#30
    mov ip,#100
    mul r1,ip,r1
    mul r9,ip,r9
    cmp r8,r1
    bgt .Lauto_lower
    cmp r11,r9
    bxle lr
    udiv r1,r8,ip
    sub r2,r0,r1
    sub r1,r2,#30
    mul r1,ip,r1
    cmp r11,r1
    bxle lr
    b .Lauto_done
.Lauto_lower:
    cmp r11,r9
    bgt .Lauto_done
    udiv r1,r11,ip
    add r2,r1,#30
    sub r1,r0,r2
    mul r1,ip,r1
    cmp r8,r1
    bxle lr
.Lauto_done:
    mov ip,#1
    str ip,[r3]
    bx lr

/* 0x4004cd4c enters here after the slow, centred acquisition. Noise
   magnified to 51 pixels can make both inputs look active. Compare
   their actual Vpp in uV, independent of the two display scales.
   Never displace an input with a measured period, including narrow PWM. */
.org 0x140                     /* 0x4004cb38, in the existing AUTO slot */
.Lauto_source:
    ldr r3,[sp,#48]            /* CH2 found */
    ldr ip,[sp,#24]            /* CH1 found */
    cmp r3,ip                  /* neither was already handled at 0x4cd48 */
    bne 0x4004cd54
    ldrb r0,[r4,#0x27c]
    cmp r0,#1
    bhi 0x4004cd54
    mov r1,#96
#ifdef PLUS_AUTO_DENSE
    /* Both found. r3 stays 1 on every 'keep' path through 0x4004cd50.
       Native AUTO saves r7/r10/r11 and lr and reassigns them before use.
       Both INSTANT blocks are eight-byte aligned. */
    add ip,r4,#0x900
    mla r2,r0,r1,ip
    eors r0,r0,#1
    mla r1,r0,r1,ip
    ldreq lr,[r4,#0xb38]      /* crossings of the other input */
    ldrne lr,[r4,#0xb54]
    ldreq r7,[r4,#0xb54]      /* crossings of the selected input */
    ldrne r7,[r4,#0xb38]
    subs lr,lr,#6
    blo 0x4004cd50
    ldrd r10,r11,[r2,#0x20]   /* keep any measured period, even narrow PWM */
    orrs r11,r11,r10
    bne 0x4004cd50
    ldrd r10,r11,[r1,#0x20]
    orrs r11,r11,r10
    beq 0x4004cd50
    ldrd r10,r11,[r1,#0x10]   /* both Vpp high words must be zero */
    ldr ip,[r2,#0x14]
    orrs ip,ip,r11
    bne 0x4004cd50
    /* DC pickup can approach 1/8 Vpp, leaving the search at 20 ms/div
       and aliasing 1 MHz to 50 kHz. Only for zero selected crossings and
       fewer than eight samples/cycle on the other input (after reserving
       the six required crossings), use 4:1. Otherwise keep exact 8:1.
       The count is bounded by the 51000 samples of a centred record. */
    ldr ip,[r4,#0x2b0]
    cmp r7,#0
    cmpeq ip,lr,lsl #2
    ldr ip,[r2,#0x10]
    lsrhs r10,r10,#1
    cmp ip,r10,lsr #2
    bhi 0x4004cd50
    mov r3,r0
    eor ip,r0,#1
    b 0x4004cd54
#else
    mla r2,r0,r1,r4           /* SYS plus selected input's INSTANT stride */
    eor r0,r0,#1
    mla r1,r0,r1,r4           /* other input */
    ldr r3,[r2,#0x920]         /* period, ps */
    ldr ip,[r2,#0x924]
    orrs ip,ip,r3
    bne .Lauto_keep
    ldr r3,[r1,#0x920]
    ldr ip,[r1,#0x924]
    orrs ip,ip,r3
    beq .Lauto_keep
    cmp r0,#0
    ldreq r3,[r4,#0xb38]
    ldrne r3,[r4,#0xb54]
    cmp r3,#6                 /* match the native timebase search */
    blo .Lauto_keep
    ldr r3,[r2,#0x914]         /* reject either out-of-range high word */
    ldr ip,[r1,#0x914]
    orrs ip,ip,r3
    bne .Lauto_keep
    ldr r3,[r2,#0x910]
    ldr ip,[r1,#0x910]
    cmp r3,ip,lsr #3          /* other Vpp >= 8 * selected Vpp */
    bhi .Lauto_keep
    mov r3,r0                 /* trigger only, retain both vertical settings */
    eor ip,r0,#1
    b 0x4004cd54
.Lauto_keep:
    ldr r3,[sp,#48]
    b 0x4004cd50
#endif
