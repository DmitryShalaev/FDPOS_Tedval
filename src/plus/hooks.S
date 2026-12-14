.syntax unified
.arm
.fpu vfpv3-d16
.section .hooks,"ax"
.global bode_exit,center,qualify_single,guard
bode_exit:
    ldr ip,=0x4004d18c
    blx ip
    add sp,sp,#4
    pop {lr}
    ldr pc,=0x4003d6ac
center:
    ldr r1,=ready
    ldr r1,[r1]
    cmp r1,#0
    beq 1f
    push {r0-r3,ip,lr}
    ldr ip,=0x4305ae74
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
    ldr ip,=0x4305b0b4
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
