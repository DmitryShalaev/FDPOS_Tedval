/* Display only. The original acquisition, trace placement, CH1/CH2 visibility
   gates and Roll scanout keep their calling conventions. */
.syntax unified
.arm

/* The two stock wrappers branch here. There is no longer an expanded copy
   indexed by x * banks * (2*z+1). Both consumers use bounded banks instead. */
.section .plot_collect,"ax"
    bx lr

/* Temperature scaling belongs to one draw, not the shared normalization. */
.section .plot_temp,"ax"
    b 0x4005de6c

/* visibility_full either skips the trace or lands here with the selected
   palette and the integer Waveform light bias in r4 and r5. */
.section .plot_full,"ax"
    mov r0,r9
    mov r1,r4
    mov r2,r5
    mov r3,#0
    blx plot_draw
    b 0x4005df54

.section .plot_sweep,"ax"
    mov r1,r0
    mov r0,r10
    mov r2,#16
    mov r3,#1
    blx plot_draw
    b 0x4005e0dc

.section .plot_yt,"ax"
    push {r4,lr}
    mov r1,#0
    blx plot_lines
    pop {r4,pc}
.section .plot_roll,"ax"
    push {r4,lr}
    mov r1,#1
    blx plot_lines
    pop {r4,pc}
.section .plot_xy,"ax"
    push {r4,lr}
    blx plot_xy_hits
    pop {r4,pc}

/* Keep all four entry veneers and the existing cursor/trace arbitration. */
.section .plot_pick_main,"ax"
    push {r4,lr}
    blx plot_distance
    pop {r4,pc}
.section .plot_pick_zoom,"ax"
    b 0x400695d0

.section .plot_on_touch,"ax"
    blx plot_contact
.section .plot_on_press,"ax"
    blx plot_choose
