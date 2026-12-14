# DPOS350P Plus T5

[Russian guide](plus-t5-ru.md) · [Test image](../testing/plus-t5/DPOS350P_Plus_T5.iso) · [Emulator captures](evidence/plus-t5/)

**Experimental firmware for the FNIRSI DPOS350P.** Only ARM emulation has been performed. Boot, recovery, timing, acquisition hardware, touch, USB, power management and physical calibration still need instrument tests. Keep a backup and a recovery method for your exact hardware revision before attempting an update. Do not install on a DPOS3560P.

The candidate uses `FDPOS_0.2.7_Plus_T5` in System. Its 948,310-byte ISO has SHA-256 `b77f5fc0922666072b86326b26d8b477b9dbe12c293ebdfb0665f7b78e2d9e82`.

## Changes since T4

- [Reset MIN/MAX](evidence/plus-t5/reset.png) clears both channels and drops an unfinished average. DC MIN and DC MAX show dashes until the first new result. In Fast mode this takes one new capture. AVG 4 needs four new captures. HOLD, REL and the current DC reading remain intact. On a steady input both limits may soon show the same voltage again.
- The [plot](evidence/plus-t5/scope.png) no longer shows a charge estimate, battery voltage or a flashing warning. The corresponding switch is gone. The standard status indicator and the System footer remain. T5 accepts both settings of the old display flag in T4 profiles and ignores that bit.

## What to try

| Control | Behavior |
|---|---|
| Function → Bode | CH1 is the reference. T5 requests full captures at 10–39 Hz with the usual Roll threshold, takes three readings per point and rejects invalid gain. The cursor button cycles through eight pages, including [C1/C2](evidence/plus-t5/frame2.png), [peak and bandwidth](evidence/plus-t5/frame3.png) and [the −3 dB crossings](evidence/plus-t5/frame4.png). All thresholds are relative to the measured peak. Q uses the −3 dB bandwidth. |
| [Measurements](evidence/plus-t5/measure.png) → Voltmeter | Drag the [small window](evidence/plus-t5/window.png), tap CH1/CH2 to switch inputs, or tap a value for [both channels](evidence/plus-t5/meter.png). HOLD freezes readings, AVG 4 averages four captures and REL stores a DC reference per channel. The full view temporarily selects the input range. |
| [TRI](evidence/plus-t5/trigger.png) | Select Gap, Interval, Skip edges or Video alongside stock triggering. The trigger level follows the selected source. Single capture waits for a matching gap or a full Roll screen. The dot button centers the input markers. |
| [System](evidence/plus-t5/system.png) | Toggle rise/fall times and last setup restoration. Restoration defaults to off. T5 alternates between two CRC-checked `T4RUN*.CFG` files. Restoring settings leaves GEN output off. |
| [GEN](evidence/plus-t5/genmenu.png) → GEN CAL | The [wizard](evidence/plus-t5/wizard.png) supports input zero, automatic checks on CH1, CH2 or both, and external DC or DC + AC readings. Profiles use separate `T4*.CAL` files. |

**Generator output matters.** Leaving Bode restores the previous GEN state, including an enabled output. Disconnect the circuit under test before [confirming calibration](evidence/plus-t5/confirmation.png). Calibration can enable GEN and drive test levels. The stock SysCal path can write calibration coefficients after response checks. Leave SysCal and calibration profiles alone for initial hardware checks.

T5 uses the native panel colors, typefaces and input handlers. It imports 141 Russian text and alignment records. The other three stock language tables retain their v0.2.7 data. New panels use Russian when selected and English otherwise. Tedval Math and the USB mirror code remain in the base. The R41 PC module and Buffer Lab are outside this build.

## Reproduce the candidate

The Plus build is a second step on top of the exact [Tedval v0.2.7 image](https://github.com/ValitovTimur/FDPOS_Tedval/releases/tag/v0.2.7). The standard [Math build](firmware.md#build), `firmware.json` and the Pages simulator keep their original upstream targets. No update is sent to a device.

1. Put the following files under `local/plus/`. Git ignores this directory. The script checks both hashes before invoking the compiler.
2. Put `arm-none-eabi-gcc` and `arm-none-eabi-ld` on PATH. The reproducible build used GNU Tools for STM32 13.3.rel1.20250523-0900, GCC 13.3.1, GNU ld 2.42 and Python 3.14. A different toolchain can change instruction layout and fail the digest check. GNU ld may warn about RWX segments because each raw RAM module combines code and data.
3. From the repository root, run `python -B tools/build-plus.py`. The output is `build/plus/DPOS350P_Plus_T5.iso`. The tracked candidate in `testing/plus-t5/` is never overwritten by the builder.

| Local filename | Input | SHA-256 |
|---|---|---|
| `FDPOS_Tedval_v0_2_7.iso` | [Original release ISO](https://github.com/ValitovTimur/FDPOS_Tedval/releases/download/v0.2.7/FDPOS_Tedval_v0_2_7.iso). If absent, the builder looks for `build/math/FDPOS_Tedval_v0.2.7.iso`. | `3a72a6f4633c13ab66fdba9527701fa61d072678b50d4a5cb2552483dee43839` |
| `R41.iso` | Copy of `Firmware/DPOS350P-0_11_0_111226-R41.iso` from the DPOS350P-PS-R41-JS-0.7.46-Full package | `5da10006faff256e5aca087fe26a70b0b5beb23d31b15aa82c9f86e7d272fe8f` |

### ARM regression tests

Install the emulator libraries once and run the complete build and checks.

```powershell
python -m pip install --target local/plus/pylib unicorn==2.1.4 Pillow==12.3.0
python -B tools/build-plus.py --check
```

The check compares the result byte for byte with the tracked ISO and executes its linked ARM and Thumb code. It writes logs and RGB565 screen captures under `build/plus/`. The images use synthetic inputs with a simulated display. They are separate from the web simulator. The tests mock acquisition, generator hardware, timing and file services.

| Test | Coverage |
|---|---|
| `verify.py` | Modified byte ranges, all nine footer words, calibration region, signed phase, averaging, missing and noisy readings |
| `lowfreq.py` | Reproduces +999 dB with stale CH1 on v0.2.7. T5 returns −6.02 dB and −45° on the synthetic 10–100 Hz sweep. Matched inputs give 0 dB and 0° for both 10 Hz and 50 Hz starts. |
| `pages_test.py` | Menu tables, original text index, touch, all eight cursor pages, peak and bandwidth, missing crossings |
| `plus_test.py` | Boot CRC, trigger selection, fresh MIN/MAX after reset, partial averages, T4 settings recovery, unchanged plot pixels at normal and low charge, Bode exit, GEN profiles and the SysCal write guard |
| `screen.py`, `lab.py` | Render Bode pages and the combined stock and T5 menus through the native drawing functions |

## Source layout and credits

- [Bode](../src/plus/bode.c) and [cursor pages](../src/plus/pages.inc) occupy bounded application sections. The [packer](../tools/plus/pack.py) checks the intermediate T3 digest before adding T5.
- The [ARM entry points](../src/plus/hooks.S) and [gate](../src/plus/gate.c) load the optional RAM module and check its CRC. The [extension builder](../tools/plus/extend.py) lists the binary routines and constants copied from the verified R41 image, including trigger search, centering and measurement code. That image is a required build input.
- [Native panels](../src/plus/panel.c) share the [drawing helpers](../src/plus/theme.h). The [GEN wizard](../src/plus/generator.inc) and [setup storage](../src/plus/resume.inc) adapt `Sources/gen.c` and `Sources/resume.c` from the supplied PS R41 package.
