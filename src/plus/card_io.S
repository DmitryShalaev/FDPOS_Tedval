/* Keep all stock A32 entry points. The media drivers are called by
 * FatFs, the maintenance menu and USB mass storage. */
.syntax unified
.arm

.macro entry slot, func
.section .\slot,"ax"
    ldr ip, =\func
    bx ip
    .ltorg
.endm
.macro route slot, func, write
.section .\slot,"ax"
    mov ip, #\write
    push {ip, lr}
    blx \func
    pop {ip, pc}
.endm

entry card_init, cardInitialize
entry card_ioctl, cardControl
entry card_range, cardRange
entry card_geometry, cardGeometry
route card_load, cardDisk, 0
route card_store, cardDisk, 1
route card_read, cardTransfer, 0
route card_write, cardTransfer, 1

/* f_getfree reports clusters. Return bytes, saturating at UINT32_MAX.
 * The only clients use this value for a minimum-free-space test. */
.section .card_free,"ax"
    b freeBytes
.section .card_more,"ax"
freeBytes:
    umull r2, r3, ip, r0
    orrs r3, r3, r2, lsr #23
    lsleq r0, r2, #9
    mvnne r0, #0
    pop {pc}

/* Preserve the board-specific pin assignment and clock setup. */
.section .card_identify,"ax"
    mov r0, r4
    blx cardIdentify
    add sp, sp, #0x28
    pop {r4-r8, pc}

entry card_setup, cardSetup

.section .card_clock,"ax"
    b clockResult
.section .card_enabled,"ax"
    b enableResult
.section .card_more,"ax"
clockResult:
    cmp r0, #0
    moveq r0, r4
    beq 0x40068998
    b clockError
enableResult:
    cmp r0, #0
    moveq r0, #2
    beq 0x400689d8
clockError:
    add sp, sp, #0x28
    pop {r4-r8, pc}

/* SMHC0. Bound the self-clearing DMA reset and propagate its failure
 * through the controller's existing reset, W1C and cache cleanup. */
.section .card_reset,"ax"
    b resetDma
.section .card_submit,"ax"
    b startDma
.section .card_more,"ax"
resetDma:
    mov r0, #0x100000
1:
    ldr r1, [r6]
    tst r1, #1
    beq 0x40067c9c
    subs r0, r0, #1
    bne 1b
    mvn r0, #0
    b 0x40067cf4
startDma:
    cmp r0, #0
    beq 0x40067e4c
    mov r5, r0
    b 0x40067fec

/* Command complete does not imply data complete. Use the existing
 * DATA_OVER / AUTO_COMMAND_DONE timeout before waiting for IDMA. */
.section .card_later,"ax"
    b 0x40067ea0
.section .card_done,"ax"
    b 0x40067d1c
.section .card_idma,"ax"
    bne 0x40067fec
    cmp r6, #0
    beq 0x40067f48
    ldr r0, [r7, #4]
    tst r0, #1
    movne ip, #2            /* receive interrupt */
    moveq ip, #1            /* transmit interrupt */
    mov fp, sl
    movw r3, #0x634         /* bus, descriptor, card, abnormal, abort */
1:
    ldr r0, [r4, #0x88]
    tst r0, r3
    bne 2f
    tst r0, ip
    bne 0x40067f48
    subs fp, fp, #1
    bne 1b
2:
    mvn r5, #151
    b 0x40067fec

/* EP1 callbacks and geometry initialization in mass-storage mode. */
entry mass_in, massIn
entry mass_out, massOut
entry mass_geom, massGeometry

.section .mass_bus,"ax"
    blx massBusReset       /* returns r0 = 0 as in the original IRQ */
.section .mass_request,"ax"
    mov r0, r4
    blx massRequest
    add sp, sp, #12
    pop {r4, r5, pc}

/* PLL_PERIPH0 = 24 MHz * N * K / 2. Bypass supplies 24 MHz.
 * Divide the constant first. The doubled rate can overflow int32.
 * This only reads the PLL configuration, it never clocks the CPU. */
.section .card_pll,"ax"
    ldr r1, =0x01c20028
    ldr r1, [r1]
    ldr r0, =24000000
    tst r1, #0x02000000
    bxne lr
    ubfx r2, r1, #8, #5
    ubfx r3, r1, #4, #2
    add r2, r2, #1
    add r3, r3, #1
    mul r1, r2, r3
    lsr r0, r0, #1
    mul r0, r0, r1
    bx lr
    .ltorg
