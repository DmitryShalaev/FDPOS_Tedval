/* Individual slots, no shared literal pools or padding are installed. */
__aeabi_ldivmod = 0x4003453c;
window_setup = 0x4007da98;
conversion_setup = 0x4007a798;
SECTIONS {
  .irq_context       0x4008ccf4 : { *(.irq_context) . = ALIGN(4); }
  .re_capture        0x40036864 : { *(.re_capture .re_guard .re_coeff) . = ALIGN(4); }
  .re_append         0x400373f8 : { *(.re_append) . = ALIGN(4); }
  .re_init           0x4003a640 : { *(.re_init) . = ALIGN(4); }
  .re_clip           0x4003bc60 : { *(.re_clip) . = ALIGN(4); }
  /* The optional active-channel list fits after the selector, before
     its fixed literal pool at 0x4003c308 (asserted below). */
  .re_pan            0x4003c158 : { *(.re_pan) *(.re_select) *(.active_rows) . = ALIGN(4); }
  .re_zoom           0x4003c314 : { *(.re_zoom) *(.re_fast .re_math .re_step) . = ALIGN(4); }
  .re_margin         0x40040048 : { *(.re_margin) . = ALIGN(4); }
  .re_level          0x40040104 : { *(.re_level) . = ALIGN(4); }
  .re_coarse         0x40040114 : { *(.re_coarse) *(.re_search .re_padding .re_scroll) . = ALIGN(4); }
  .re_fine           0x400403ac : { *(.re_fine) *(.re_refine .re_turns) . = ALIGN(4); }
  .re_linear         0x4005c678 : { *(.re_linear) *(.re_lerp .re_map .re_span) . = ALIGN(4); }
  .re_acquire        0x4005c7bc : { *(.re_acquire) *(.re_input .re_bound .re_axis) *interpolation.o(.rodata*) . = ALIGN(4); }
  .re_core           0x4005c95c : { *(.re_divide .re_offset .re_expand .re_filter .re_payload) . = ALIGN(4); }
  .re_spline         0x4005d048 : { *(.re_spline) *(.re_cubic .re_sparse) . = ALIGN(4); }
  .re_sinc           0x4005d2e4 : { *(.re_sinc) *(.re_dot .re_row) . = ALIGN(4); }
  .re_whole          0x4005f8d8 : { *(.re_whole) . = ALIGN(4); }
  .re_slice          0x4005f8e8 : { *(.re_slice) . = ALIGN(4); }
  .re_window         0x4007da98 : { *(.re_window) *(.re_view) . = ALIGN(4); }
  .plot_on_touch     0x4006e118 : { *(.plot_on_touch) . = ALIGN(4); }
  .plot_on_press     0x4005462c : { *(.plot_on_press) . = ALIGN(4); }
  .plot_collect      0x4003c5cc : { *(.plot_collect .plot_draw) . = ALIGN(4); }
  .plot_temp         0x4005de4c : { *(.plot_temp) . = ALIGN(4); }
  .plot_full         0x4005deb0 : { *(.plot_full) *(.cursor_hit) . = ALIGN(4); }
  .plot_sweep        0x4005e02c : { *(.plot_sweep) *(.cursor_press) . = ALIGN(4); }
  .plot_yt           0x4005e12c : { *(.plot_yt .plot_lines .plot_histogram) *(.cursor_bridges) . = ALIGN(4); }
  .plot_roll         0x4005e838 : { *(.plot_roll) *(.plot_smooth .plot_finish .plot_spot) *(.plot_marker .plot_threshold .plot_contact) . = ALIGN(4); }
  .plot_xy           0x4005edc0 : { *(.plot_xy .plot_xy_hits) . = ALIGN(4); }
  .plot_pick_main    0x400695d0 : { *(.plot_pick_main .plot_distance .plot_channel) . = ALIGN(4); }
  .plot_pick_zoom    0x40069858 : { *(.plot_pick_zoom) *(.plot_choose) . = ALIGN(4); }
  .axis_entry        0x40061680 : { *(.axis_entry) *(.axis_auto) *(.fft_status_text) . = ALIGN(4); }
  .axis_range        0x400617ac : { *(.axis_range) *(.axis_limits .axis_scale .config_markers) *(.fft_peak_guard) . = ALIGN(4); }
  .axis_start        0x40062e3c : { *(.axis_start) *(.fft_edge_fn) . = ALIGN(4); }
  .key_open          0x4005fb4c : { *(.key_open) . = ALIGN(4); }
  .key_char          0x4005fb94 : { *(.key_char) . = ALIGN(4); }
  .key_erase         0x4005fbb4 : { *(.key_erase) *(.number_erase) . = ALIGN(4); }
  .key_sign          0x4005fc04 : { *(.key_sign) *(.number_sign) . = ALIGN(4); }
  .key_parse         0x4005fc84 : { *(.key_parse) *(.number_parse .number_reset .number_char) *numeric.o(.text* .rodata*) . = ALIGN(4); }
  .key_unit          0x4005ff60 : { *(.key_unit) . = ALIGN(4); }
  .spi_reset         0x40042fa4 : { *(.spi_reset) . = ALIGN(4); }
  .spi_xfer          0x40043164 : { *(.spi_xfer) *(.nor_exchange) . = ALIGN(4); }
  .spi_len           0x40043330 : { *(.spi_len) *(.nor_reset) . = ALIGN(4); }
  .spi_cmd           0x40043494 : { *(.nor_write) . = ALIGN(4); }
  .spi_paged         0x4004372c : { *(.nor_status) . = ALIGN(4); }
  .spi_blocks        0x4004380c : { *(.spi_blocks) . = ALIGN(4); }
  .spi_save          0x40043874 : { *(.spi_save) *(.nor_issue) . = ALIGN(4); }
  .spi_flag          0x4004f568 : { *(.spi_flag) . = ALIGN(4); }
  .cfg_save_b        0x40043aac : { *(.cfg_save_b) . = ALIGN(4); }
  .cfg_load_b        0x40043ab4 : { *(.cfg_load_b) . = ALIGN(4); }
  .cfg_save_c        0x40043c94 : { *(.cfg_save_c) . = ALIGN(4); }
  .cfg_load_c        0x40043c9c : { *(.cfg_load_c) . = ALIGN(4); }
  .cfg_save_d        0x40043d80 : { *(.cfg_save_d) . = ALIGN(4); }
  .cfg_load_d        0x40043d88 : { *(.cfg_load_d) . = ALIGN(4); }
  .cfg_save_e        0x40043e2c : { *(.cfg_save_e) . = ALIGN(4); }
  .cfg_load_e        0x40043e34 : { *(.cfg_load_e) *settings.o(.rodata.str*) . = ALIGN(4); }
  .cfg_save_f        0x40043f18 : { *(.cfg_save_f) . = ALIGN(4); }
  .cfg_load_f        0x40043f20 : { *(.cfg_load_f) . = ALIGN(4); }
  .cfg_save_g        0x40044758 : { *(.cfg_save_g) . = ALIGN(4); }
  .cfg_load_g        0x40044760 : { *(.cfg_load_g) . = ALIGN(4); }
  .cfg_save_user     0x400443cc : { *(.cfg_save_user) . = ALIGN(4); }
  .cfg_load_user     0x4004443c : { *(.cfg_load_user) . = ALIGN(4); }
  .cfg_reset         0x400447c8 : { *(.cfg_reset) . = ALIGN(4); }
  .cfg_factory       0x40051cf0 : { *(.cfg_factory) . = ALIGN(4); }
  .cfg_resume        0x40051d60 : { *(.cfg_resume) . = ALIGN(4); }
  .cfg_buttons       0x40055798 : { *(.cfg_buttons) *(.config_ui) . = ALIGN(4); }
  .job_start         0x40049fdc : { *(.job_start) . = ALIGN(4); }
  .job_ready         0x4004a040 : { *(.job_ready) . = ALIGN(4); }
  .job_route         0x4004a0ec : { *(.job_route) . = ALIGN(4); }
  .job_finish        0x40049f34 : { *(.job_finish) . = ALIGN(4); }
  .job_failed        0x4004a134 : { *(.job_failed) . = ALIGN(4); }
  .clock_port        0x4005f014 : { *(.clock_block) *clock.o(.text* .rodata*) . = ALIGN(4); }
  .clock_init        0x4005f1bc : { *(.clock_init) . = ALIGN(4); }
  .clock_acq         0x4005f1f0 : { *(.clock_acq) *(.clock_program .clock_recover) . = ALIGN(4); }
  .clock_gen         0x4005f38c : { *(.clock_gen) *(.clock_ratio .clock_regs) . = ALIGN(4); }
  .clock_status      0x4005f530 : { *(.clock_status) . = ALIGN(4); }
  .clock_util        0x4005f55c : { *(.clock_util) *(.clock_mute) . = ALIGN(4); }
  .clock_arm         0x400419e0 : { *(.clock_arm) . = ALIGN(4); }
  .clock_dac         0x4004ed88 : { *(.clock_dac) . = ALIGN(4); }
  .power_mean        0x4004a48c : { *(.power_mean) . = ALIGN(4); }
  .power_reading     0x4004a308 : { *(.power_reading) . = ALIGN(4); }
  .touch_serial      0x40049350 : { *touch.o(.text* .rodata*) . = ALIGN(4); }
  .touch_write       0x40049688 : { *(.touch_write) *(.touch_writer .touch_cancel) . = ALIGN(4); }
  .touch_read        0x40049700 : { *(.touch_read) *(.touch_reader) . = ALIGN(4); }
  .touch_entry       0x40049904 : { *(.touch_entry) . = ALIGN(4); }
  .wave_ui_open      0x400551ac : { *(.wave_ui_open) . = ALIGN(4); }
  .screen_saved      0x400350dc : { *(.screen_saved) . = ALIGN(4); }
  .wave_saved        0x400361b0 : { *(.wave_saved) . = ALIGN(4); }
  .screen_done       0x400350e8 : { *(.screen_done) . = ALIGN(4); }
  .wave_done         0x400361bc : { *(.wave_done) . = ALIGN(4); }
  .wave_return       0x400522dc : { *(.wave_return) . = ALIGN(4); }
  .screen_index      0x4003486c : { *(.screen_index) *(.gal_needed) *gallery.o(.rodata.str*) . = ALIGN(4); }
  .screen_publish    0x40034920 : { *(.screen_publish) *(.gal_publish) . = ALIGN(4); }
  .screen_path       0x40034b78 : { *(.screen_path) *(.gal_names .gal_bmp) . = ALIGN(4); }
  .screen_delete     0x400350f4 : { *(.screen_delete) . = ALIGN(4); }
  .screen_prune      0x40035434 : { *(.screen_prune) . = ALIGN(4); }
  .screen_current    0x40035624 : { *(.screen_current) . = ALIGN(4); }
  .wave_write        0x40035780 : { *(.wave_write) . = ALIGN(4); }
  .wave_index        0x400358b8 : { *(.wave_index) *(.gal_alert) . = ALIGN(4); }
  .wave_publish      0x4003596c : { *(.wave_publish) *(.gal_save) . = ALIGN(4); }
  .wave_path         0x40035bc4 : { *(.wave_path) *(.gal_table .gal_freeze) . = ALIGN(4); }
  .wave_preview      0x40035ee0 : { *(.wave_preview) *(.gal_preview .gal_io) . = ALIGN(4); }
  .wave_space        0x40036120 : { *(.wave_space) . = ALIGN(4); }
  .wave_delete       0x400361cc : { *(.wave_delete) . = ALIGN(4); }
  .wave_read         0x40036260 : { *(.wave_read) . = ALIGN(4); }
  .wave_prune        0x400364e0 : { *(.wave_prune) . = ALIGN(4); }
  .wave_current      0x400366a0 : { *(.wave_current) . = ALIGN(4); }
  .gallery_wave      0x400448b4 : { *(.gallery_wave) *gallery.o(.text* .rodata*) *(.gal_words .gal_delete .gal_size) . = ALIGN(4); }
  .wave_decode       0x400456f4 : { *(.wave_decode) . = ALIGN(4); }
  .wave_encode       0x40045714 : { *(.wave_encode) . = ALIGN(4); }
  .bmp_create        0x4005c590 : { *(.bmp_create) . = ALIGN(4); }
  .card_pll          0x400677a8 : { *(.card_pll) . = ALIGN(4); }
  .mass_in           0x4006b9f4 : { *(.mass_in) *(.mass_complete) . = ALIGN(4); }
  .mass_out          0x4006ba98 : { *(.mass_out) *(.mass_host .mass_send .mass_in_data .mass_out_data .mass_error) . = ALIGN(4); }
  .mass_scsi         0x4006d888 : { *(.mass_scsi) *mass.o(.text* .rodata*) . = ALIGN(4); }
  .mass_io           0x4006a738 : { *(.mass_io) *(.mass_setup .mass_recover .mass_state .mass_capacity) . = ALIGN(4); }
  .mass_geom         0x4006a98c : { *(.mass_geom) . = ALIGN(4); }
  .mass_bus          0x4006b30c : { *(.mass_bus) . = ALIGN(4); }
  .mass_request      0x4006d5a0 : { *(.mass_request) . = ALIGN(4); }
  .card_free         0x40049c1c : { *(.card_free) . = ALIGN(4); }
  .card_init         0x40049c38 : { *(.card_init) . = ALIGN(4); }
  .card_load         0x40049c78 : { *(.card_load) *(.card_poll) . = ALIGN(4); }
  .card_store        0x40049ce8 : { *(.card_store) *(.card_control) . = ALIGN(4); }
  .card_ioctl        0x40049d68 : { *(.card_ioctl) *(.card_initialize) . = ALIGN(4); }
  .card_range        0x40067678 : { *(.card_range) *(.card_bounds) . = ALIGN(4); }
  .card_read         0x4006866c : { *(.card_read) *(.card_transfer) . = ALIGN(4); }
  .card_write        0x40068794 : { *(.card_write) *(.card_disk_access) . = ALIGN(4); }
  .card_geometry     0x40068134 : { *(.card_geometry) *(.card_parse) . = ALIGN(4); }
  .card_identify     0x400689dc : { *(.card_identify) *(.card_start .card_aux .card_more) . = ALIGN(4); }
  .card_clock        0x40068994 : { *(.card_clock) . = ALIGN(4); }
  .card_enabled      0x400689d4 : { *(.card_enabled) . = ALIGN(4); }
  .card_setup        0x4006840c : { *(.card_setup) *(.card_bus) *card.o(.text* .rodata*) . = ALIGN(4); }
  .card_reset        0x40067c8c : { *(.card_reset) . = ALIGN(4); }
  .card_idma         0x40067d1c : { *(.card_idma) . = ALIGN(4); }
  .card_later        0x40067e84 : { *(.card_later) . = ALIGN(4); }
  .card_submit       0x40067eec : { *(.card_submit) . = ALIGN(4); }
  .card_done         0x40067f44 : { *(.card_done) . = ALIGN(4); }
  .factory_load      0x400446b4 : { *(.factory_load) . = ALIGN(4); }
  .factory_trim_load 0x40043a0c : { *(.factory_trim_load) . = ALIGN(4); }
  .factory_trim_save 0x400439d8 : { *(.factory_trim_save) . = ALIGN(4); }
  .factory_phase8    0x40064e0c : { *(.factory_phase8 .factory_phase_core) *(.config_read .config_guard) . = ALIGN(4); }
  .factory_phase4    0x4006529c : { *(.factory_phase4 .factory_phase_math .factory_trim_code) *(.config_valid .config_reset) . = ALIGN(4); }
  .factory_trim      0x40064dc0 : { *(.factory_trim) . = ALIGN(4); }
  .factory_guard8    0x40064670 : { *(.factory_guard8) . = ALIGN(4); }
  .factory_guard4    0x40064984 : { *(.factory_guard4) . = ALIGN(4); }
  .factory_mux_hi    0x4004af98 : { *(.factory_mux_hi) . = ALIGN(4); }
  .factory_mux_lo    0x4004aff4 : { *(.factory_mux_lo) . = ALIGN(4); }
  .csi_single        0x40040638 : { *(.csi_single) . = ALIGN(4); }
  .factory_sum       0x4004acc8 : { *(.factory_sum) *(.power_math) . = ALIGN(4); }
  .factory_lanes     0x4004b0a0 : { *(.factory_lanes) *factory.o(.text* .rodata*) *jobs.o(.text* .rodata*) *settings.o(.text* .rodata*) *(.config_first .config_seal) . = ALIGN(4); }
  .factory_offset    0x4004bfc8 : { *(.factory_offset .factory_dac) *(.config_write) . = ALIGN(4); }
  .factory_system    0x4004c6b4 : { *(.factory_system) . = ALIGN(4); }
  .factory_save      0x40044680 : { *(.factory_save) . = ALIGN(4); }
  .factory_row       0x4004c544 : { *(.factory_row .factory_pick) . = ALIGN(4); }
  .csi_size          0x40065d04 : { *(.csi_size) . = ALIGN(4); }
  .adc_convert       0x4004073c : { *(.adc_convert) . = ALIGN(4); }
  .csi_banks         0x400406dc : { *(.csi_banks) . = ALIGN(4); }
  .fat_name          0x40058f2c : { *(.fat_name) . = ALIGN(4); }
  .iso_directory     0x4004f178 : { *(.iso_directory) . = ALIGN(4); }
  .acq_rate          0x4001b7f8 : { *(.acq_rate) . = ALIGN(4); }
  .cap_first_data    0x40037408 : { *(.cap_first_data) . = ALIGN(4); }
  .cap_publish       0x40037414 : { *(.cap_publish) . = ALIGN(4); }
  .math_values       0x40018de8 : { *(.math_values) *math_zoom.o(.text* .rodata*) . = ALIGN(4); *(.timing_select) }
  .fft_input         0x40041a4c : { *(.fft_input) . = ALIGN(4); }
  .fft_run           0x40041ba0 : { *(.fft_run) *(.fft_peak_text) . = ALIGN(4); }
  .fft_trace         0x40041d38 : { *(.fft_trace) . = ALIGN(4); }
  .fft_full_input    0x40061580 : { *(.fft_full_input) . = ALIGN(4); }
  .fft_window        0x40060df0 : { *(.fft_window) . = ALIGN(4); }
  .fft_selector      0x40061318 : { *(.fft_selector) . = ALIGN(4); }
  .fft_axis          0x400614e0 : { *(.fft_axis) . = ALIGN(4); }
  .fft_modulus       0x40066538 : { *(.fft_modulus) . = ALIGN(4); }
  .fft_cal           0x40060ba4 : { *(.fft_cal) *(.fft_cal_fn .fft_table_fn .fft_delta_fn) *(.fft_table_data) . = ALIGN(4); }
  .fft_adjust        0x40060ea8 : { *(.fft_adjust .fft_adjust_fn .fft_scale_fn) . = ALIGN(4); }
  .fft_levels        0x40061f10 : { *(.fft_levels .fft_levels_fn .fft_log_fn) . = ALIGN(4); }
  .fft_pixels        0x40061db0 : { *(.fft_pixels) *(.fft_pixels_fn) *(.fft_shape_fn) . = ALIGN(4); }
  .fft_view          0x40061a70 : { *(.fft_view .fft_view_fn .fft_factory_fn) . = ALIGN(4); }
  .fft_current       0x400623f4 : { *(.fft_current) . = ALIGN(4); }
  .fft_pick          0x40060fe8 : { *(.fft_pick .fft_pick_fn .fft_history_fn) . = ALIGN(4); }
  .fft_factory       0x40060d68 : { *(.fft_factory .fft_scroll_fn) . = ALIGN(4); }
  .fft_auto_frame    0x40062e28 : { *(.fft_auto_frame) . = ALIGN(4); }
  .fft_live_frame    0x40062efc : { *(.fft_live_frame) . = ALIGN(4); }
  .fft_done          0x40061608 : { *(.fft_done) . = ALIGN(4); }
  .fft_drag1         0x400567d4 : { *(.fft_drag1) . = ALIGN(4); }
  .fft_drag2         0x400567f4 : { *(.fft_drag2) . = ALIGN(4); }
  .fft_report        0x40056a00 : { *(.fft_report) . = ALIGN(4); }
  .acq_fir           0x40040f18 : { *(.acq_fir) }
  .acq_smooth        0x40040fc4 : { *(.acq_smooth) }
  .normal_history    0x400413f8 : { *(.normal_history) }
  .normal_ready      0x4004168c : { *(.normal_ready) }
  .rle               0x400135c4 : { *(.rle) }
  .fft_position      0x400136a4 : { *(.fft_position) }
  .fft_caption       0x40062a44 : { *(.fft_caption) }
  .fft_peak_msg      0x40062a74 : { *(.fft_peak_msg) }
  .fft_delta_units   0x40060b5c : { *(.fft_delta_units) }
  .fft_delta_name    0x40060dc4 : { *(.fft_delta_name) }
  .fft_limits        0x40062b44 : { *(.fft_limits) }
  .fft_row           0x40062c24 : { *(.fft_row) }
  .usb_label         0x4001476c : { *(.usb_label) }
  .usb_hint          0x400147d8 : { *(.usb_hint) }
  .usb_product       0x4006d0f8 : { *(.usb_product) }
  .math_display      0x40018c90 : { *(.math_display) }
  .math_style        0x400184f2 : { *(.math_style) }
  .channel_target    0x400198f8 : { *(.channel_target) }
  .toggle_ch1        0x40053004 : { *(.toggle_ch1) }
  .toggle_ch2        0x400531f0 : { *(.toggle_ch2) }
  .math_heading      0x4001d9d8 : { *(.math_heading) }
  .math_hint         0x40073088 : { *(.math_hint) }
  .math_strings      0x40034fa8 : { *(.math_strings) }
  .math_hold         0x40034a4c : { *(.math_hold) }
  .fast              0x400149dc : { *(.fast) }
  .fill16_hook       0x400356f4 : { *(.fill16_hook) }
  .fill32_hook       0x4003570c : { *(.fill32_hook) }
  .copy16_hook       0x40035728 : { *(.copy16_hook) }
  .iso_size          0x4004f240 : { *(.iso_size) }
  .iso_seek1         0x4004f258 : { *(.iso_seek1) }
  .iso_seek2         0x4004f2c0 : { *(.iso_seek2) }
  .iso_header        0x4004f26c : { *(.iso_header) }
  .iso_body          0x4004f2d4 : { *(.iso_body) }
  .iso_bad           0x4004f57c : { *(.iso_bad) }
  .cap_save          0x400175b0 : { *(.cap_save) }
  .long_time         0x4003091c : { *(.long_time) }
  .measure_kv        0x40030e4c : { *(.measure_kv) }
  .cursor_kv         0x40032908 : { *(.cursor_kv) }
  .cursor_data       0x4003183c : { *(.cursor_data) *cursor.o(.text* .rodata*) . = ALIGN(4); }
  .cursor_spacing    0x40032348 : { *(.cursor_spacing .cursor_rows .cursor_top) . = ALIGN(4); }
  .cursor_bottom     0x4001d654 : { *(.cursor_bottom .cursor_end) . = ALIGN(4); }
  .measure_rows      0x4001da44 : { *(.measure_rows .row_layout) . = ALIGN(4); }
  .measure_edges     0x40030f8c : { *(.measure_edges .row_edges) . = ALIGN(4); }
  .cursor_fill       0x40031b38 : { *(.cursor_fill) }
  .cursor_hpos       0x40031ca8 : { *(.cursor_hpos) }
  .cursor_vpos       0x400322e0 : { *(.cursor_vpos) }
  .cursor_math       0x4003246c : { *(.cursor_math .cursor_m_values .cursor_units) . = ALIGN(4); }
  .cursor_h1         0x40031d1c : { *(.cursor_h1) }
  .cursor_h2         0x40031e74 : { *(.cursor_h2) }
  .cursor_dt         0x40031f94 : { *(.cursor_dt) }
  .cursor_df         0x40032128 : { *(.cursor_df) }
  .cursor_df_text    0x40032174 : { *(.cursor_df_text) }
  .energy_entry      0x40032e0c : { *(.energy_entry) }
  .energy_bounds     0x40032f00 : { *(.energy_bounds) }
  .energy_peaks      0x40032f44 : { *(.energy_peaks) }
  .energy_banks      0x40033194 : { *(.energy_banks) }
  .timing_text_hook  0x40030db4 : { *(.timing_text_hook) }
  .timing_text       0x400338bc : { *(.timing_text) }
  .timing_edges      0x400331bc : { *(.timing_edges) }
  .energy            0x4003357c : { *(.energy) }
  .timing            0x40033700 : { *(.timing) }
  .timing_output     0x4003387c : { *(.timing_output) }
  .measure_avg       0x40033e74 : { *(.measure_avg) }
  .frame_copy        0x40034430 : { *(.frame_copy) }
  .frame_clear       0x40034458 : { *(.frame_clear) }
  .screen_drop       0x40034a0c : { *(.screen_drop) }
  .screen_slot       0x40034ab4 : { *(.screen_slot) *(.gal_free) . = ALIGN(4); }
  .bmp_preview       0x40034e94 : { *(.bmp_preview) }
  .screen_read       0x40035188 : { *(.screen_read) *(.gallery_errors) . = ALIGN(4); }
  .screen_tile       0x40035604 : { *(.screen_tile) }
  .wave_drop         0x40035a58 : { *(.wave_drop) }
  .wave_slot         0x40035b00 : { *(.wave_slot) *(.gal_roll) . = ALIGN(4); }
  .wave_tile         0x40036680 : { *(.wave_tile) }
  .cap_init          0x40036ac0 : { *(.cap_init) }
  .cap_index_start   0x40036b00 : { *(.cap_index_start) }
  .cap_index         0x40036b20 : { *(.cap_index) }
  .cap_index_count   0x40036bc0 : { *(.cap_index_count) }
  .cap_data_error    0x40036bfc : { *(.cap_data_error) }
  .cap_data_read     0x40036c40 : { *(.cap_data_read) }
  .cap_index_write   0x40036c58 : { *(.cap_index_write) }
  .cap_put_index     0x40036c74 : { *(.cap_put_index) }
  .cap_data_write    0x40036d14 : { *(.cap_data_write) }
  .cap_put_data      0x40036d30 : { *(.cap_put_data) }
  .cap_read          0x40036ea4 : { *(.cap_read) }
  .cap_drop          0x40036f74 : { *(.cap_drop) }
  .cap_erase         0x40037020 : { *(.cap_erase) }
  .cap_guard         0x4003709c : { *(.cap_guard) }
  .auto_off          0x4004a230 : { *(.auto_off) }
  .autoset           0x4004c9f8 : { *(.autoset) }
  .gen_peak          0x4004cf9c : { *(.gen_peak) }
  .gen_ring          0x4004d028 : { *(.gen_ring) }
  .gen_source        0x4004d144 : { *(.gen_source) }
  .gen_sample        0x4004e200 : { *(.gen_entry) *gen_capture.o(.text* .rodata*) . = ALIGN(4); *(.rle_extra) *(.csi_code) }
  .gen_wave          0x4004d880 : { *(.gen_wave) *wavetable.o(.text* .rodata*) . = ALIGN(4); }
  .read_entry        0x40059f7c : { *(.read_entry) }
  .write_entry       0x4005a1d4 : { *(.write_entry) }
  .bmp_header        0x4005c3f0 : { *(.bmp_header) }
  .bmp_write         0x4005c5a8 : { *(.bmp_write) }
  .trigger_50        0x4006382c : {
    LONG(0xe51ff004) LONG(trigger50 | 1) /* Existing ARM callers enter Thumb-2. */
    *(.trigger_50) . = ALIGN(4);
  }
  /DISCARD/ : { *(.comment) *(.ARM.attributes) *(.note*) }
}
ASSERT(ADDR(.trigger_50) + SIZEOF(.trigger_50) <= 0x40063a38, "50% level overlap")
ASSERT(ADDR(.cursor_data) + SIZEOF(.cursor_data) <= 0x40031a3c, "cursor calculation overflow")
ASSERT(ADDR(.cursor_spacing) + SIZEOF(.cursor_spacing) <= 0x4003246c, "cursor rows overflow")
ASSERT(ADDR(.cursor_bottom) + SIZEOF(.cursor_bottom) <= 0x4001d6d0, "cursor end overflow")
ASSERT(ADDR(.measure_rows) + SIZEOF(.measure_rows) <= 0x4001dd44, "measure layout overlap")
ASSERT(ADDR(.measure_edges) + SIZEOF(.measure_edges) <= 0x4003111c, "measure sides overlap")
ASSERT(SIZEOF(.plot_full) <= 164 && SIZEOF(.plot_sweep) <= 176, "cursor touch overlap")
ASSERT(SIZEOF(.plot_yt) <= 1764, "plot/cursor flags overflow")
ASSERT(ADDR(.cursor_math) + SIZEOF(.cursor_math) <= 0x40032510, "Math cursor overflow")
ASSERT(SIZEOF(.cursor_df_text) <= 0x3c, "reciprocal cursor overflow")
ASSERT(ADDR(.re_capture) + SIZEOF(.re_capture) <= 0x40036958, "CAP projection overflow")
ASSERT(SIZEOF(.re_append) == 4 && SIZEOF(.re_init) == 4 && SIZEOF(.re_clip) == 4, "capture call site overflow")
ASSERT(ADDR(.re_pan) + SIZEOF(.re_pan) <= 0x4003c308, "resampling selector literal overlap")
ASSERT(ADDR(.re_zoom) + SIZEOF(.re_zoom) <= 0x4003c520, "trace projection overflow")
ASSERT(SIZEOF(.re_margin) == 8 && SIZEOF(.re_level) == 4, "resampling call site overflow")
ASSERT(ADDR(.re_coarse) + SIZEOF(.re_coarse) <= 0x400403a4, "trigger alignment literal overlap")
ASSERT(ADDR(.re_fine) + SIZEOF(.re_fine) <= 0x400405e0, "fine alignment overflow")
ASSERT(ADDR(.re_linear) + SIZEOF(.re_linear) <= 0x4005c7bc, "linear interpolation overflow")
ASSERT(ADDR(.re_acquire) + SIZEOF(.re_acquire) <= 0x4005c918, "resampling selector overflow")
ASSERT(ADDR(.re_core) + SIZEOF(.re_core) <= 0x4005d048, "resampling core overflow")
ASSERT(ADDR(.re_spline) + SIZEOF(.re_spline) <= 0x4005d220, "spline interpolation overflow")
ASSERT(ADDR(.re_sinc) + SIZEOF(.re_sinc) <= 0x4005d458, "sinc interpolation overflow")
ASSERT(SIZEOF(.re_whole) == 12 && SIZEOF(.re_slice) == 12, "trace span overflow")
ASSERT(ADDR(.re_window) + SIZEOF(.re_window) <= 0x4007dd60, "Math time projection overflow")
ASSERT(SIZEOF(.acq_fir) <= 172 && SIZEOF(.acq_smooth) <= 204, "ACQ filter overlap")
ASSERT(SIZEOF(.normal_history) <= 244 && SIZEOF(.normal_ready) == 4, "Normal history overlap")
ASSERT(SIZEOF(.timing_text_hook) == 4, "measurement item hook overlap")
ASSERT(SIZEOF(.timing_text) <= 92, "measurement item text overlap")
ASSERT(ADDR(.timing_edges) + SIZEOF(.timing_edges) <= 0x4003357c, "edge loop overlap")
ASSERT(ADDR(.timing) + SIZEOF(.timing) <= 0x40033870, "timing literal pool overlap")
ASSERT(SIZEOF(.timing_output) <= 64, "timing output overlap")
ASSERT(ADDR(.fast) + SIZEOF(.fast) <= 0x400150a0, "USB workspace overflow")
ASSERT(ADDR(.rle) + SIZEOF(.rle) <= 0x400136a4, "FDSS encoder overflow")
ASSERT(SIZEOF(.fft_position) <= 92 && SIZEOF(.fft_row) == 72, "FFT bounds")
ASSERT(SIZEOF(.cap_read) <= 208, "CAP read overflow")
ASSERT(SIZEOF(.cap_drop) <= 168, "CAP index overflow")
ASSERT(SIZEOF(.cap_erase) <= 116, "CAP erase overflow")
ASSERT(SIZEOF(.cap_guard) <= 196, "CAP guard overflow")
ASSERT(SIZEOF(.cap_index) <= 144, "CAP load overflow")
ASSERT(SIZEOF(.cap_put_index) <= 148, "CAP save overflow")
ASSERT(SIZEOF(.cap_put_data) <= 80, "CAP file overflow")
ASSERT(ADDR(.gen_wave) + SIZEOF(.gen_wave) <= 0x4004e200, "Generator overflow")
ASSERT((gen_channel & ~1) == 0x4004e200, "Wrong GEN sample entry")
ASSERT(ADDR(.gen_sample) + SIZEOF(.gen_sample) <= 0x4004ec98, "GEN sample overflow")
ASSERT(SIZEOF(.bmp_header) <= 364, "BMP header overflow")
ASSERT(SIZEOF(.bmp_preview) <= 276, "BMP preview overflow")
ASSERT(SIZEOF(.screen_drop) <= 64, "Screenshot drop overflow")
ASSERT(SIZEOF(.math_strings) <= 196, "Math labels overflow")
ASSERT(SIZEOF(.math_hold) <= 104, "Math hint overflow")
ASSERT(SIZEOF(.screen_drop) <= 168, "File removal overflow")
ASSERT(SIZEOF(.screen_slot) <= 196, "File allocation overflow")
ASSERT(SIZEOF(.screen_read) <= 192, "Screenshot read overflow")
ASSERT(SIZEOF(.wave_slot) <= 196, "Waveform slot overflow")
ASSERT(SIZEOF(.bmp_write) <= 52, "BMP save overflow")
ASSERT(ADDR(.autoset) + SIZEOF(.autoset) <= 0x4004cbd0, "AUTO range loop overflow")
