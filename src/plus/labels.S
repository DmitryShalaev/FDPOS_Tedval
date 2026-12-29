/* Native text paths in Tedval 0.2.7. Select before the existing width
   calculation so centering and the original touch rectangles still agree. */
.syntax unified
.arm
.section .math_display,"ax"
    bl channel_caption
.section .math_heading,"ax"
    b math_measurement
.section .math_hint,"ax"
    b channel_hint
.section .math_style,"ax"
.thumb
    blx style_caption

.arm
.macro russian
    ldr ip,=0x40545614
    ldrb ip,[ip]
    cmp ip,#3
.endm

/* Unused tails of the new thumbnail and file-index implementations. */
.section .math_strings,"ax"
channel_caption:
    russian
    adreq r2,channels
    b 0x40018d4c
.type style_caption,%function
style_caption:
    russian
    adreq r2,styles
    b 0x4002ce7c
math_measurement:
    russian
    adreq r9,measure_title
    ldrne r9,=0x4001dd44
    b 0x4001d9dc
.ltorg
channels:       .asciz "Каналы"
styles:         .asciz "Стиль метки"
measure_title:  .asciz "Измерения M"
.balign 4

.section .math_hold,"ax"
channel_hint:
    russian
    subne r0,r4,#26
    bne 0x4007308c
    mov r0,r4
    add r1,r5,#28
    adr r2,hold
    bl 0x40018d4c
    mov r0,r4
    add r1,r5,#39
    adr r2,scale
    bl 0x40018d4c
    b 0x400730d8
.ltorg
hold:  .asciz "Удерж. 1 с"
scale: .asciz "Шкала M"
.balign 4
