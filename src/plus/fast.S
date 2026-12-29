/* Kept in the application, not in the optional DDR extension. These routines
   are also used before the extension CRC and during a stock fallback. */
.syntax unified
.arm

/* Preserve the stock forward order on overlapping ranges. Never round a
   buffer outwards: odd lengths and unaligned starts use the stock tail. */
.section .fill16_hook,"ax"
    b fill16
.section .fill32_hook,"ax"
    b fill32
.section .copy16_hook,"ax"
    b copy16
.section .fast,"ax"
fill16:
    cmp r2,#0
    bxeq lr
    cmp r2,#16
    blo 0x400356fc
    tst r0,#1
    bne 0x400356fc
    tst r0,#2
    strhne r1,[r0],#2
    subne r2,r2,#1
    uxth r1,r1
    orr r1,r1,r1,lsl #16
    mov ip,r2,lsr #4
    and r2,r2,#15
    cmp ip,#0
    beq 0x400356fc
    push {r3,lr}
    bl fill_words
    pop {r3,lr}
    cmp r2,#0
    bne 0x400356fc
    bx lr
fill32:
    cmp r2,#0
    bxeq lr
    cmp r2,#8
    blo 0x40035714
    tst r0,#3
    bne 0x40035714
    mov ip,r2,lsr #3
    and r2,r2,#7
    push {r3,lr}
    bl fill_words
    pop {r3,lr}
    cmp r2,#0
    bne 0x40035714
    bx lr
fill_words:
    push {r4-r9}
    mov r3,r1
    mov r4,r1
    mov r5,r1
    mov r6,r1
    mov r7,r1
    mov r8,r1
    mov r9,r1
1:  stmia r0!,{r1,r3-r9}
    subs ip,ip,#1
    bne 1b
    pop {r4-r9}
    bx lr
copy16:
    cmp r2,#0
    bxeq lr
    cmp r2,#16
    blo 0x40035730
    /* Odd LCD columns have matching halfword alignment in all layers.
       Peel exactly one pixel before using the aligned block path. */
    eor ip,r0,r1
    tst ip,#3
    bne 0x40035730
    tst r0,#1
    bne 0x40035730
    sub ip,r0,r1
    cmp ip,r2,lsl #1
    blo 0x40035730
    tst r0,#2
    ldrhne r3,[r1],#2
    strhne r3,[r0],#2
    subne r2,r2,#1
    cmp r2,#16
    blo 0x40035730
    mov ip,r2,lsr #4
    and r2,r2,#15
    push {r4-r10,lr}
2:  ldmia r1!,{r3-r10}
    stmia r0!,{r3-r10}
    subs ip,ip,#1
    bne 2b
    pop {r4-r10,lr}
    cmp r2,#0
    bne 0x40035730
    bx lr

/* Guard only the application-side SD scan. Leave the bootloader, update
   checksums and flash commands intact. A short read must never reuse the
   old buffer or treat a header as a 4 GiB body. */
.section .iso_size,"ax"
    b check_iso_size
.section .iso_seek1,"ax"
    bl checked_iso_seek
.section .iso_seek2,"ax"
    bl checked_iso_seek
.section .iso_header,"ax"
    bl checked_iso_read
.section .iso_body,"ax"
    bl checked_iso_read
.section .iso_bad,"ax"
    b 0x4004f570             /* preserve a rejected file for inspection */
.section .fast,"ax"
check_iso_size:
    cmp r9,#0
    bne close_iso
    /* All DPOS350P images here contain an eGON application at 0x51000.
       Allow a variable payload length plus the nine checksum words. */
    ldr r0,=(0x51000+36+36)
    cmp r8,r0
    blo close_iso
    /* IMAGE starts at 0x41e7b9c8. Do not write into the LCD front buffer. */
    ldr r0,=(0x41fb8fe8-0x41e7b9c8+4096)
    cmp r8,r0
    bls 0x4004f248
close_iso:
    add r0,sp,#432
    bl 0x4005a694
    b 0x4004f570
checked_iso_seek:
    push {r3,lr}
    bl 0x4005a6cc
    cmp r0,#0
    pop {r3,lr}
    bne close_iso
    bx lr
