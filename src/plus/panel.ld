SECTIONS{
 .panel 0x4304ed30 : { *(.api) *(.text*) *(.rodata*) *(.data*) *(.bss*) *(COMMON) }
 .center 0x4305ae74 : { *(.center_key) }
 .trigger 0x4305b018 : { *(.single_code) *(.trigger_code) }
 .meter 0x4305b620 : { *(.meter_code) }
 .trigger_step 0x4305c0cc : { *(.trigger_steps) }
 .monitor 0x4305c390 : { *(.monitor_code) *(.monitor_data) }
 .sync 0x4305f360 : { *(.sync_code) *(.sync_data) }
 .meter_timing 0x4305f600 : { *(.meter_timing) }
 .meter_fast 0x4305f870 : { *(.meter_fast) }
 /* Leave the R41 Roll constants and the frame/meter record untouched. */
 .dock_edges 0x4305fd60 : { *(.dock_edges) }
 .dock_fit 0x430601a8 : { *(.dock_fit) }
 .options 0x43060820 : { *(.options_code) *(.options_data) }
 .rf 0x430613c8 : { *(.rf_code) }
 /* 0x43062770..8f is reserved. The R41 source selector at
    0x43062cb0 still stores two doubles at 0x43062780. */
 .vertical 0x43062790 : { *(.center_vertical) }
 .readings 0x43062e30 : { *(.center_record) *(.rf_data) }
 .aux 0x43063000 : { *(.aux_code) *(.aux_data) }
 /DISCARD/ : { *(.comment) *(.ARM.attributes) *(.note*) }
}
ASSERT(ADDR(.rf)+SIZEOF(.rf)<=0x43062770,"rise and fall overlaps trigger state")
ASSERT(ADDR(.center)+SIZEOF(.center)<=0x4305b018,"center key overflow")
ASSERT(ADDR(.vertical)+SIZEOF(.vertical)<=0x430629a8,"center vertical overflow")
ASSERT(ADDR(.readings)+SIZEOF(.readings)<=0x43063000,"center record overflow")
ASSERT(ADDR(.aux)+SIZEOF(.aux)<=0x43068c30,"auxiliary code overflow")
ASSERT(ADDR(.panel)+SIZEOF(.panel)<=0x4305ae74,"panel overflow")
ASSERT(ADDR(.trigger)+SIZEOF(.trigger)<=0x4305b620,"trigger overflow")
ASSERT(ADDR(.trigger_step)+SIZEOF(.trigger_step)<=0x4305c2dc,"trigger step overflow")
ASSERT(ADDR(.meter)+SIZEOF(.meter)<=0x4305c0cc,"meter overflow")
ASSERT(ADDR(.monitor)+SIZEOF(.monitor)<=0x4305d17c,"monitor overflow")
ASSERT(ADDR(.sync)+SIZEOF(.sync)<=0x4305f600,"sync overflow")
ASSERT(ADDR(.meter_timing)+SIZEOF(.meter_timing)<=0x4305f870,"meter timing overflow")
ASSERT(ADDR(.meter_fast)+SIZEOF(.meter_fast)<=0x4305fd60,"meter code overflow")
ASSERT(ADDR(.dock_edges)+SIZEOF(.dock_edges)<=0x4306018c,"dock edges overlap Roll data")
ASSERT(ADDR(.dock_fit)+SIZEOF(.dock_fit)<=0x430606d0,"dock fit overlaps meter state")
ASSERT(ADDR(.options)+SIZEOF(.options)<=0x43061234,"options overflow")
