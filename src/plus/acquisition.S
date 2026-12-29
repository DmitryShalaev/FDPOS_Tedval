/* Original entry points for the in-place Q6 filters. Only the valid
   N-W+1 means are defined. acq_mean crops the span before smoothing. */
.syntax unified
.arm

/* The IRQ stack is already 8-byte aligned. Switching to SVC and pushing
   just lr misaligned calls whenever the foreground was itself aligned.
   The GIC dispatch and all three drivers run with IRQ masked. No nested
   enable or SVC is issued by these handlers. Preserve the AAPCS scratch
   registers too, including d0-d7 for our VFPv3-D16 build. VFP is enabled
   before the first interrupt. Use the same FPSCR as Reset_Handler. */
.section .irq_context,"ax"
    push {r0-r3,ip,lr}
    mrs r0,spsr
    vmrs r1,fpscr
    push {r0,r1}
    vpush {d0-d7}
    mov r0,#0x02000000
    vmsr fpscr,r0
    bl 0x400668e4
    vpop {d0-d7}
    pop {r0,r1}
    vmsr fpscr,r1
    msr spsr_fsxc,r0
    pop {r0-r3,ip,lr}
    subs pc,lr,#4

/* Preserve the rotation of FPGA selector 0x15. Only one bank is armed
   in Normal. The history is not changed until that bank has completed. */
