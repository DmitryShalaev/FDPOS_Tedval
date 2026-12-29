/* Changes to the verified FNIRSI 20250619 / Tedval 0.2.7 application.
 * Linked separately so the upstream ISO remains reproducible. */
.syntax unified
.arm

/* FatFs 8.3 names are already compacted in FILINFO.altname. The
   extension case bit in DIR_NTRes starts after the actual dot, which
   can be at any position 1..8. Long names and exFAT bypass this code. */
.section .fat_name,"ax"
    mov r0, #0
    mov r1, #8
    add r3, r7, #13
    add ip, r7, #26
    ldr r6, [r4, #0x3c]
    ldrb r8, [r6, #12]
1:
    ldrb r2, [r3], #1
    cmp r2, #0
    beq 0x40058ecc
    cmp r2, #46
    moveq r1, #16
    sub lr, r2, #65
    cmp lr, #26
    bhs 2f
    tst r1, r8
    addne r2, r2, #32
2:
    strb r2, [ip], #1
    add r0, r0, #1
    b 1b

/* Scan only regular files in the root. Preserve the existing first-dot
   rule and literal "iso". r8 starts at 1. Once the directory is closed
   no further f_readdir may clobber the size or name of a candidate. */
.section .iso_directory,"ax"
    bl 0x4005aa2c
    cmp r0, #0
    bne 0x4004f570
.Lnext_file:
    add r1, sp, #64
    add r0, sp, #352
    bl 0x4005ab48
    cmp r0, #0
    bne .Lclose_dir
    ldrb r0, [sp, #90]
    cmp r0, #0
    beq .Lclose_dir
    cmp r0, #46
    beq .Lnext_file
    ldrb r0, [sp, #76]
    tst r0, #0x18
    bne .Lnext_file
    add r1, sp, #91
    mov r3, #251
.Ldot:
    ldrb r0, [r1], #1
    cmp r0, #0
    beq .Lnext_file
    cmp r0, #46
    beq .Lext
    subs r3, r3, #1
    bne .Ldot
    b .Lnext_file
.Lext:
    ldrb r0, [r1]
    cmp r0, #105
    ldrbeq r0, [r1, #1]
    cmpeq r0, #115
    ldrbeq r0, [r1, #2]
    cmpeq r0, #111
    ldrbeq r0, [r1, #3]
    cmpeq r0, #0
    bne .Lnext_file
    mov r8, #0
.Lclose_dir:
    add r0, sp, #352
    bl 0x4005ab20
    orrs r0, r0, r8
    bne 0x4004f570
    mov r2, #1
    add r1, sp, #90
    add r0, sp, #432
    bl 0x40059b8c
    cmp r0, #0
    bne 0x4004f570
    b 0x4004f23c

/* ACQ is the rate of one input, before software interpolation. The old
 * expression summed both channels, then multiplied by 100/95. No other
 * part of the instrument used that number to time a sample. */
.section .acq_rate,"ax"
    add r0, sp, #0x18
    add r1, sp, #0x10
    add ip, sp, #0x20
    str r0, [sp, #8]
    str r1, [sp, #4]
    str ip, [sp]
    ldr r2, [r5, #0x538]
    ldr r3, [r5, #0x53c]
    mov r0, #8
    bl 0x400301e0
    /* value_si_scale drops half a unit at the fourth significant digit.
     * The only five-digit mantissa in the fixed acquisition tables is
     * 11875 (1.1875, 11.875 or 118.75 in the chosen unit). */
    ldr r2, [sp, #0x20]
    movw r3, #1187
    cmp r2, r3
    ldreq r1, [sp, #0x10]
    movweq r2, #11875
    addeq r1, r1, #1
    streq r1, [sp, #0x10]
    streq r2, [sp, #0x20]
    b 0x4001b84c

/* The two stock channel buttons have already toggled the enable byte.
 * The current editing target can now be off (even when re-enabling one
 * input after both were off). Select the sole visible input only here.
 * Retain the user's explicit CH selection everywhere else, including
 * Math, hidden traces, and XY, which can force the inputs back on. */
.section .toggle_ch1,"ax"
    bl on_channel_toggle
.section .toggle_ch2,"ax"
    bl on_channel_toggle
/* Tail between the last .math_heat linker stub and the first unpacked
 * GB glyph at 0x40000040 + 0xea0 * 28 in Tedval 0.2.7. */
.section .channel_target,"ax"
.global on_channel_toggle
on_channel_toggle:
    ldrb r2, [r1, #0x652]       /* replaced instruction, result for stock CMP */
    cmp r2, #0
    bxne lr
    ldrb r3, [r1, #0x664]
    cmp r3, #1
    bxhi lr
    ldrbeq ip, [r1, #0x102]
    ldrbne ip, [r1, #0x3e]
    cmp ip, #0
    bxne lr
    eor r3, r3, #1
    ldr ip, =0x40017254         /* math_trace_hidden_mask */
    ldrb ip, [ip]
    lsr ip, ip, r3
    tst ip, #1
    bxne lr
    cmp r3, #0
    ldrbeq ip, [r1, #0x3e]
    ldrbne ip, [r1, #0x102]
    cmp ip, #1
    strbeq r3, [r1, #0x664]
    bx lr
.ltorg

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

/* Preserve the native XY/Roll guards, cursor geometry and row painter.
   The former calculation leaves r8 = 0x802 and selects text mode 2. */
.section .cursor_data,"ax"
    bl cursor_values
    b .Lcursor_finish
.section .cursor_math,"ax"
    push {r4,lr}
    bl cursor_math
    pop {r4,pc}
.global stock_cursor_scale
.type stock_cursor_scale,%function
stock_cursor_scale:
    b 0x400301e0
.Lcursor_finish:
    mov r0, r6          /* native SYS pointer loaded at 0x400317ac */
    bl cursor_top
    str r0, [sp, #4]    /* panel origin used by every label and value */
    movw r8, #0x802
    mov r0, #2
    b 0x40031a3c
/* Retain the A32 entries used by stock panel backgrounds, measurement
   rows and the touch check. All three use the same origin and spacing. */
.section .cursor_spacing,"ax"
    push {r4,lr}
    bl cursor_rows
    pop {r4,pc}
.section .cursor_bottom,"ax"
    push {r4,lr}
    bl cursor_end
    pop {r4,pc}
/* Retain both A32 entries for physical and Math measurements. */
.section .measure_edges,"ax"
    b .Lmeasure_draw
.section .measure_rows,"ax"
.Lmeasure_draw:
    push {r4,lr}
    mov r0, #0
    mov r1, #0
    bl measure_rows
    pop {r4,pc}
/* Retain the factory formatter. Only change the origin of text alongside
   the left arrows. Header x is the existing local at sp+12. */
.section .cursor_fill,"ax"
    bl cursor_row_fill
.section .cursor_hpos,"ax"
    bl cursor_time_origin
.section .cursor_vpos,"ax"
    bl cursor_volt_origin

.section .cursor_bridges,"ax"
.thumb
.global cursor_row_fill
.thumb_func
cursor_row_fill:
    push {r4,lr}
    bl cursor_fill
    str r0,[sp,#20]
    pop {r4,pc}
.balign 4
.global cursor_time_origin
.thumb_func
cursor_time_origin:
    push {r4,lr}
    ldr r0,[sp,#12]
    add r0,r7
    lsl r1,r7,#2
    bl cursor_x
    subs r0,#8
    pop {r4,pc}
.balign 4
.global cursor_volt_origin
.thumb_func
cursor_volt_origin:
    push {r0-r3,r4,lr}
    mov r0,r1
    mov r1,r2
    bl cursor_x
    str r0,[sp]
    pop {r0-r3,r4,lr}
    ldr ip,=0x4003270c
    bx ip
.ltorg
.arm
.section .cursor_h1,"ax"
    bl cursor_units
.section .cursor_h2,"ax"
    bl cursor_units
.section .cursor_dt,"ax"
    bl cursor_units
.section .cursor_df,"ax"
    bl cursor_units
/* Only coincident cursors have a zero reciprocal in the supported range.
   A dash replaces the value and the unit, with the original D-F label. */
.section .cursor_df_text,"ax"
    ldrd r2, r3, [sp, #0x20]
    orrs ip, r2, r3
    ldrb ip, [sp, #0x14]
    str ip, [sp]
    uxth r0, r10
    ldrh r1, [sp, #0x1c]
    beq 1f
    bl 0x4002d6f8
    b 0x400321b0
1:  adr r2, 2f
    bl 0x4002ce7c
    mov r0, #2
    bl 0x4002dc40
    b 0x40032244
2:  .asciz "--"
    .balign 4

/* The block routines count halfwords (copy) and words (clear). Both LCD buffers
 * are word-aligned, disjoint, and the length is a multiple of 16. Keep the
 * existing fb_present epilogue and its cache maintenance call unchanged. */
.equ FRAME_BYTES, 1022 * 600 * 2
.section .frame_copy,"ax"
    movw r2, #:lower16:(FRAME_BYTES/2)
    movt r2, #:upper16:(FRAME_BYTES/2)
    sub sp, sp, #4
    ldr r1, [pc, #224]          /* 0x40034524, scene */
    ldr r0, [pc, #212]          /* 0x4003451c, LCD */
    bl 0x40035728               /* aligned halfwords */
.section .frame_clear,"ax"
    movw r2, #:lower16:(FRAME_BYTES/4)
    movt r2, #:upper16:(FRAME_BYTES/4)
    mov r1, #0
    ldr r0, [r0]
    b 0x4003570c                /* aligned words */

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

/* Both gallery types share the list and the preallocated preview cache.
   Keep the installed ARM ABI, including the two Save cancellation paths. */
.macro gallery name, fn, a=-1, b=-1
    .section .\name,"ax"
    .balign 4
    .if \a >= 0
    mov r0, #\a
    .endif
    .if \b >= 0
    mov r1, #\b
    .endif
    push {r4, lr}
    blx \fn
    pop {r4, pc}
.endm

gallery screen_index, galleryLoad, 0
.global galleryOwner
galleryOwner:
    .byte 0
.global galleryPartial
galleryPartial:
    .byte 0
    .balign 4
gallery wave_index, galleryLoad, 1
gallery screen_publish, gallerySave, 0
gallery wave_publish, gallerySave, 1
.section .wave_ui_open,"ax"
    blx galleryOpen
.section .screen_saved,"ax"
    beq screen_error
.section .wave_saved,"ax"
    beq wave_error
.section .screen_done,"ax"
    bl screen_save_index
.section .wave_done,"ax"
    bl wave_save_index
.section .gallery_errors,"ax"
screen_save_index:
    push {r4,lr}
    bl 0x40034920
    pop {r4,lr}
    cmp r0, #0
    bxne lr
screen_error:
    bl 0x40034284
    mov r0, #0
    blx galleryAlert
    b 0x400350ec
wave_save_index:
    push {r4,lr}
    bl 0x4003596c
    pop {r4,lr}
    cmp r0, #0
    bxne lr
wave_error:
    bl 0x40034284
wave_full:
    mov r0, #0
    blx galleryAlert
    b 0x400361c0
gallery screen_path, galleryPath, -1, 0
gallery wave_path, galleryPath, -1, 1
gallery screen_delete, galleryRemove, 0, 1
gallery wave_delete, galleryRemove, 1, 1
gallery screen_prune, galleryRemove, 0, 0
gallery wave_prune, galleryRemove, 1, 0
gallery screen_read, galleryBitmap, 0
gallery screen_current, galleryBitmap, 1
gallery wave_read, galleryWave, 0
gallery wave_current, galleryWave, 1
gallery_return:
    push {r4, lr}
    blx galleryReturn
    pop {r4, pc}
.section .wave_return,"ax"
    b gallery_return
gallery wave_write, galleryWrite
gallery wave_preview, galleryPreview
gallery wave_decode, galleryDecode
gallery wave_encode, galleryEncode

.macro reserve_file wave, cancel
    push {r4, lr}
    mov r0, #\wave
    blx galleryReserve
    pop {r4, lr}
    cmp r0, #0
    bxne lr
    b \cancel
.endm
.section .screen_slot,"ax"
    reserve_file 0, screen_error
.section .wave_slot,"ax"
    reserve_file 1, wave_full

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
.section .wave_space,"ax"
    blx gallerySpace
    cmp r0, #1
    nop
.section .bmp_create,"ax"
    mov r2, #7                /* FA_CREATE_NEW never overwrites an orphan */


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
    cmp r2, ip, lsr #1          /* index slots count bytes, CAP records use halfwords */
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
/* The index publishes a new ID. Write and close the data file first.
   On a failed write or close cap_write_guard suppresses publication.
   The original, opposite order could put a phantom item in the browser. */
.section .cap_first_data,"ax"
    bl 0x40036d10
.section .cap_publish,"ax"
    b 0x40036c54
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

/* GEN offset reserves the larger half on odd Vpp settings. DC has
 * no AC component, even when the previous waveform had a large Vpp. */
.section .gen_peak,"ax"
    b amp_half
.section .gen_ring,"ax"
    b 0x4004d050                /* five cycles, same 5 MHz limit as Multi */
.section .gen_source,"ax"
    b gen_length
.section .gen_wave,"ax"
    ldr pc, [pc, #-4]
    .word build_cycle
amp_half:
    ldrb r2, [r5, #-2]
    cmp r2, #13
    moveq r0, #0
    addne r0, r0, #1
    b 0x4004cfa0
gen_length:
    ldr lr, [r1, ip]
    cmp lr, #2000
    movhi lr, #0
    b 0x4004d148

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
    /* No seek needed after FA_CREATE_NEW. Check for full volume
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

#include "plus/autoset.inc"

.arm
/* GT911 veneers keep both public register entry points, the physical
   scheduler and the installed local/remote arbitration at 0x40049954. */
.section .touch_write,"ax"
    ldr ip,=touchWrite
    bx ip
.ltorg
.section .touch_read,"ax"
    ldr ip,=touchRead
    bx ip
.ltorg
.section .touch_entry,"ax"
    push {r4,r5,lr}
    sub sp,sp,#12
    ldr r0,[r0]
    str r0,[r1]
    blx touchSample
    mov r4,r0,lsr #31
    uxth r1,r0
    ubfx r2,r0,#16,#15
    b 0x40049954
.global touchHeld, touchTick, touchBlocked
touchHeld:    .word 0
touchTick:    .word 0
touchBlocked: .word 0

/* Keep the factory floor(raw mean) and all ten native thresholds intact.
   Only the System/USB voltage uses the complete sum and count. The short
   path via 0x4004a490..0x4004a4a8 and 0x4004a2d0..304 uses only s0-s2. */
.arm
.fpu vfpv3-d16
.section .power_mean,"ax"
    b power_keep
.section .power_reading,"ax"
    b power_report
.section .power_math,"ax"
power_keep:
    vmov s6,ip
    vmov s7,r2
    udiv r2,ip,r2
    b 0x4004a490
power_report:
    ldr r3,=0x4004a4ac
    cmp lr,r3
    bne 0x40031a68       /* ordinary conversion without buffered samples */
    push {r0-r2,lr}     /* same saved frame as capture_battery */
    vcvt.f64.u32 d2,s6
    vcvt.f64.u32 d3,s7
    vdiv.f64 d2,d2,d3
    vcvt.f64.f32 d3,s1  /* factory slope */
    vmul.f64 d2,d2,d3
    vldr s0,[r2]        /* offset and trim */
    vcvt.f64.f32 d3,s0
    vadd.f64 d2,d2,d3
    vldr s0,[r2,#4]
    vcvt.f64.f32 d3,s0
    vadd.f64 d2,d2,d3
    vcvt.s32.f64 s0,d2  /* retain whole-millivolt convention of 4a300 */
    vmov r0,s0
    b 0x40031a6c         /* call battery_commit, restore floor mV and CMP */
.ltorg

/* MS5351M. Release PE20/21, keep other PE bits (FPGA bus) intact.
   Restore the original public entry points before and after Plus boot. */
.arm
.section .clock_init,"ax"
    mov r3,#0
    push {r3,lr}
    ldr r0,=0x01c20890
    mov r1,#20
    mov r2,#0
    bl 0x400631d4
    ldr r0,=0x01c20890
    mov r1,#21
    mov r2,#0
    pop {r3,lr}
    b 0x400631d4
.ltorg
.section .clock_status,"ax"
clockState:
    .word 0,0,0,0,0,0,0,0,0,0
.section .clock_acq,"ax"
    mov r1,#0
    ldr ip,=clockProgram
    bx ip
.ltorg
.section .clock_gen,"ax"
    mov r1,#1
    ldr ip,=clockProgram
    bx ip
.ltorg
.section .clock_arm,"ax"
    b checkClock
.section .clock_dac,"ax"
    b checkDac
.section .clock_util,"ax"
checkClock:
    ldr r0,=clockState
    ldr r0,[r0,#16]
    cmp r0,#0
    beq 1f
    push {r4,lr}
    blx clockRecover
    pop {r4,lr}
    mov r1,#0
    cmp r0,#0
    ldrne r0,=0x40544e68
    strbne r1,[r0,#0x38]
    strbne r1,[r0,#0x279]
    bxne lr
1:  ldr r0,=jobState
    ldr r0,[r0,#12]
    bics r0,r0,#4
    beq 2f
    push {r4,lr}
    blx jobRecover
    ldr r0,=0x40544e68
    mov r1,#0
    strb r1,[r0,#0x38]
    strb r1,[r0,#0x279]
    pop {r4,pc}
2:  ldr r0,=0x40544e68
    b 0x400419e4
checkDac:
    ldr r0,=clockState
    ldr r0,[r0,#20]
    cmp r0,#0
    ldreq r0,=jobState
    ldreq r0,[r0,#12]
    tsteq r0,#4
    beq 1f
    blx clockMute
1:  mov r0,#0x31
    b 0x4004ed8c
.ltorg

.arm
/* Keep the original job writer, echo + validity checks, result and
   adaptive timing. Both missing handshakes reach its failure exit. */
.section .job_start,"ax"
    ldr ip,=jobStart
    bx ip
.ltorg
jobState:
    .word 0,0,0,0,0,0
.section .job_route,"ax"
    b jobReady
.section .job_ready,"ax"
jobReady:
    cmp r0,#0
    beq 0x4004a134
    b 0x4004a0f0
.section .job_finish,"ax"
    blx jobFinish
.section .job_failed,"ax"
    blx jobFailed

.arm
/* Use the stock encoders including v0.2.7's Math and order records.
   Return zero to its config_load_fields hook only on an intact page. */
.macro settingsPair id, number
.section .cfg_save_\id,"ax"
    mov r0,#\number
    b configWrite
.section .cfg_load_\id,"ax"
    mov r0,#\number
    b configRead
.endm
settingsPair b, 1
settingsPair c, 2
settingsPair d, 3
settingsPair f, 5
settingsPair g, 6
.section .cfg_save_user,"ax"
    mov r0,#0
    b configWrite
.section .cfg_load_user,"ax"
    blx recordLoad
.section .cfg_save_e,"ax"
    mov r0,#4
    b configWrite
.section .cfg_load_e,"ax"
    ldr ip,=recordFirst
    bx ip
configRead:
    ldr ip,=recordLoad
    bx ip
configWrite:
    ldr ip,=recordStore
    bx ip
.ltorg
.global configState
configState:
    .word 0,0
.section .cfg_reset,"ax"
    mov r0,#0
    b configReset
configResume:
    mov r0,#1
configReset:
    ldr ip,=recordReset
    bx ip
.ltorg
.section .cfg_factory,"ax"
    push {r4,r5,r6,lr}
    blx recordCheck
    ldr r5,[pc,#0x7c]
    ldr r4,[pc,#0x110]
    cmp r0,r4
.section .cfg_resume,"ax"
    bl configResume
.section .cfg_buttons,"ax"
    push {r4,r5,r6,lr}
    blx recordButtons
    cmp r0,#0
    popeq {r4,r5,r6,pc}
    /* Same 16-byte frame as push {r4,r5,lr} and sub sp,sp,#4. */
    pop {r4,r5,r6,lr}
    push {r4,r5,lr}
    sub sp,sp,#4
    cmp r0,#2
    beq 0x4005594c
    ldr r0,=0x42e64520
    ldrh r1,[r0,#0x76]
    ldrh r2,[r0,#0x7a]
    add r4,r1,r2,lsr #1
    ldrh r3,[r0,#0x78]
    ldrh r1,[r0,#0x7c]
    add r5,r3,r1,lsr #1
    b 0x40055914
.ltorg

.arm
.section .spi_reset,"ax"
    mov r0,r8
    blx spiReset
    cmp r0,#0
    popne {r4,r6,r7,r8,r9,pc}
.section .spi_len,"ax"
    b spiCpu
.section .spi_xfer,"ax"
spiCpu:
    ldr ip,=spiTransfer
    bx ip
.ltorg
.section .spi_save,"ax"
    ldr ip,=spiWrite
    bx ip
.ltorg
.section .spi_flag,"ax"
    bl 0x40043874
    bl checkUpdateFlag
.section .spi_blocks,"ax"
checkUpdateFlag:
    cmp r0,#0
    beq 0x40067574
    bx lr

.arm
.macro numEntry section, fn
.section .\section,"ax"
    ldr ip,=\fn
    bx ip
.ltorg
.endm
numEntry key_open, numberReset
numEntry key_char, numberAdd
numEntry key_erase, numberErase
numEntry key_sign, numberSign
numEntry key_parse, numberParse
.section .key_unit,"ax"
    blx numberParse
    cmp r0,#0
    beq 0x4005ff70
    b keyClose
.section .key_open,"ax"
keyClose:
    add sp,sp,#4
    pop {lr}
    b 0x4005fb44

.arm
numEntry axis_entry, axisLimits
numEntry axis_range, axisScale
.section .axis_start,"ax"
    pop {r4,r5,r6,lr}
    ldr pc,=axisAuto
.ltorg
