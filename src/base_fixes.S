/* Changes to the verified FNIRSI 20250619 / Tedval 0.2.7 application.
 * Linked separately so the upstream ISO remains reproducible. */
.syntax unified
.arm

/* The factory time/frequency scaler returns with uninitialized decimal and
 * prefix fields for magnitudes >= 10^14. Extend its existing 10 ms path,
 * including the sign and trailing-zero handling, to the slowest timebase. */
.section .long_time,"ax"
    b 0x4003093c

/* Prefix 3 means kilovolts in the scaler. Stock only prints kV for 4,
 * and Tedval covers 3 only for M. Share the existing strings on CH1/2. */
.section .measure_kv,"ax"
    b 0x40030e6c
.section .cursor_kv,"ax"
    .word 0x400328e0

/* The stock 32-bit block routines take a byte count. Both full LCD buffers
 * are word-aligned, disjoint, and the length is a multiple of 16. Keep the
 * existing fb_present epilogue and its cache maintenance call unchanged. */
.equ FRAME_BYTES, 1022 * 600 * 2
.section .frame_copy,"ax"
    movw r2, #:lower16:FRAME_BYTES
    movt r2, #:upper16:FRAME_BYTES
    sub sp, sp, #4
    ldr r1, [pc, #224]          /* 0x40034524, scene */
    ldr r0, [pc, #212]          /* 0x4003451c, LCD */
    bl 0x40035724               /* memcpy */
.section .frame_clear,"ax"
    movw r2, #:lower16:FRAME_BYTES
    movt r2, #:upper16:FRAME_BYTES
    mov r1, #0
    ldr r0, [r0]
    b 0x400356e4                /* memset */

/* Stock took 6x5 samples for every preview pixel but divided by about
 * 21.9. The right edge wrapped to the next scanline, including one read
 * past the frame. Partition the 1022x600 image into 203x138 contiguous
 * boxes instead. Accumulate RGB565 red and blue in one word: 30*31 fits
 * below bit 11. Green is independent. Round each average to nearest. */
.section .bmp_preview,"ax"
    push {r4-r11, ip, lr}
    ldr r5, =0x42210d20
    ldr r1, =0x41fb8fe8
    mov r0, r5
    movw r2, #:lower16:FRAME_BYTES
    movt r2, #:upper16:FRAME_BYTES
    bl 0x40035724
    ldr r4, =0x40544e68 + 0x109684
    ldr r0, =(138 << 16) | 203
    str r0, [r4], #4
    mov r6, #0
    mov r7, #138
    movw r8, #2044
.Lpreview_row:
    add r6, r6, #48             /* 600 = 4*138 + 48 */
    cmp r6, #138
    subhs r6, r6, #138
    movhs r9, #5
    movlo r9, #4
    mov r10, #0
    mov r11, #203
    push {r6, r7}
.Lpreview_col:
    add r10, r10, #7            /* 1022 = 5*203 + 7 */
    cmp r10, #203
    subhs r10, r10, #203
    movhs r7, #6
    movlo r7, #5
    sub r8, r8, r7, lsl #1
    mov r0, r5
    mov r1, #0
    mov r2, #0
    mov r6, r9
.Lbox_row:
    mov lr, r7
.Lbox_col:
    ldrh r3, [r0], #2
    and ip, r3, #0x7e0
    eor r3, r3, ip
    add r1, r1, r3
    add r2, r2, ip
    subs lr, lr, #1
    bne .Lbox_col
    add r0, r0, r8
    subs r6, r6, #1
    bne .Lbox_row
    mul r0, r7, r9
    ubfx r3, r1, #0, #11
    lsr r1, r1, #11
    lsr r2, r2, #5
    add r1, r1, r0, lsr #1
    add r2, r2, r0, lsr #1
    add r3, r3, r0, lsr #1
    udiv r1, r1, r0
    udiv r2, r2, r0
    udiv r3, r3, r0
    orr r3, r3, r1, lsl #11
    orr r3, r3, r2, lsl #5
    strh r3, [r4], #2
    add r8, r8, r7, lsl #1
    add r5, r5, r7, lsl #1
    subs r11, r11, #1
    bne .Lpreview_col
    pop {r6, r7}
    sub r9, r9, #1
    mla r5, r9, r8, r5
    subs r7, r7, #1
    bne .Lpreview_row
    pop {r4-r11, ip, pc}
.ltorg

/* CMP deadline,now already calculates their difference in ticks. Use its
 * sign bit for the bounded auto-off interval across a 32-bit clock wrap. */
.section .auto_off,"ax"
    bpl 0x4004a274

/* Stock FatFs writes through the fourth argument unconditionally, even
 * when callers ignore the byte count. Give those calls a stack-local word.
 * Non-null callers take the unmodified prologue without another frame. */
.section .read_entry,"ax"
    b read_checked
.section .write_entry,"ax"
    b write_checked

.macro io_entry name, resume
\name:
    cmp r3, #0
    bne 1f
    push {r3, lr}
    mov r3, sp
    bl 1f
    pop {r3, pc}
1:  push {r4-r11, lr}
    b \resume
.endm

.equ SYS, 0x40544e68
.equ SLOTS, SYS + 0x758
.equ CAP_ID, SYS + 0xf9c
.equ RECORDS, SYS + 0xd744
.equ LENGTH, SYS + 0x3da53c

/* Screenshots and waveforms share one in-RAM list, ID and scratch
 * bitmap. A full table used to leave the last ID in place, so the next
 * Save opened an existing file with CREATE_ALWAYS. Both callers have
 * their own normal return path for cancelling a failed save. */
.macro reserve_file capacity, cancel
    push {r4, lr}
    ldr r0, =SYS + \capacity
    bl find_file_id
    pop {r4, lr}
    cmp r0, #0
    bxne lr
    b \cancel
.endm

.section .screen_slot,"ax"
    reserve_file 0x754, 0x400350ec
find_file_id:
    ldr r1, =index_failed
    ldrb r1, [r1]
    cmp r1, #0
    bne .Lno_id
    ldrh r1, [r0]
    cmp r1, #2
    blo .Lno_id
    ldr r0, =SYS + 0xfa0
    ldrh r3, [r0]
    sub ip, r1, #1
    cmp r3, ip
    bhs .Lno_id
    ldr r2, =SYS + 0x8924
    mov r4, #0
    mov ip, r1
.Lclear_id:
    subs ip, ip, #1
    strb r4, [r2, ip]
    bne .Lclear_id
    add r0, r0, #6
    mov r4, #1
    cmp r3, #0
    beq .Lfree_id
.Lmark_id:
    ldrh ip, [r0], #2
    cmp ip, r1
    bhs .Lno_id
    strb r4, [r2, ip]
    subs r3, r3, #1
    bne .Lmark_id
.Lfree_id:
    ldrb ip, [r2, r4]
    cmp ip, #0
    addne r4, r4, #1
    bne .Lfree_id              /* count < capacity - 1 guarantees a hole */
    ldr r0, =CAP_ID
    strh r4, [r0]
    bx lr
.Lno_id:
    mov r0, #0
    bx lr
.ltorg

/* Each factory index is a count followed by capacity halfwords. Read
 * both fields consecutively. A failed or truncated load hides the old
 * entries and prevents overwriting the files until a successful reload. */
.macro load_index capacity, create, resume
    ldr r1, =index_failed
    mov r2, #0
    strb r2, [r1]
    cmp r0, #4
    cmpne r0, #5
    beq 1f
    ldr r1, =SYS + \capacity
    ldrh r1, [r1]
    bl read_index
    b \resume
1:  bl \create
    b \resume
.endm
.section .screen_index,"ax"
    load_index 0x754, 0x400347a0, 0x400348f4
index_failed:
    .word 0
index_guard:
    ldrb r2, index_failed
    cmp r2, #0
    popne {r4, pc}
    mov r2, #3
    bx lr
.ltorg
.section .wave_index,"ax"
    load_index 0x756, 0x400357ec, 0x40035940
read_full:
    push {r2-r4, lr}
    add r3, sp, #4
    bl 0x40059f7c
file_check:
    ldm sp, {r2, r3}
    cmp r0, #0
    cmpeq r2, r3
    movne r0, #1
    pop {r2-r4, pc}
.ltorg
.section .wave_slot,"ax"
    reserve_file 0x756, 0x400361c0
read_index:
    mov r2, sp
    push {r4-r6, lr}
    mov r4, r2
    mov r6, r1
    ldr r5, =SYS + 0xfa0
    cmp r0, #0
    bne .Lbad_index
    movw ip, #10000
    cmp r6, ip
    movhi r0, #1
    bhi .Lend_index
    mov r0, r4
    mov r1, r5
    mov r2, #2
    bl read_full
    cmp r0, #0
    bne .Lend_index
    ldrh r2, [r5]
    cmp r2, r6
    movhi r0, #1
    bhi .Lend_index
    mov r0, r4
    add r1, r5, #6
    lsl r2, r6, #1
    bl read_full
.Lend_index:
    mov r6, r0
    mov r0, r4
    bl 0x4005a694
    orrs r0, r0, r6
    popeq {r4-r6, pc}
.Lbad_index:
    ldr r1, =index_failed
    mov r0, #1
    strb r0, [r1]
    mov r0, #0
    strh r0, [r5]
    strh r0, [r5, #6]
    pop {r4-r6, pc}
.ltorg

.section .screen_guard,"ax"
    bl index_guard
.section .wave_guard,"ax"
    bl index_guard
.section .screen_open_error,"ax"
    nop
.section .wave_open_error,"ax"
    nop
.section .screen_drop,"ax"
drop_file:
    cmp r0, #0
    bxeq lr
    ldr r1, =SYS + 0xfa0
    ldrh r2, [r1]
    movw ip, #10000
    cmp r2, ip
    bxhi lr
    b drop_by_id
write_full:
    push {r2-r4, lr}
    add r3, sp, #4
    bl 0x4005a1d4
    b file_check
cache_tile:
    /* Each cached tile includes the two header halfwords. */
    add r2, r2, #2
    lsl r2, r2, #1
    b 0x40035724
.ltorg
.section .wave_drop,"ax"
    b drop_file
.section .screen_tile,"ax"
    bl cache_tile
.section .wave_tile,"ax"
    bl cache_tile
.section .wave_write,"ax"
    ldr r2, =SYS + 0x774
    ldr r1, =SYS + 0x360404
    mov r0, sp
    ldr r2, [r2]
    bl write_full
    cmp r0, #0
    moveq r4, #1
    mov r0, sp
    bl 0x4005a694
    cmp r0, #0
    movne r4, #0
    b 0x400357e0
.ltorg

/* The screenshot browser draws every tile using one common size.
 * A missing, incomplete or malformed thumbnail gets a blank tile. */
.section .screen_read,"ax"
    push {r4-r6, lr}
    sub sp, sp, #592
    ldr r4, =SYS + 0x109684
    ldr r5, =(138 << 16) | 203
    movw r6, #(203 * 138 * 2)
    mov r0, sp
    ldr r1, =SYS + 0x88c0
    mov r2, #1
    bl 0x40059b8c
    cmp r0, #0
    bne .Lblank_tile
    mov r0, sp
    mov r2, #70
    mov r3, #0
    bl 0x4005a6cc
    cmp r0, #0
    bne .Lbad_tile
    mov r0, sp
    mov r1, r4
    mov r2, #4
    bl read_full
    cmp r0, #0
    ldreq r0, [r4]
    cmpeq r0, r5
    bne .Lbad_tile
    mov r0, sp
    add r1, r4, #4
    mov r2, r6
    bl read_full
    cmp r0, #0
    bne .Lbad_tile
    mov r0, sp
    bl 0x4005a694
    b .Ltile_done
.Lbad_tile:
    mov r0, sp
    bl 0x4005a694
.Lblank_tile:
    str r5, [r4]
    add r0, r4, #4
    mov r1, #0
    mov r2, r6
    bl 0x400356e4
.Ltile_done:
    add sp, sp, #592
    pop {r4-r6, pc}
.ltorg

/* Creation clears the number of BYTES subsequently written to the file.
 * The old routine copied twice that many bytes from address zero. */
.section .cap_init,"ax"
    bl 0x400356e4

.section .cap_read,"ax"
    push {r4, lr}
    mov r4, r0
    bl find_record
    ldr ip, =LENGTH
    cmp r0, #0
    beq .Lempty
    ldrb r1, [r0, #4]
    ldrb r3, [r0, #6]
    orr r3, r3, r1, lsl #8
    sub r2, r2, #4              /* exclude the four header halfwords */
    cmp r3, r2
    bhi .Lempty
    cmp r3, #0
    beq .Lempty
    ldr r2, =CAP_ID
    strh r4, [r2]
    str r3, [ip]
    add r1, r0, #8
    add r0, ip, #12
    mov r2, r3
    pop {r4, lr}
    b 0x40035728                /* copy_u16 */
.Lempty:
    mov r0, #0
    str r0, [ip]                /* never reuse the preceding waveform */
    ldr ip, =CAP_ID
    strh r0, [ip]
    pop {r4, pc}
.ltorg

/* Reject an oversized/torn index before the native browser computes its
 * page count. A failed read must also inhibit Save until a valid reload. */
cap_count:
    ldr ip, =SLOTS
    ldrh ip, [ip]
    ldrh r2, [r1, #6]
    cmp r2, ip
    ldr r0, =cap_failed
    movhi ip, #1
    strbhi ip, [r0]
    ldrb ip, [r0]
    cmp ip, #0
    movne r2, #0
    strhne r2, [r1, #6]
    bx lr
.ltorg
cap_error:
    mov r0, #1
    ldr r1, =cap_failed
    strb r0, [r1]
    bx lr
.ltorg

.section .cap_drop,"ax"
    cmp r0, #0
    bxeq lr
    ldr r1, =SYS + 0xfa0
    ldrh r2, [r1]
    cmp r2, #500
    bxhi lr
drop_by_id:
    add r3, r1, #6
    add ip, r3, r2, lsl #1
.Lseek:
    cmp r3, ip
    bxhs lr                     /* missing ID must not remove element zero */
    ldrh r2, [r3], #2
    cmp r2, r0
    bne .Lseek
.Lshift:
    cmp r3, ip
    ldrhlo r2, [r3]
    strhlo r2, [r3, #-2]
    addlo r3, r3, #2
    blo .Lshift
    mov r2, #0
    strh r2, [ip, #-2]
    ldrh r2, [r1]
    sub r2, r2, #1
    strh r2, [r1]
    bx lr
.ltorg
io_entry read_checked, 0x40059f80
io_entry write_checked, 0x4005a1d8

.section .cap_erase,"ax"
    push {r4, lr}
    bl find_record
    pop {r4, lr}
    cmp r0, #0
    bxeq lr
    mov r1, #0
    b 0x400356f4                /* fill_u16, preserve adjacent records */

cap_begin:
    push {r4, lr}
    ldr r1, =cap_failed
    mov r2, #0
    strb r2, [r1]
    b 0x40036b04
cap_allocate:
    ldr r0, =cap_failed
    ldrb r0, [r0]
    cmp r0, #0
    movne r0, #0
    bxne lr
    b 0x40017728                /* Tedval's existing allocation guard */
cap_write_guard:
    ldr r2, =cap_failed
    ldrb r2, [r2]
    cmp r2, #0
    popne {r4, pc}              /* failed read, leave both files intact */
    mov r2, #3
    bx lr
.ltorg

/* Tedval redirected the sole call to list_c_next_free at 0x400373f0.
 * Its former slot holds the common read/delete lookup and I/O checks. */
.section .cap_guard,"ax"
find_record:
    cmp r0, #0
    bxeq lr
    ldr r1, =cap_failed
    ldrb r1, [r1]
    cmp r1, #0
    bne .Lmissing
    ldr r1, =SLOTS
    ldrh r1, [r1]
    cmp r1, #500
    bhi .Lmissing
    lsrs r1, r1, #1             /* FAT byte count / halfword stride */
    beq .Lmissing
    ldr r2, =LENGTH + 8
    ldr r2, [r2]
    cmp r2, #4
    blo .Lmissing
    movw r3, #950
    cmp r2, r3
    bhi .Lmissing
    ldr r3, =RECORDS
    push {r4, lr}
.Lscan:
    ldrb r4, [r3]
    ldrb ip, [r3, #2]
    orr ip, ip, r4, lsl #8
    cmp ip, r0
    moveq r0, r3
    popeq {r4, pc}
    add r3, r3, r2, lsl #1
    subs r1, r1, #1
    bne .Lscan
    pop {r4, lr}
.Lmissing:
    mov r0, #0
    bx lr
.ltorg
cap_failed:
    .word 0

cap_read_checked:
    push {r2-r4, lr}
    add r3, sp, #4
    bl 0x40059f7c
cap_check:
    ldm sp, {r2, r3}
    cmp r0, #0
    cmpeq r2, r3
    movne r0, #1
    movne r4, #1
    strbne r4, cap_failed
    pop {r2-r4, pc}

.section .cap_index_start,"ax"
    b cap_begin
/* Only create a pair if both files are missing. On a partial pair, a
 * transient I/O error, or a full volume, keep the surviving data. */
.section .cap_index,"ax"
    beq .Lindex_read
    cmp r0, #5                  /* FR_NO_PATH */
    beq .Lcreate_pair
    cmp r0, #4                  /* FR_NO_FILE */
    bne .Lindex_failed
    mov r0, sp
    ldr r1, =0x4008e8d4         /* CAP data path */
    mov r2, #1
    bl 0x40059b8c
    cmp r0, #4
    beq .Lcreate_pair
    cmp r0, #0
    moveq r0, sp
    bleq 0x4005a694
.Lindex_failed:
    bl cap_error
    b 0x40036bb0
.Lcreate_pair:
    bl 0x40036958
    b 0x40036bb0
/* A newly opened FIL starts at offset zero. All three fields are
 * contiguous so omit the three redundant seeks and stop on short I/O. */
.Lindex_read:
    ldr r1, =cap_read_checked
    bl cap_index_transfer
    b 0x40036bb0
.ltorg
cap_write_checked:
    push {r2-r4, lr}
    add r3, sp, #4
    bl 0x4005a1d4
    b cap_check
.section .cap_data_error,"ax"
    bl cap_error
.section .cap_index_count,"ax"
    bl cap_count
.section .cap_data_read,"ax"
    bl cap_read_checked
.section .cap_save,"ax"
    bl cap_allocate
.section .cap_index_write,"ax"
    bl cap_write_guard
.section .cap_data_write,"ax"
    bl cap_write_guard
.section .cap_put_index,"ax"
    bl cap_error
    b 0x40036d08
    nop
    ldr r1, =cap_write_checked   /* stock success branch to 0x40036c80 */
    bl cap_index_transfer
    b 0x40036d08
cap_index_transfer:
    mov r0, sp
    push {r4-r6, lr}
    mov r6, r1
    mov r5, r0
    ldr r1, =SYS + 0xfa0
    mov r2, #2
    blx r6
    cmp r0, #0
    bne .Lclose
    mov r0, r5
    ldr r1, =SYS + 0x3da52e
    mov r2, #2
    blx r6
    cmp r0, #0
    bne .Lclose
    mov r0, r5
    ldr r1, =SYS + 0xfa6
    ldr r2, =SLOTS
    ldrh r2, [r2]
    lsl r2, r2, #1
    blx r6
.Lclose:
    mov r0, r5
    bl 0x4005a694
    cmp r0, #0
    blne cap_error
    pop {r4-r6, pc}
.ltorg
.section .cap_put_data,"ax"
    bl cap_error
    b 0x40036d80
    nop
    ldr r0, =SLOTS               /* stock success branch to 0x40036d3c */
    ldrh r2, [r0]
    ldr r0, =LENGTH + 8
    ldr r0, [r0]
    mul r2, r0, r2
    mov r0, sp
    ldr r1, =RECORDS
    bl cap_write_checked
    mov r0, sp
    bl 0x4005a694
    cmp r0, #0
    blne cap_error
    b 0x40036d80
.ltorg

/* A descending sawtooth reverses the rising waveform. Both original
 * loops started at index n, missing the first point and writing past n. */
.section .ramp_down,"ax"
    strh r4, [r2, #-2]
.section .ramp_preview,"ax"
    strh r3, [r2, #-2]!

/* Keep the stock step count and integer step height, but distribute
 * samples across exactly that many levels in the DAC and the preview.
 * i / (n / steps) used to exceed the selected amplitude at the end. */
.section .staircase,"ax"
    sub r8, r0, #1
    ldr r2, [r7, #52]
    ldr r3, [r7, #76]
    sub r3, r3, r2
    movw r5, #0xfb6
    add r5, r6, r5
    bl .Lsteps
    ldr r1, [sp]
    ldr r2, [sp, #4]
    mov r3, #0
    add r5, r6, #14
    bl .Lsteps
    b 0x4004e0cc
.Lsteps:
    cmp r1, #0
    bxeq lr
    lsl r2, r2, #1
    udiv r2, r2, r8
    mov r9, r1
    mov ip, #0
.Llevel:
    udiv r4, ip, r1
    mla r4, r4, r2, r3
    strh r4, [r5], #2
    add ip, ip, r0
    subs r9, r9, #1
    bne .Llevel
    bx lr

/* Preserve the fixed FNIRSI container, embedded preview and bottom-up
 * RGB565 rows. Write the actual pixel byte count to biSizeImage and
 * clear the slack at both ends instead of exporting stale RAM. */
.equ BMP_BYTES, 1300000
.equ BMP_OFFSET, 57000
.equ BMP, 0x41d3e3a8
.section .bmp_header,"ax"
    push {r4-r9, lr}
    sub sp, sp, #596
    mov r6, r0
    mov r4, #0
    ldr r5, =BMP
    ldr r7, =0x4233bbc4
    mov r9, #600
    mov r0, r5
    adr r1, .Lheader
    mov r2, #70
    bl 0x40035724
    ldr r1, =SYS + 0x109684
    ldrh r2, [r1]
    ldrh r3, [r1, #2]
    cmp r2, #203
    cmpls r3, #138
    bhi 0x4005c5dc
    mul r2, r3, r2
    lsl r2, r2, #1
    add r8, r2, #74
    add r2, r2, #4
    add r0, r5, #70
    bl 0x40035724
    add r0, r5, r8
    mov r1, #0
    movw r2, #BMP_OFFSET
    sub r2, r2, r8
    bl 0x400356e4
    ldr r0, =BMP + BMP_OFFSET + FRAME_BYTES
    mov r1, #0
    movw r2, #(BMP_BYTES - BMP_OFFSET - FRAME_BYTES)
    bl 0x400356e4
    b 0x4005c55c
.Lheader:
    .ascii "BM"
    .word BMP_BYTES, 0, BMP_OFFSET, 40, 1022, 600
    .short 1, 16
    .word 3, FRAME_BYTES, 0, 0, 0, 0, 0xf800, 0x07e0, 0x1f, 0
    .balign 4
.ltorg
.section .bmp_write,"ax"
    /* No seek needed after FA_CREATE_ALWAYS. Check for full volume
     * (FR_OK with short write) and deferred errors on f_close. */
    mov r0, sp
    mov r1, r5
    ldr r2, [pc, #72]            /* 0x4005c600, BMP_BYTES */
    mov r8, r2
    add r3, sp, #592
    bl 0x4005a1d4
    ldr r1, [sp, #592]
    cmp r0, #0
    cmpeq r1, r8
    moveq r4, #1
    mov r0, sp
    bl 0x4005a694
    b bmp_finish
.section .bmp_header,"ax"
bmp_finish:
    cmp r0, #0
    movne r4, #0
    b 0x4005c5dc