.section .normal_history,"ax"
    ldrh r0,[r7,#0x32]
    ldrh r1,[r7,#0x34]
    cmp r0,r1
    movlo r0,#0
    addhs r0,r1,#1
    strh r0,[r7,#0x34]
    mov r0,#1
    strh r0,[r7]
    b 0x400414f4

/* Reached after both active input transfers, before the first statistic.
   Never shift the unused 201000-word capacity or touch disabled inputs.
   Copy from the last live record backwards, each copy is nonoverlapping. */
normal_commit:
    ldrb r0,[r5,#0x27a]
    cmp r0,#2
    bne normal_stats
    push {r4,r8-r11,lr}
    ldr r4,[r6,#0x14]
    ldrh r0,[r7,#0x32]
    ldrh r1,[r7,#0x36]
    sub r2,r0,#1
    cmp r2,#49
    movhi r0,#1
    cmp r1,r0
    addlo r1,r1,#1
    movhs r1,r0
    ldr r3,=201000
    udiv r3,r3,r1
    cmp r4,r3
    movhi r1,#1
    strh r1,[r7,#0x36]
    subs r8,r1,#1
    beq history_done
    add r9,r5,#0x2c4
history_move:
    mul r10,r8,r4
    add r2,r9,r8,lsl #2
    str r10,[r2]
    add ip,r10,r4,lsr #1
    str ip,[r2,#0xc8]
    str r4,[r2,#0x190]
    ldrb r0,[r5,#0x3e]
    cmp r0,#0
    ldrne r0,=0x42ac7cf4
    blne history_channel
    ldrb r0,[r5,#0x102]
    cmp r0,#0
    ldrne r0,=0x42b29f44
    blne history_channel
    subs r8,r8,#1
    bne history_move
history_done:
    pop {r4,r8-r11,lr}
normal_stats:
    mov r0,#0
    b 0x40032a58
history_channel:
    add r0,r0,r10,lsl #1
    sub r1,r0,r4,lsl #1
    mov r2,r4
    b 0x40035728
.ltorg

.section .normal_ready,"ax"
    bl normal_commit

.section .acq_fir,"ax"
    cmp r0,#1
    bxhi lr
    ldr ip,=0x40544e68
    add r2,ip,r0,lsl #2
    ldrbne r1,[ip,#0x3e]
    ldrbeq r1,[ip,#0x102]
    cmp r1,#0
    bxeq lr
    ldr r1,[ip,#0x7bc]
    ldr r2,[r2,#0x7b4]
    movw r3,#0x662
    ldrh r0,[ip,r3]
    sub r3,r0,#2
    cmp r3,#254
    bxhi lr
    subs r1,r1,r0
    bxlo lr
    /* Without enough guard samples there is no complete filtered
       record. Preserve the unmodified input instead of a partial tail. */
    ldr r3,[ip,#0x2b0]
    add ip,r1,#1
    cmp ip,r3
    bxlo lr
    push {r4-r7,lr}
    /* m = ceil(2^32 / W). With W <= 256, sum < 2^24, so
       0 <= sum*m/2^32 - sum/W < 1/256 <= 1/W. UMULL's high
       word gives the exact floor, even for the 10/20/51/102 taps. */
    mvn r3,#0
    udiv r3,r3,r0
    add r3,r3,#1
    mov r4,r2
    mov r5,#0
    sub r0,r0,#1
1:  ldrh ip,[r4],#2
    subs r0,r0,#1
    add r5,r5,ip
    bne 1b
2:  ldrh ip,[r4],#2
    ldrh r6,[r2]
    add r5,r5,ip
    subs r1,r1,#1
    umull ip,r7,r3,r5
    sub r5,r5,r6
    strh r7,[r2],#2
    bhs 2b
    pop {r4-r7,pc}
.ltorg

/* Preserve the factory 3/6 adjacent-pair passes and truncation toward
   zero. There are exactly N-1 pairs. Carry the updated right sample in
   a register for the next pair, writing it to RAM once it is final. */
.section .acq_smooth,"ax"
    cmp r0,#1
    bxhi lr
    ldr ip,=0x40544e68
    add r2,ip,r0,lsl #2
    ldrbne r1,[ip,#0x3e]
    ldrbeq r1,[ip,#0x102]
    ldrb r3,[ip,#0x70d]
    cmp r1,#0
    cmpne r3,#0
    bxeq lr
    ldr r3,[ip,#0x7bc]
    cmp r3,#2
    bxlo lr
    ldr r2,[r2,#0x7b4]
    cmp r0,#0
    ldrbeq r0,[ip,#0x41]
    ldrbne r0,[ip,#0x105]
    ldr r1,[ip,#0x1c0]
    push {r4-r8,lr}
    cmp r0,#12
    moveq r0,#15
    moveq r4,#6
    movne r0,#5
    movne r4,#3
    mul r5,r0,r1
    rsb r6,r5,#0
1:  mov ip,r2
    sub lr,r3,#1
    ldrh r1,[ip]
2:  ldrh r0,[ip,#2]
    sub r7,r1,r0
    cmp r7,r5
    movgt r7,r5
    cmp r7,r6
    movlt r7,r6
    add r7,r7,r7,lsr #31
    sub r8,r1,r7,asr #1
    add r1,r0,r7,asr #1
    subs lr,lr,#1
    strh r8,[ip],#2
    bne 2b
    strh r1,[ip]
    subs r4,r4,#1
    bne 1b
    pop {r4-r8,pc}
.ltorg

/* System calibration supplies a private buffer through 0x400406a4.
   The caller checks the return status before using a single byte. */
.section .csi_single,"ax"
    push {r4-r8,lr}
    mov r4,r0
    add r5,r4,#1
    mov r7,r1
    ldr r6,=0x40544e68
    b csi_lane
.ltorg

/* Same three entry points and order for the 8 / 4+4 ADC lanes. */
.section .csi_banks,"ax"
    mov r0,#0
    mov r1,#8
    b csi_run
.org 32
    mov r0,#0
    mov r1,#4
    b csi_run
.org 64
    mov r0,#4
    mov r1,#8
    b csi_run

.section .csi_code,"ax"
csi_run:
    push {r4-r8,lr}
    mov r4,r0
    mov r5,r1
    ldr r6,=0x40544e68
    ldr r0,=0x42e18074
    ldr r8,[r0,#0x50]
    cmp r8,#0
    beq csi_abort
    ldr r7,=0x42df76d4
    movw r0,#0x2134
    mla r7,r4,r0,r7
csi_lane:
    bl 0x4003fab8
    mov r0,r4
    bl 0x4003fa94
    mov r0,#1
    bl 0x40049094
    mov r0,r7
    bl 0x40066030
    mov r0,#0
    bl 0x40042c40
    mov r0,#0
    strb r0,[r6,#0x70e]
    bl 0x400660ac
    bl 0x4003f9f8
    /* Timer 0 is stopped here. Bound the number of flag reads even
       if both the FPGA and the interrupt controller stop responding. */
    mov r8,#0x200000
1:  ldrb r0,[r6,#0x70e]
    cmp r0,#0
    bne csi_release
    subs r8,r8,#1
    bne 1b
    /* Sample the same FD_PD bit as the ISR one last time, including
       its write-one-to-clear. A delayed IRQ can still complete the lane. */
    bl 0x40065eb0
    ldrb r8,[r6,#0x70e]
    ldr r0,=0x43be0fc0
    cmp r8,#0
    addeq r0,r0,r4,lsl #2
    addne r0,r0,#32
    ldr r1,[r0]
    add r1,r1,#1
    str r1,[r0]
csi_release:
    bl 0x4003fa04
    cmp r8,#0
    bne csi_resume
    /* CSI still capture, channel 0. Deassert PE0 first. Stop the
       transfer and acknowledge pending frame-done before rearming. */
    mov r0,#0
    mov r1,#1
    mov r2,#0
    bl 0x40065ea0
    mov r0,#0
    mov r1,#0
    mov r2,#2
    bl 0x40065eac
csi_resume:
    mov r0,#0
    bl 0x40042c1c
    mov r0,#0
    bl 0x40049094
    bl 0x40066108
    cmp r8,#0
    beq csi_abort
    movw r0,#0x2134
    add r4,r4,#1
    add r7,r7,r0
    cmp r4,r5
    blo csi_lane
    mov r0,#1
    pop {r4-r8,pc}
csi_abort:
    strb r8,[r6,#0x38]
    strb r8,[r6,#0x279]
    pop {r4-r8,lr}
    mov r0,#0
    ldr r1,=0x4004f6e0
    cmp lr,r1
    strbeq r0,[r4,#0x18]
    beq 0x4004f888             /* ADC walking-bit POST failed */
    ldr r1,=0x400413c8
    sub r1,lr,r1
    cmp r1,#0x500
    bxhs lr                   /* calibration or phase measurement */
    ldr r0,=0x400417e4
    cmp lr,r0
    blo 0x4004178c             /* restore Normal depth, finish DPO */
    /* Only 0x40041994 calls the Roll step at 0x400417e4. Discard its
       saved registers and exit the sweep before copy/progress/rearm. */
    add sp,sp,#4
    pop {r4-r7,lr}
    b 0x400419c4
.ltorg

/* A lane is a stream of unsigned ADC bytes. Gain, zero, signed
   correction and display zoom are constant for exactly one call. */
.section .adc_convert,"ax"
    cmp r0,#7
    cmpls r1,#1
    bxhi lr
    ldrh ip,[sp,#8]
    cmp ip,#0
    bxeq lr
    push {r3-r11,lr}
    mov lr,ip
    ldr r10,=0x40544e68
    ldrh r4,[sp,#40]
    ldrh r5,[sp,#44]
    ldrh r8,[sp]
    add r6,r2,r4,lsl #1
    lsl r8,r8,#1
    movw r3,#0x6f2
    ldrh r3,[r10,r3]
    add r3,r3,r5
    add r2,r3,lr
    movw r5,#8500
    cmp r2,r5
    bhi adc_return
    ldr r7,=0x42df76d4
    mla r7,r0,r5,r7
    add r7,r7,r3
    ldr r9,=0x42e53a1c
    add r9,r9,r0,lsl #2
    ldr ip,[r9]
    ldr r3,[r9,#32]
    cmp r1,#0
    ldrbeq r2,[r10,#0x41]
    ldrbne r2,[r10,#0x105]
    cmp r2,#20
    bhs adc_return
    add r9,r10,r2,lsl #2
    cmp r1,#0
    ldreq r2,[r9,#0x1c4]
    ldrne r2,[r9,#0x214]
    mul ip,r2,ip
    mov r2,#1000
    sdiv ip,ip,r2
    ldrb r2,[r10,#0x1b8]
    mls r3,r2,ip,r3
    mov r9,#192
    mla r9,r1,r9,r10
    ldr r0,[r9,#0xe0]
    ldr r2,[r9,#0x60]
    ldr r5,[r10,#0x264]
    ldr r9,[r10,#0x1c0]
    ldrh r4,[r10,#10]
    mul r2,r9,r2
    mul r4,r9,r4

    /* Retain both signed floor shifts. Rounding just once after a
       combined multiply can shift the trace by several Q6 units. */
.macro adc_scale value
    rsb r1,r2,\value,asr r5
    mul r1,r0,r1
    add r1,r2,r1,asr #5
    bic r1,r1,r1,asr #31
    cmp r1,r4
    movhi r1,r4
.endm
    cmp lr,#384
    bhs adc_table
adc_direct:
    ldrb r1,[r7],#1
    mla r1,ip,r1,r3
    adc_scale r1
    subs lr,lr,#1
    strh r1,[r6],r8
    bne adc_direct
adc_return:
    pop {r3-r11,pc}
adc_table:
    /* Local 256-word table. No persistent state across calibration,
       input swaps, offset, range or overdrive changes. */
    sub sp,sp,#1024
    mov r9,sp
    add r10,sp,#1024
1:  adc_scale r3
    add r3,r3,ip
    str r1,[r9],#4
    cmp r9,r10
    blo 1b
    and r4,lr,#3
    lsr lr,lr,#2
2:  ldrb r0,[r7]
    ldrb r1,[r7,#1]
    ldrb r2,[r7,#2]
    ldrb r3,[r7,#3]
    ldr r0,[sp,r0,lsl #2]
    ldr r1,[sp,r1,lsl #2]
    ldr r2,[sp,r2,lsl #2]
    ldr r3,[sp,r3,lsl #2]
    strh r0,[r6],r8
    strh r1,[r6],r8
    strh r2,[r6],r8
    strh r3,[r6],r8
    add r7,r7,#4
    subs lr,lr,#1
    bne 2b
    cmp r4,#0
    beq 4f
3:  ldrb r0,[r7],#1
    ldr r0,[sp,r0,lsl #2]
    strh r0,[r6],r8
    subs r4,r4,#1
    bne 3b
4:  add sp,sp,#1024
    pop {r3-r11,pc}
.ltorg

/* CSI0 RAW8, one line. There is exactly one caller, 0x4006602c.
   It sets the starts to 0, width in bytes, height and both counts to 1.
   The original generic video driver loaded uninitialized Y / C strides
   and plane height from the stack. Write only the fields of the V3s
   channel registers and retain reserved bits through the BSP helper. */
.section .csi_size,"ax"
    push {r4-r6,lr}
    ldr r4,=0x42e68c50
    ldr r4,[r4,r0,lsl #2]
    ldr r5,[r2,#4]
    cmp r5,#8192
    movhs r5,#0
    str r5,[r2,#0x50]            /* total RAW8 bytes */
    cmp r5,#0
    popeq {r4-r6,pc}
    ldr r6,=0x1fff1fff
    add r0,r4,#0x80
    mov r1,r6
    lsl r2,r5,#16
    bl 0x40065894
    add r0,r4,#0x84
    mov r1,r6
    mov r2,#0x10000
    bl 0x40065894
    add r0,r4,#0x88
    ldr r1,=0x3fff3fff
    mov r2,r5
    bl 0x40065894
    mov r0,#0
    pop {r4-r6,pc}
.ltorg

/* Preserve the service entry points for the pinned 0.2.7 image. */
.section .factory_sum,"ax"
    b factorySum
.section .factory_lanes,"ax"
    b factoryLanes
.section .factory_offset,"ax"
    b factoryOffset
.section .factory_system,"ax"
    b factorySystem
.section .factory_save,"ax"
    mov r0,#0
    b factoryStore

/* Saturate below the first calibrated timebase too. A negative index
   selected the preceding lane's final entry, even with valid tables. */
.section .factory_row,"ax"
    b factoryPick

/* A missed transfer must fail the multiplex test even if the previous
   valid DC value happened to agree with the requested level. */
.section .factory_mux_hi,"ax"
    bl check_mux
.section .factory_mux_lo,"ax"
    bl check_mux
.section .factory_system,"ax"
check_mux:
    push {r4,lr}
    bl 0x400419cc
    pop {r4,lr}
    ldrb r0,[r5,#0x38]
    cmp r0,#0
    bxne lr
    b 0x4004b074

/* Faults propagate through the original 5-round trim searches. No
   failed bank may take part in the sign test or survive as a trim. */
.section .factory_load,"ax"
    mov r0,#0
    b factoryLoad
.section .factory_trim_load,"ax"
    mov r0,#1
    b factoryLoad
.section .factory_trim_save,"ax"
    mov r0,#1
    b factoryStore
.section .factory_trim,"ax"
    b factoryTrim
.section .factory_phase8,"ax"
    mov r1,#0
    b factoryPhase
.section .factory_phase4,"ax"
    b factoryPhase
.section .factory_guard8,"ax"
    b phase8_result
.section .factory_guard4,"ax"
    b phase4_result
.section .factory_system,"ax"
phase8_result:
    bl 0x40064e0c
    cmp r0,#0
    bne 0x40064674
    mov r6,#0
    b 0x400647e0
phase4_result:
    bl 0x4006529c
    cmp r0,#0
    bne 0x40064988
    mov r6,#0
    b 0x40064c18
