/* Completion of measure_channel, 0x40033e74..0x40034040 (exclusive).
   The stock prologue saves r4-r11 and LR. Both channels use the same
   stack layout, with twelve signed 64-bit quantities per result block. */
.syntax unified
.arm
.section .math_values,"ax"
    ldr pc,=mathValues
.ltorg
.section .measure_avg,"ax"
    ldr r8,[sp]                  /* sums */
    ldr r9,[sp,#12]              /* published result */
    ldr r10,[sp,#124]            /* unsigned 16-bit group size */
    cmp r10,#1
    bhi grouped

    /* A timebase change can force a single reading mid-group, leaving
       previous samples in sums. Publish just this reading. Repair an
       invalid zero limit and never issue a divide-by-zero. */
    ldrlo ip,[sp,#96]            /* &counter[ch] */
    movlo r0,#1
    strhlo r0,[ip,#4]            /* limit[ch] */
    ldr ip,[sp,#4]               /* instantaneous result */
    mov lr,r9
    .rept 3
    ldmia ip!,{r0-r7}
    stmia lr!,{r0-r7}
    .endr
    b peak

grouped:
    mov r11,#0
average:
    ldrd r0,r1,[r8,r11]
    /* Truncate toward zero as in __aeabi_ldivmod, including negative
       nonmultiples. Only take SDIV if the dividend is exactly s32. */
    cmp r1,r0,asr #31
    sdiveq r0,r0,r10
    asreq r1,r0,#31
    beq store
    mov r2,r10
    mov r3,#0
    bl 0x4003453c
store:
    strd r0,r1,[r9,r11]
    add r11,r11,#8
    cmp r11,#32
    addeq r11,r11,#8             /* skip the sum of signed peaks */
    cmp r11,#96
    blo average

    /* A single complete period among isolated edges must not become
       F/N. Even at one block per frame a group spans several frames.
       The timing pass emits complementary duties totaling 10000 for
       a valid segment, zero for an incomplete one. Leave all voltage
       fields intact. A group can span more than one screen refresh. */
    ldr r0,=0x40544e68
    ldr ip,[r0,#0x550]
    uxth ip,ip
    cmp ip,#1
    blo peak                    /* no configured capture */
    bhi group_check
    ldrb ip,[r0,#0x28]          /* preserve Roll and special layouts */
    ldrb r1,[r0,#0x54f]
    ldrb r2,[r0,#0x652]
    orr ip,ip,r1
    orrs ip,ip,r2
    bne peak
group_check:
    ldr r0,[r8,#80]
    ldr r1,[r8,#88]
    movw r2,#10000
    mls r3,r2,r10,r1
    cmn r3,r0                   /* sum(D-) + sum(D+) == 10000 * n */
    beq valid_group
    mov r0,#0
    mov r1,#0
    strd r0,r1,[r9,#48]
    strd r0,r1,[r9,#56]
    strd r0,r1,[r9,#64]
    strd r0,r1,[r9,#72]
    strd r0,r1,[r9,#80]
    strd r0,r1,[r9,#88]
    b peak

valid_group:
    /* Round positive duty to nearest before deriving its complement.
       Even 10000 * 65535 + 32767 fits in a signed word. */
    add r0,r0,r10,lsr #1
    udiv r0,r0,r10
    str r0,[r9,#80]
    sub r0,r2,r0
    str r0,[r9,#88]
    ldrd r0,r1,[r9,#56]
    ldrd r2,r3,[r9,#64]
    subs r0,r0,r2
    sbc r1,r1,r3
    strd r0,r1,[r9,#72]

peak:
    /* Opposite signs of equally tall peaks must not cancel. Compare the
       magnitudes of the published MAX and MIN as unsigned 64-bit pairs.
       This also works for INT64_MIN and selects MAX on exact ties. */
    ldrd r0,r1,[r9]
    ldrd r2,r3,[r9,#8]
    asr ip,r1,#31
    eor r4,r0,ip
    eor r5,r1,ip
    subs r4,r4,ip
    sbc r5,r5,ip
    asr ip,r3,#31
    eor r6,r2,ip
    eor r7,r3,ip
    subs r6,r6,ip
    sbc r7,r7,ip
    cmp r5,r7
    cmpeq r4,r6
    strdhs r0,r1,[r9,#32]
    strdlo r2,r3,[r9,#32]

    mov r0,#0
    mov r1,#0
    mov r2,#0
    mov r3,#0
    mov r4,#0
    mov r5,#0
    mov r6,#0
    mov r7,#0
    stmia r8!,{r0-r7}
    stmia r8!,{r0-r7}
    stmia r8!,{r0-r7}
    b 0x40034040                /* store r0 to counter, stock epilogue */

/* Internal ARM helper. r0 is SYS, clobber only ip and flags. HI means a
   multi-segment timebase. During a Normal capture 0x400413c8 sets +550
   to one while the new record is measured. +582 retains history depth.
   Never use +586 here, it only counts already accumulated records. */
.global timing_segmented
timing_segmented:
    ldr ip,[r0,#0x550]
    uxth ip,ip
    cmp ip,#1
    bxhi lr
    ldrb ip,[r0,#0x27a]
    cmp ip,#2
    ldrbeq ip,[r0,#0x28]        /* exclude Roll */
    cmpeq ip,#0
    ldrbeq ip,[r0,#0x54f]       /* forced single-block layouts */
    cmpeq ip,#0
    ldrbeq ip,[r0,#0x652]
    cmpeq ip,#0
    ldreq ip,[r0,#0x580]
    lsreq ip,ip,#16             /* SYS + 0x582, u16 */
    movne ip,#0
    cmp ip,#1
    bx lr
.ltorg

/* Original measurement item at 0x40030af8, after label, sign, ink
   and number font selection. Tedval keeps the channel in sp+14. */
.section .timing_text_hook,"ax"
    b timing_text
.section .timing_text,"ax"
timing_text:
    sub ip,r8,#7
    cmp ip,#5
    bhi number
    ldrb ip,[sp,#14]
    cmp ip,#1
    bhi number                  /* leave Math and all voltage tiles alone */
    ldr r0,=0x40545848          /* SYS + 0x9a8 + 56: published period */
    addeq r0,r0,#96
    ldrd r2,r3,[r0]
    orrs r2,r2,r3               /* zero duty is valid with a period */
    bne number
    uxth r0,r10
    sub r1,r11,#2
    uxth r1,r1
    adr r2,absent
    bl 0x4002ce7c
    mov r8,#13                  /* default case skips the SI unit */
    mov r0,#1
    b 0x40030dec                /* restore stock font mode and ink */
number:
    ldr r0,[sp,#20]
    b 0x40030db8
.ltorg
absent:
    .asciz "--"
.balign 4
