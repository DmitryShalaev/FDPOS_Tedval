# FNIRSI DPOS350P Plus T8d · Operation, build and checks

[Russian operating guide](plus-t8-ru.md) · [Test ISO](../testing/plus-t8/DPOS350P_Plus_T8.iso) · [Studio for Windows](../testing/plus-t8/DPOS350P_Studio.exe) · [Offline Studio HTML](../testing/plus-t8/DPOS350P_Studio.html) · [Screenshots](evidence/plus-t8/)

**Experimental firmware for the FNIRSI DPOS350P only.** Do not install it on a DPOS3560P. T8d has passed ARM emulator checks. [Bench measurements](plus-t8-ru.md#проверка-на-приборе) used T8b. Paired AUTO GEN, trigger timing, boot and recovery on T8d still require hardware verification. An update could cause data loss or prevent startup. Keep a backup and a recovery method for your exact hardware revision.

DPOS350P Studio is an independent Plus project application with a Russian interface. The unsigned Windows executable uses .NET Framework 4.x to extract the embedded page under `%LOCALAPPDATA%\DPOS350P\Studio` and open an app window in Edge or Chrome. Alternatively, download the HTML alone and open it in either desktop browser. Both versions work offline. Without a device, try the [interactive preview](evidence/plus-t8/studio-demo.png) or select **Демо Боде** to simulate a band-pass, low-pass or high-pass filter, direct coupling or a three-pole loop.

## Installation and controls

T8d retains the T8 filename and USB command set. Check the digest and System label to identify the revision. The [compact voltmeter](evidence/plus-t8/meter-rel.png) identifies relative readings as DC REL and shows AVG 4 when enabled. The Russian GEN calibration wizard now distinguishes Exit from Back.

Check the [ISO digest](#reproduce-the-candidate) and back up your original firmware, settings, calibration files and recordings. The normal update path uses **System → USB connect → File Sharing**. Copy `DPOS350P_Plus_T8.iso` to the root of the drive as the only update ISO. Keep its exact filename. Safely eject the drive, exit USB mode, disconnect the cable and power-cycle the scope. Allow the update to finish and look for `FDPOS_0.2.7_Plus_T8d` at the bottom of **System**. The emulator verifies filename recognition only. [Factory rollback](firmware.md#rollback) via file sharing requires a working scope.

| Control | Operation |
|---|---|
| [System](evidence/plus-t8/system.png) | Select the language and toggle the rise/fall readout. R/F shows each channel's transition times. `<2DT` means fewer than two sample intervals. A dash means no valid result. Charge and battery voltage appear beside the firmware version. |
| Restore last setup | Restoration defaults to off. Enable it and leave the main grid open for a few seconds after releasing the control. Two alternating CRC-checked records retain channel, timebase, trigger, GEN and R/F settings. T8d requests **GEN 0 V** at power-up with or without a saved profile. Temporary meter ranges and Bode results are excluded. |
| Function → Math | Select the sum or either difference. Drag the M marker to move the trace. Hold the right-hand channel selector for one second, then use **+ / −** to change the M scale. Tap M to return to the selected input. |
| Measure → Voltmeter | Move the small window by dragging. Tap CH1/CH2 to switch inputs, or tap a value to open the [two-channel view](evidence/plus-t8/meter.png). Choose DC coupling to measure DC. The full view adds total RMS, Vpp and DC extrema to DC, AC RMS and frequency. It temporarily adjusts ranges in RUN outside Roll. Window or Exit restores the previous settings. |
| HOLD, AVG 4 and REL | HOLD freezes the readings. AVG 4 combines four captures, using complete screens in Roll and the available group on STOP. Changing range, zero or coupling starts a new group. REL subtracts a stored DC reference per channel. Reset MIN/MAX clears history and the current group, keeping HOLD and REL. Resume capture to refresh the limits. |
| [TRI](evidence/plus-t8/trigger.png) | Choose mode, slope and source on the right. Each source retains its level. On the left choose stock triggering, Gap, Interval, Skip edges or Video. Gap waits for a pause. Interval counts from the first edge. Skip 2 selects every third edge. Video finds a 3.5–5.8 µs negative line-sync pulse. The search operates within a record and can miss events between captures. |

Use **− / +** to set the trigger filter threshold. Gap and Interval can use time or a fraction of a division. Single waits for a matching gap or a complete Roll screen. Tap the white dot to center the channel zeros. On a normal sweep the selected channel supplies the horizontal reference.

### Generator and calibration

On T8d the [GEN panel](evidence/plus-t8/genmenu.png) starts at **GEN 0 V**. Edit settings while muted and tap **GEN On** to apply them. Tapping **GEN 0 V** retains the setpoints and programs a flat DC waveform with zero offset. This leaves the output electrically connected. Connector voltage and power-up transients remain unverified. Older T8 and T8a builds could keep driving a waveform despite the startup message.

Open **GEN** to choose waveform, frequency, peak-to-peak amplitude, DC offset and duty cycle. **Leave the stock correction in place for initial checks.** The [GEN CAL wizard](evidence/plus-t8/wizard.png) corrects the generator output. The separate stock SysCal operation can write factory coefficients and invalidate an existing correction.

1. Before opening **GEN → GEN CAL**, select **GEN 0 V** and disconnect the circuit under test. The wizard can drive up to ±1 V DC or 2 Vpp and change input ranges. **Exiting restores the previous GEN state, including an enabled output.**
2. Select CH1, CH2 or both. For an optional input zero, disconnect GEN, short each selected input to its common terminal, tap **Input zero** and wait for **Saved**. Remove the shorts before connecting GEN.
3. For **AUTO GEN**, set the physical probe switches to **1×**. The wizard selects 1× in software. Connect each selected input directly to the same GEN output with no filter. Confirm the wiring and tap **Start**. The wizard uses the median of five stable captures and checks DC and square-wave levels. If the channels disagree, retry on a single input.
4. For **External DC**, connect a reference meter to GEN and enter its signed readings in mV. This preserves the active AC gain correction. Use **EXT DC + AC** only with an instrument that can measure each square-wave plateau. Enter the indicated upper or lower level. **Back** revises the last reading. **Restart run** begins the procedure again.
5. Wait for verification and **Saved**, then exit. A saved correction can be disabled or re-enabled. **Restore stock** needs a second tap. Back up the instrument's `*.CAL` and `*.CFG` files together. Each input-zero profile, the GEN correction and the setup use separate pairs of records.

In T8d the [paired acquisition code](../src/plus/gen_capture.c) retains fractional Q6 samples. The wizard takes the median of five stable captures per input. At a 0 V command and 1 V/div, it accepts an initial CH1 − CH2 difference of at most 16 mV (about one pixel). On this range the difference may vary by up to 2 mV plus 1% of the target magnitude, rounded down to whole mV. The average of the two channels retains the common GEN offset. Older input-zero files retain their original conversion.

For zero and 20 mVpp verification the wizard compares the channels directly within 2 mV. It uses 10 mV/div unless an input-zero record specifies the range. If necessary it centres the trigger on CH1's plateaus, waits for a new frame and restores the original threshold on exit. The [emulated result](evidence/plus-t8/auto-gen-dual.png) shows the initial difference. A failed measurement leaves the previous GEN profile intact. The difference is local to the run and never changes scope calibration or SysCal.

## Bode on the scope

**The built-in analyzer can start driving GEN as soon as it opens.** A T8b bench unit immediately started a 1 kHz to 50 MHz sweep at 1 Vpp with zero bias. Disconnect polarity-sensitive loads first. Select GEN 0 V before entry so the analyzer restores that state on exit. Connect GEN to the circuit input and CH1, and CH2 to the output. Check the probe factors and allowable drive level. A common low-level sine on both inputs should read close to 0 dB and 0°.

Open **Function → Bode**, set the amplitude, offset, start and stop frequencies and point count, then run a sweep. Each point uses three readings. At the usual Roll threshold, 10–39 Hz uses full captures. Invalid points leave gaps.

Tap the two-flag button beside Screenshot to cycle through eight pages. Two show slope markers, [C1 / C2](evidence/plus-t8/frame2.png) provides draggable cursors, Fpk / BW summarizes peak and bandwidth, and four pages show the nearest crossings at −3, −6, −10 and −20 dB relative to the peak. Interpolation uses dB and log frequency and stops at gaps. Q uses the −3 dB bandwidth.

## Remote control

Studio 1.2.3 fits the connected display to the available space. The USB mode selector and magnification controls sit below the display. **Вписать** fits the image to the window. **1:1** selects 1022 × 600 CSS pixels. Other factors magnify the fitted image. **Сдвиг** allows local dragging with touch input and shortcuts blocked. Turn it off to restore the previous control mode. Snapshots retain the original pixels. In the separate demonstration, enter channel voltage swing and DC bias independently. **Авто** fits the visible traces, and Ctrl + wheel changes volts per division for the nearest trace.

Select **System → USB connect → Screen Mirroring and Control** on the scope. Close any other USB viewers. Connect a data cable, click **Подключить USB** and select **DPOS350P Screen Snapshot**. The [screen tab](evidence/plus-t8/studio-usb.png) mirrors the LCD and supports taps, holds and drags. Keyboard shortcuts work when Studio recognizes the main grid. Use direct screen input in menus. **Только просмотр** locks PC input. Space toggles RUN/STOP on the instrument. **Пауза** pauses the PC stream and allows single-frame updates. **Снимок** exports a PNG. **Запись** records WebM with elapsed time until stopped or the file reaches 128 MiB. Stop recording before closing Studio.

Automatic transport prefers lossless Bulk. Select EP0 before connecting if Bulk fails. FDSS firmware without the T7 measurement commands only supports the display features it advertises. Power and initial USB mode selection remain local to the instrument. The USB illustration shows a virtual session with an archived LCD capture. Its frame rate is specific to the test.

## PC Bode analyzer

1. On a T8d, T8c, T8b, T8a, T8 or T7 scope choose **System → USB connect → Screen Mirroring and Control**. Close menus, the voltmeter, calibration and other USB viewers. Return to the grid and connect a USB data cable.
2. Select **Боде** in Studio. The two tabs share one USB connection. Switching to Bode stops the display stream and releases any active touch. Return to **Осциллограф** after the sweep to resume streaming. Results remain available.
3. For **Проход с GEN** (sweep) or **Одна частота** (single frequency), use the same wiring as for the built-in analyzer. The scope drives a sine with the selected amplitude and DC bias and sets the two input ranges independently. **Измерить входы** measures one external tone at the start frequency without changing GEN, even when it is on.
4. Use **Стоп**, Esc or a tap on the instrument to cancel. After a PC-driven GEN sweep, T8b, T8c and T8d restore the setpoints and command **GEN 0 V**. Verify the output after each sweep, particularly on earlier firmware. USB reset or five seconds without measurement traffic requests a stop in the foreground loop. Verify the output on the instrument if communication fails.

**С прибора** reads the last completed native Bode table since power-up, including rejected rows and unwrapped phase. Frequencies are reconstructed from the logarithmic grid up to 50 MHz. Repeated frequencies retain the last valid row. This table has no raw waveforms. The PC estimator fits the sampled voltages directly. Imported results retain the instrument's correction without a second application.

- Select 10 Hz to 30 MHz, 2–501 linear or logarithmic points, 10–5000 mVpp in 1 mV steps and 0–60,000 ms settling, subject to generator limits. Frequencies round to whole hertz. Duplicates merge. Matching endpoints give one reading. Refinement inserts points once where changes exceed 0.75 dB or 8°. It uses arithmetic midpoints for linear spacing and geometric midpoints for log spacing.
- Starting with T8c the scope sets the trigger level from the measured midpoint of CH1 on internally driven PC sweeps with nonzero bias. It holds the threshold through repeats and restores the original setting after STOP. External and zero-bias runs retain the zero threshold.
- On T8, **DC GEN** sets the output bias for the next measurement in 1 mV steps up to ±2.5 V. Both peaks must stay inside ±3 V, limiting bias to ±0.5 V at 5 Vpp. The firmware enforces the instrument's own limits as well. V/mV switches preserve the value. The preview shows the requested low and high levels. A T7 scope requires zero bias. A nonzero profile must be explicitly reset with **0** before use on T7.
- Complex averaging uses 1, 2, 4, 8, 16 or 32 captures. Auto checks after 4, 8, 16 and 32. The standard error targets are 0.02 dB and 0.1°, with standard deviation limits of 0.1 dB and 0.5°. CH2 lag is negative.
- Click to move C1 or Shift-click for C2. **Диапазон → Между C1 и C2** copies their frequencies to the next sweep. Toggle **X** for log/linear display or **Фаза ±180°** to unwrap phase separately on each continuous segment. Display controls preserve the measured values and sweep spacing.
- Select an axis below the graph to edit its center and units per division. Use the 1–2–5 steps or wheel and drag directly over an axis. On the grid, hold Ctrl for Y or Ctrl + Shift for phase or CH2. Double-click a scale to reset that axis or the grid to reset all scales. **Точки** lists rejections. Gaps interrupt traces and bandwidth calculations.
- **Запасы** lists [gain and phase margins](evidence/plus-t8/bode-margins.png) when CH2/CH1 is the loop gain for negative feedback. It interpolates on log frequency at each bracketed crossing of 0 dB or an odd multiple of 180°. Gaps, tangencies, plateaus and phase steps of 180° or more are excluded. The **Петля ОС** demo uses three poles at 1 kHz with DC gain √8. A completed sweep includes its crossings in CSV and TXT exports.
- Select peak, the low-frequency plateau (first three accepted points within 0.5 dB) or C1 for the reference level. Studio 1.2.3 uses the visible portions of the sweep and reference for automatic Y ranges. A single −3 dB edge is displayed as a cutoff. A resonance candidate requires both −3 dB edges around a strict peak. Q requires peak mode and two −3 dB crossings around the peak. **Эталон** stores or loads a reference. PASS needs a matching reference and both tolerances met at every point. **Файлы** offers JSON profiles, CSV data, PNG screenshots and TXT reports. Interrupted sweeps can be exported as partial results. Profiles and references include units, a format version and CRC32.

Open a recorded row in **Точки** or select a frequency under **Сигнал**. Click CH1 or CH2 to hide a trace. **Общая шкала** sets [equal volts per division and a common zero](evidence/plus-t8/bode-dc.png). Vertical settings persist when switching records. The 32 MiB waveform history keeps the last pair per frequency and evicts the oldest first. The waveform readout shows this pair's amplitude and DC. The sweep table shows the averages across repeats.

**Файлы → Сигнал CH1 и CH2** exports the selected pair as CSV, including the sample rate, time from the first sample, voltages and Q6 codes. The firmware may average samples before transfer. The built-in table has no paired record. JSON v2 adds generator offset and channel DC. Studio also reads v1 profiles with zero bias and v1 references without DC.

[PC demonstration](evidence/plus-t8/bode-pc.png) · [Active PC session on the scope](evidence/plus-t8/pc.png)

## Reproduce the candidate

Put these two images in the Git-ignored `local/plus/` directory. The builder checks their SHA-256 digests before compiling.

| Local filename | Input | SHA-256 |
|---|---|---|
| `FDPOS_Tedval_v0_2_7.iso` | [Tedval release ISO](https://github.com/ValitovTimur/FDPOS_Tedval/releases/download/v0.2.7/FDPOS_Tedval_v0_2_7.iso). If absent, the builder looks for `build/math/FDPOS_Tedval_v0.2.7.iso` with the same digest. | `3a72a6f4633c13ab66fdba9527701fa61d072678b50d4a5cb2552483dee43839` |
| `R41.iso` | Copy of `Firmware/DPOS350P-0_11_0_111226-R41.iso` from DPOS350P-PS-R41-JS-0.7.46-Full | `5da10006faff256e5aca087fe26a70b0b5beb23d31b15aa82c9f86e7d272fe8f` |

The reproducible build uses Python 3.14 and GNU Tools for STM32 13.3.rel1.20250523-0900. Put `arm-none-eabi-gcc` 13.3.1 and `arm-none-eabi-ld` 2.42 on PATH. The linker can report RWX segments for the ARM gate and acquisition module because each includes code and mutable data. The offline HTML requires only Python and the last command.

Run from the repository root in PowerShell. Install the emulator libraries once. Omit `--check` for a build without regression tests or comparison against the packaged files.

```powershell
python -m pip install --target local/plus/pylib unicorn==2.1.4 Pillow==12.3.0
python -B tools/build-plus.py --check
python -B tools/build-studio.py --check
```

The checks compare the ISO and HTML outputs in `build/plus/` byte for byte with the [T8 candidates](../testing/plus-t8/). ARM reports and emulator previews stay in the build directory. Neither script flashes hardware. On Windows run `python -B tools/build-studio-exe.py` after building the HTML to package the desktop executable. The script verifies the embedded page. The EXE digest below uses the .NET 10.0.401 SDK and may differ with another compiler.

| Output | Bytes | SHA-256 |
|---|---:|---|
| `DPOS350P_Plus_T8.iso` | 948310 | `f21ecb09231d5dcab545aed9b212d7248a8ee7cd1d73138b70fae59cc54a7de9` |
| `DPOS350P_Studio.exe` | 567296 | `c2ea67364f761c4baf434978392fa7511960656c4eebda394e1315aa9c25201b` |
| `DPOS350P_Studio.html` | 514730 | `dd985669b47ab90daea32514fb184cb9bdcb97d12c811c666a862ce212661d90` |

### Desktop tests

Install the [local simulator tools](firmware.md#build), including Node, Playwright and Edge. The Python interpreter on PATH must accept PYTHONPATH. Run the tests after building the ISO and HTML.

```powershell
./local/tools/simulator/node/node.exe --test tools/bode-analysis-test.mjs tools/bode-files-test.mjs tools/bode-bridge-test.mjs tools/simulator-client-test.mjs tools/scope-actions-test.mjs tools/scope-stream-test.mjs tools/rc-fit-test.mjs
./local/tools/simulator/node/node.exe tools/studio-ui-test.mjs
./local/tools/simulator/node/node.exe tools/bode-plot-test.mjs
./local/tools/simulator/node/node.exe tools/bode-ui-test.mjs
./local/tools/simulator/node/node.exe tools/test-usb-viewer.cjs
```

The [PC bridge](../tools/plus/pc_bridge.py) drives the linked USB interrupt and foreground loop in Unicorn. The [Studio test](../tools/studio-ui-test.mjs) uses archived frames to exercise RLE, touch input, PNG and video export, view-only mode, Bode handoff and recovery from disconnects. The [analyzer tests](../tools/bode-ui-test.mjs) exercise the demo, comparisons, exports, profiles, aborts, table download and USB sweeps. [Plot tests](../tools/bode-plot-test.mjs) cover zoom, panning, cursor placement, gaps, standard deviations and waveform extrema. No physical device is opened.

The RC regression replays three T8b bench captures in [Studio reference format](evidence/plus-t8/rc-330-4u7.json). Run `node tools/rc-fit.mjs docs/evidence/plus-t8/rc-330-4u7.json` for a one-pole fit and residuals. The fitted pole and half-power crossing use the fitted passband. Studio’s −3 dB marker uses the selected reference level and nominal frequency grid.

After building [Math and the local simulator](simulator.md), these optional tests use the T8 image and the v0.2.7 symbol map to check measurements, markers and cursor panels.

```powershell
./local/tools/simulator/node/node.exe tools/check-measure-values.cjs --plus
./local/tools/simulator/node/node.exe tools/check-trace-tags.cjs --plus
./local/tools/simulator/node/node.exe tools/check-cursor-panels.cjs --plus
```

## Implementation and checks

- The [packer](../tools/plus/pack.py) checks the intermediate [Bode](../src/plus/bode.c) image. ARM tests verify modified regions, all nine footer words, the eight [cursor pages](../src/plus/pages.inc), signed phase, low-frequency sweeps and preservation of both calibration tables when an input disappears. If `local/stock/DPOS350P-FNIRSI-2025619.iso` is present the suite also verifies its digest and original Bode routines.
- [Panel](../src/plus/panel.c) tests cover touch release, Roll and Single, RMS averaging, MIN/MAX, trigger selection, setup recovery and GEN checks. The [base patches](../src/base_fixes.S) cover SI units, timer wrap, waveform endpoints, CAP/BMP/WAV handling and previews. File tests exercise native FatFs on a virtual card. [Math interpolation](../src/plus/math_zoom.c) includes both visible slopes around a single magnified sample.
- The [GEN bus test](../tools/plus/gen_signal_test.py) traces GPIO writes from early Gen_Init through the manual controls and native sweep. Idle output uses DAC code 8192 throughout the table and a zero DC command, even with a nonzero correction profile. FPGA selector 0x63 alone did not suppress the waveform.
- The [gate](../src/plus/gate.c) dispatches measurement commands after CRC verification, USB configuration and interface selection. The [USB module](../src/plus/pc_usb.c) handles setup packets 0x50–0x5D. T8 adds 0x5C (DPC8 and two 16-bit generator limits in mV) and optional 0x5D (signed DC in mV between amplitude and settling). Setting amplitude clears any previous offset. Studio checks the signed echo before START. Only a STALL on the capability probe selects T7 compatibility. Foreground code owns GEN, sample snapshots, settling and restoration. The client rechecks the token after both channels and the generation after each table.
- The [capture module](../src/plus/pc_capture.c) uses the committed Q6 zero, scale and sample clock for each record. It rejects stale frames and incompatible modes, adjusts the inputs independently and locks their ranges for repeats. The generator divisor is checked before narrowing to 16 bits. Tests cover 1907 Hz and all 17 timebase rows.
- The high bit of the upper frequency word selects compact transfer. Paired averaging keeps delay identical across channels and flags clipped groups. The [host](../web/bode-usb.mjs) compensates the common amplitude response. At 1 kHz on a synthetic fixture this reduces sample data from 95,008 to 7,916 bytes and control reads from 24 to 2, excluding status polling. Physical throughput has not been measured.
- [Analysis](../web/bode-analysis.mjs) uses a common fitted frequency, separate DC intercepts and complex averaging. Only AC amplitudes receive the boxcar correction. A 15-point synthetic sweep from 10 Hz to 30 MHz was checked against a voltage ratio of 8 and phase of −45° with numerical test tolerances of 0.002 dB and 0.01°. USB tests also cover ±2.5 V bias, invalid peak combinations, a corrupted echo, T7 fallback and repeat averaging.

## Sources and credits

The base is FNIRSI 20250619 with [FDPOS_Tedval v0.2.7](https://github.com/ValitovTimur/FDPOS_Tedval/releases/tag/v0.2.7) by Tedval (ValitovTimur), including Math and USB control. Marcos Rocha (dev-marcos) provided the [factory reconstruction](https://github.com/dev-marcos/dpos350p-decomp/tree/14c4cbec6ed654df7c834a49539a4da9f4434f11), function map and ISO tooling. [Checksum research](https://github.com/mkubi/FNIRSI-DPOS350P-Hack/blob/e9413b070eda216e69188222ca1be75646cf6b11/docs/checksum.md) by mkubi builds on work by pecostm32.

The [extension builder](../tools/plus/extend.py) lists the binary routines and constants from S. N. Patsinko's PS R41 package, including centering, trigger search and measurement code. The package also supplied 141 Russian menu text and alignment records. The [GEN wizard](../src/plus/generator.inc) and [setup storage](../src/plus/resume.inc) adapt its `Sources/gen.c` and `Sources/resume.c`. The [Studio client](../web/studio.mjs) uses the T8 USB commands directly.