checked_iso_read:
    push {r0,r2,r3,lr}
    add r3,sp,#8
    bl 0x40059f7c
    cmp r0,#0
    pop {r0,r2,r3,lr}
    cmpeq r2,r3
    bne close_iso
    cmp r2,#4096
    bxeq lr
    add r0,r7,#0x50000
    ldr r1,[r0,#4]
    ldr ip,=0x4e4f4765
    cmp r1,ip
    ldreq r1,[r0,#8]
    ldreq ip,=0x4558452e
    cmpeq r1,ip
    bne close_iso
    ldr r1,[r0,#16]
    cmp r1,#36
    blo close_iso
    sub r2,r2,#0x50000
    sub r2,r2,#36
    cmp r1,r2
    bhi close_iso
    bx lr
.ltorg

/* The FDSS wire format is unchanged. For long, constant-colour runs
   compare 8 pixels at once. All loads are word aligned and bounded by the
   same 128-pixel record limit as the scalar encoder. */
.section .rle,"ax"
    push {r4-r10,lr}
    mov r3,r0
    add r4,r0,r2,lsl #1
    add r2,r1,r2,lsl #1
next_record:
    cmp r1,r2
    bhs encoded
    ldrh lr,[r1]
    add ip,r1,#2
    cmp ip,r2
    moveq r6,#0
    beq emit
    ldrh r6,[ip]
    cmp r6,lr
    bne literals
two_equal:
    /* Short runs dominate text and the dotted grid. Only compute the
       long record boundary when the fourth pixel is also equal. */
    add ip,ip,#2
    mov r6,#129
    cmp ip,r2
    beq emit
    ldrh r7,[ip]
    cmp r7,lr
    bne emit
    add ip,ip,#2
    mov r6,#130
    cmp ip,r2
    beq emit
    ldrh r7,[ip]
    cmp r7,lr
    bne emit
    add r5,r1,#256
    cmp r5,r2
    movhi r5,r2
    orr lr,lr,lr,lsl #16
    tst ip,#1
    bne pixels
    tst ip,#2
    subne ip,ip,#6
    sub r10,r5,#64
    cmp ip,r10
    bls groups
small_group:
    add r10,r10,#48
    cmp ip,r10
    bhi pixels
words:
    ldmia ip!,{r6-r9}
    cmp r6,lr
    cmpeq r7,lr
    cmpeq r8,lr
    cmpeq r9,lr
    bne mismatch
    cmp ip,r10
    bls words
    b pixels
.section .fast,"ax"
pixels:
    cmp ip,r5
    bhs run
    ldrh r6,[ip]
    cmp r6,lr,lsr #16
    addeq ip,ip,#2
    beq pixels
run:
    sub r6,ip,r1
    add r6,r6,#254
    lsr r6,r6,#1
emit:
    sub r7,r4,r3
    cmp r7,#3
    bls raw
    strb r6,[r3],#1
    strb lr,[r3],#1
    lsr lr,lr,#8
    strb lr,[r3],#1
    mov r1,ip
    b next_record
raw:
    mov r0,r3
encoded:
    sub r0,r3,r0
    pop {r4-r10,pc}

.section .rle_extra,"ax"
groups:
.rept 4
    ldmia ip!,{r6-r9}
    cmp r6,lr
    cmpeq r7,lr
    cmpeq r8,lr
    cmpeq r9,lr
    bne mismatch
.endr
    cmp ip,r10
    bls groups
    b small_group
mismatch:
    /* Reuse the loaded halfwords. No restart from the first pixel. */
    sub ip,ip,#16
    cmp r6,lr
    bne 1f
    add ip,ip,#4
    mov r6,r7
    cmp r6,lr
    bne 1f
    add ip,ip,#4
    mov r6,r8
    cmp r6,lr
    addeq ip,ip,#4
    moveq r6,r9
1:  eor r6,r6,lr
    movs r6,r6,lsl #16
    addeq ip,ip,#2
    b run

literals:
    /* ip points to the second of two unequal pixels. A single literal
       followed by a run is common. Keep both verified pixels for the run. */
    add r7,ip,#2
    cmp r7,r2
    moveq ip,r7
    beq literal
    ldrh r8,[r7]
    cmp r6,r8
    bne lit_many
    sub r5,r4,r3
    cmp r5,#3
    bls raw
    mov r5,#0
    strb r5,[r3],#1
    strb lr,[r3],#1
    lsr lr,lr,#8
    strb lr,[r3],#1
    mov r1,ip
    mov ip,r7
    mov lr,r6
    b two_equal
lit_many:
    mov ip,r7
    mov r6,r8
    add r5,r1,#256
    cmp r5,r2
    movhi r5,r2
    sub r10,r5,#8
    cmp ip,r10
    bhs lit_tail
lit_four:
    ldrh r7,[ip,#2]!
    cmp r7,r6
    beq lit_hit
    ldrh r6,[ip,#2]!
    cmp r6,r7
    beq lit_hit
    ldrh r7,[ip,#2]!
    cmp r7,r6
    beq lit_hit
    ldrh r6,[ip,#2]!
    cmp r6,r7
    beq lit_hit
    cmp ip,r10
    blo lit_four
lit_tail:
    add ip,ip,#2
    cmp ip,r2
    beq literal
    ldrh r7,[ip]
    cmp r6,r7
    beq lit_hit
    mov r6,r7
    cmp ip,r5
    blo lit_tail
    b literal
lit_hit:
    sub ip,ip,#2
literal:
    sub r6,ip,r1
    add r7,r3,r6
    add r7,r7,#1
    cmp r7,r4
    bhs raw
    sub r6,r6,#2
    lsr r6,r6,#1
    strb r6,[r3],#1
    cmp r6,#7
    blo lit_bytes
    /* Literal blocks can start at any byte in the output, including
       just after a run tag. Only use word stores with matched alignment. */
    orr r6,r1,r3
    tst r6,#1
    bne lit_unaligned
    eor r6,r1,r3
    tst r6,#2
    bne lit_half
    tst r1,#2
    ldrhne r6,[r1],#2
    strhne r6,[r3],#2
    sub r5,ip,#16
    cmp r1,r5
    bhi lit_half
1:  ldmia r1!,{r6-r9}
    stmia r3!,{r6-r9}
    cmp r1,r5
    bls 1b
    cmp r1,ip
    beq next_record
lit_half:
    ldrh lr,[r1],#2
    strh lr,[r3],#2
    cmp r1,ip
    blo lit_half
    b next_record
lit_unaligned:
    sub r5,ip,#8
1:
.rept 4
    ldrh lr,[r1],#2
    strb lr,[r3],#1
    lsr lr,lr,#8
    strb lr,[r3],#1
.endr
    cmp r1,r5
    bls 1b
    cmp r1,ip
    beq next_record
lit_bytes:
    ldrh lr,[r1],#2
    strb lr,[r3],#1
    lsr lr,lr,#8
    strb lr,[r3],#1
    cmp r1,ip
    blo lit_bytes
    b next_record

/* Reuse the stock Unicode renderer and the original arguments on the
   stack. Match only the six known strings in the Tedval USB selector. */
.section .usb_label,"ax"
    bl usb_text
/* Stock File Sharing, string index 2. A two-byte size probe still
   advertises the complete descriptor. Sending 38 bytes appended the
   header and two characters of the next string to the Windows name. */
.section .usb_product,"ax"
    cmp r4,#32
    ldr r1,[pc,#0x5c4]           /* original pointer at 0x4006d6c8 */
    movhs r4,#32
    mov r0,#0
    movw r2,#0x0320
.section .usb_hint,"ax"
    bl usb_text
.section .fast,"ax"
usb_text:
    ldr ip,=0x40545614
    ldrb ip,[ip]
    cmp ip,#3
    bne 0x4002d0d4
    push {r4,r5}
    adr ip,usb_strings
1:  ldmia ip!,{r4,r5}
    cmp r4,r2
    moveq r2,r5
    beq 2f
    cmp r4,#0
    bne 1b
2:  pop {r4,r5}
    b 0x4002d0d4
.ltorg
usb_strings:
    .word 0x40014935, usb_files
    .word 0x40014942, usb_stop
    .word 0x40014918, usb_mirror
    .word 0x4001497a, usb_error
    .word 0x4001499d, usb_active
    .word 0x40014951, usb_view
    .word 0,0
usb_files:  .asciz "Обмен файлами"
usb_stop:   .asciz "Отключить трансляцию"
usb_mirror: .asciz "Трансляция и управление"
usb_error:  .asciz "Ошибка USB. Нажмите ещё раз"
usb_active: .asciz "Трансляция и управление включены"
usb_view:   .asciz "Просмотр и управление с ПК"
.balign 4
