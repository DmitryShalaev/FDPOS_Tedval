.syntax unified
.arm
.fpu vfpv3-d16
.section .hooks,"ax"
.global bode_exit,center,qualify_single,guard
.global pc_sweep_end
.global gen_dispatch
.global dpo_input, roll_cancel
/* Enter the original power service just after its FPGA charge flag poll. */
.global idle_power
idle_power:
    push {r4,lr}
    ldr pc,=0x4004a450
/* The hardware did not mark this strip ready. Skip copy, counters and
   rearm, just as on a CSI error. Unwind the 0x400417e4 frame only. */
roll_cancel:
    mov r0,#0
    strb r0,[r4,#0x38]
    strb r0,[r4,#0x279]
    add sp,sp,#4
    pop {r4-r7,lr}
    b 0x400419c4
/* The block counter is in r8. Keep the two original copies as the
   fallback when the optional image has not passed the boot check. */
dpo_input:
    ldr ip,=ready
    ldr ip,[ip]
    cmp ip,#0
    beq 0x40034058
    mov r0,#1                 /* DPO_INPUT */
    mov r1,r8
    add lr,lr,#24             /* 0x40041710, after both display copies */
dpo_dispatch:
    ldr ip,=0x4304ed30
    ldr pc,[ip,#40]
.global trigger_mid
trigger_mid:
    ldr ip,=ready
    ldr ip,[ip]
    cmp ip,#0
    ldreq pc,=0x4006382c
    mov r0,#4                 /* DPO_MID, r1 is already zero at 0x52488. */
    b dpo_dispatch
/* gen_update has saved its caller above one word of alignment padding.
   Keep the factory limits, preview repeat and return sequence intact. */
gen_dispatch:
    ldr r0,[sp,#4]
    bl gen_program
    ldr pc,=0x4004d1a8
pc_sweep_end:
    bl pc_remember
    add sp,sp,#8
    ldr pc,=0x4003a59c
bode_exit:
    bl bode_restore
    add sp,sp,#4
    pop {lr}
    ldr pc,=0x4003d6ac
center:
    ldr r1,=ready
    ldr r1,[r1]
    cmp r1,#0
    beq 1f
    push {r0-r3,ip,lr}
    ldr ip,=0x4305ae75         /* centerButton, Thumb */
    blx ip
    pop {r0-r3,ip,lr}
    ldrb r1,[r0,#0x70]
    cmp r1,#2
    ldrne pc,=0x40052368
    mov r1,#0
    strb r1,[r0,#0x70]
    strb r1,[r0]
    ldr pc,=0x40052358
1:  ldrb r1,[r0,#0x70]
    cmp r1,#2
    ldr pc,=0x4005231c
qualify_single:
    ldr r1,=ready
    ldr r1,[r1]
    cmp r1,#0
    beq 1f
    push {r0-r3,ip,lr}
    ldr ip,=0x4305b019         /* triSingle, Thumb */
    blx ip
    cmp r0,#0
    pop {r0-r3,ip,lr}
    ldreq pc,=0x400417dc
1:  strb r0,[r5,#0x101]
    ldr pc,=0x400417cc
guard:
    vcvt.f32.f64 s4,d0
    vcvt.f32.f64 s5,d1
    push {r0-r3,ip,lr}
    vpush {d0-d7}
    vmov r0,s4
    vmov r1,s5
    vcvt.f32.f64 s0,d8
    vmov r2,s0
    bl qualify
    cmp r0,#0
    vpop {d0-d7}
    pop {r0-r3,ip,lr}
    ldreq pc,=0x4004f0cc
    ldr pc,=0x4004f0ac
.ltorg
