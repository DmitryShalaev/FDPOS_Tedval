"""Offline DMT9 and DPA9 tests. The optional --arm suite uses an emulated display and USB IRQ."""

import contextlib
import csv
import ctypes
import io
import math
import os
import runpy
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from plus import meter_winusb as meter


CLI = runpy.run_path(str(Path(__file__).with_name("scope-meter.py")))
ARM = "--arm" in sys.argv
if ARM:
    sys.argv.remove("--arm")
PATH = meter.PATH_PREFIX + "5&1234&0&3#" + meter.GUID


def report(*, mode=2, reserved=0, flags=0, cmd=0, frames=(71, 71), states=(1, 1),
           bits=(2, 3), seq=77, first=1.25, tick=10001, hz=1000, hz2=2500):
    a = (first, 2, 1.5, 4, -1, 3, hz, 0.25 if bits[0] & 4 else 0)
    b = (-0.75, 1, 0.5, 2, -2, 1, hz2, -0.5 if bits[1] & 4 else 0)
    return struct.pack("<4s4I8BI16d", b"DMT9", tick, *frames, 78 << 16 | 395,
                       mode, flags, *states, *bits, reserved, cmd, seq, *a, *b)


def closed(**kwargs):
    return report(mode=0, flags=64, states=(0, 0), **kwargs)


def trigger_report(sequence=1, time_ms=1000, requested=24, captured=19, triggered=17,
                   displayed=17, window_us=2000):
    return struct.pack("<4s7I", b"DPA9", sequence, time_ms, requested, captured,
                       triggered, displayed, window_us)


EMPTY_TRIGGER = b"DPA9" + bytes(28)


class MockUsb:
    def __init__(self, *reports):
        self.descriptors = {
            (1, 0): meter.DEVICE,
            (2, 0): meter.CONFIG + b"\x00\x02\x00",
            (3, 1): meter.string_descriptor("FDPOS_Tedval"),
            (3, 2): meter.string_descriptor("DPOS350P Screen Snapshot"),
        }
        self.reports = iter(reports)
        self.trace = []
        self.fdss = meter.FDSS
        self.ack = None

    def descriptor(self, kind, index=0):
        return self.descriptors[kind, index]

    def request(self, code, value=0):
        self.trace.append((code, value))
        if code == 0x40:
            return self.fdss
        if code in (0x5E, 0x60):
            item = next(self.reports)
            if isinstance(item, Exception):
                raise item
            return item
        if code == 0x5F:
            return self.ack if self.ack is not None else bytes([value]) + b"AK9"
        raise AssertionError(code)

    @property
    def commands(self):
        return [v for op, v in self.trace if op == 0x5F]


class Clock:
    def __init__(self):
        self.now = 700.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Protocol(unittest.TestCase):
    def test_only_exact_frequency_sentinel_in_valid_state(self):
        for state in range(5):
            for hz in (0, -1, -2.0, math.nextafter(-2, 0), math.nextafter(-2, -3), 50):
                with self.subTest(state=state, hz=hz):
                    a, b = meter.decode(report(states=(1, state), hz2=hz)).channels
                    self.assertEqual((a.hz, a.hz_undersampled), (1000, False))
                    self.assertEqual(b.hz, hz if state == 1 and hz > 0 else None)
                    self.assertEqual(b.hz_undersampled, state == 1 and hz == -2)

    def test_select_only_one_profile(self):
        other = PATH.replace("0001", "0002")
        self.assertEqual(meter.select_path([other, PATH.upper()]), PATH.upper())
        for paths in ([], [other], [PATH, PATH], [PATH[:-1]], [PATH + "#bad"]):
            with self.assertRaises(OSError):
                meter.select_path(paths)

    def test_descriptor_mismatch_stops_before_vendor_requests(self):
        for key in MockUsb().descriptors:
            usb = MockUsb()
            usb.descriptors[key] = b"\0"
            with self.assertRaises(ValueError):
                meter.Meter(usb)
            self.assertEqual(usb.trace, [])
        usb = MockUsb()
        usb.fdss = meter.FDSS[:-1] + b"\xFF"
        with self.assertRaises(ValueError):
            meter.Meter(usb)
        self.assertEqual(usb.trace, [(0x40, 0)])

    def test_allowlist_and_transfer_length(self):
        for code, op, size in ((0x40, 0, 16), (0x5E, 0, 160), (0x5F, 1, 4), (0x5F, 2, 4), (0x60, 0, 32), (0x60, 2, 144)):
            packet, length = meter.setup(code, op)
            self.assertEqual(struct.pack("<Q", packet), struct.pack("<BBHHH", 0xC1, code, op, 0, size))
            self.assertEqual(length, size)
        control = Mock(return_value=1)  # succeeds, transfers zero bytes
        ep = meter.Endpoint(1, None, control)
        for q in ((0x50, 0), (0x5D, 100), (0x40, 1), (0x5E, 1), (0x5F, 0), (0x5F, 3),
                  (0x5F, 4), (0x5F, 5), (0x5F, 6), (0x5F, True), (0x60, 1), (0x60, False),
                  (0x61, 0), (0x80, 1)):
            with self.assertRaises(ValueError):
                ep.request(*q)
        control.assert_not_called()
        with self.assertRaises(OSError):
            ep.request(0x5E)
        with self.assertRaises(OSError):
            ep.request(0x60)

    def test_unknown_stale_busy_or_missing_reports_never_command(self):
        for bad in (b"", b"OLD!" + report()[4:], report()[:-1], report(mode=3),
                    report(reserved=3), report(cmd=0xC1), report(cmd=0x87), report(cmd=0x81),
                    report(flags=64), report(states=(8, 1)), report(states=(5, 1)), report(bits=(6, 3)),
                    report(bits=(8, 0)), report(first=math.nan), report(first=math.inf),
                    report(mode=0, states=(0, 0)), TimeoutError()):
            usb = MockUsb(bad)
            with self.assertRaises((OSError, ValueError)):
                meter.Meter(usb).change("close")
            self.assertEqual(usb.commands, [])

    def test_wait_for_foreground_and_new_report(self):
        for op, action in enumerate(("open", "close"), 1):
            initial = closed() if op == 1 else report()
            pending = bytearray(initial)
            pending[27] = op | 0x80
            late = bytearray(initial)
            late[27] = op
            final = closed(cmd=op) if op == 2 else report(cmd=op)
            usb = MockUsb(initial, pending, late, final, final)
            device, clock = meter.Meter(usb), Clock()
            r = device.change(action, clock=clock, sleep=clock.advance)
            self.assertEqual(r, meter.decode(final))
            self.assertEqual(device.change(action), r)  # already reached
            self.assertEqual(usb.commands, [op])

    def test_rejected_unconfirmed_and_timed_out_are_not_retried(self):
        for bad in (report(cmd=0x42), report(cmd=1), OSError("disconnected")):
            usb = MockUsb(report(), bad)
            with self.assertRaises((OSError, ValueError)):
                meter.Meter(usb).change("close")
            self.assertEqual(usb.commands, [2])
        usb = MockUsb(report())
        usb.ack = b"\x01AK9"
        with self.assertRaises(ValueError):
            meter.Meter(usb).change("close")
        self.assertEqual(usb.commands, [2])
        usb, clock = MockUsb(report(), *([report(cmd=0x82)] * 65)), Clock()
        with self.assertRaises(TimeoutError):
            meter.Meter(usb).change("close", clock=clock, sleep=clock.advance)
        self.assertEqual(usb.commands, [2])

    def test_t9_legacy_reserved_and_ack_bytes_are_read_only(self):
        self.assertEqual(meter.COMMANDS, ("open", "close"))
        for reserved in range(3):
            for cmd in (3, 4, 5):
                for flags in (0, 0x40, 0x80):
                    data = report(reserved=reserved, cmd=flags | cmd)
                    r = meter.decode(data)
                    self.assertEqual(r.delta, 2)
                    with contextlib.redirect_stdout(io.StringIO()):
                        CLI["show"](r)
                    if flags == 0x80:
                        usb = MockUsb(data)
                        with self.assertRaises(ValueError):
                            meter.Meter(usb).change("close")
                        self.assertEqual(usb.commands, [])
                    else:
                        self.assertEqual(r.command, 0)

    @unittest.skipUnless(os.name == "nt", "Windows ctypes")
    def test_mock_dll_lifetime_and_endpoint(self):
        # All three WinDLLs are replaced before enumeration or CreateFile.
        dll = Mock()
        frames = MockUsb(closed(), trigger_report())

        def put(ptr, n):
            ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint32))[0] = n
            return 0

        def listed(guid, instance, buf, size, flags):
            buf.value = PATH
            return 0

        def desc(dev, kind, index, lang, buf, size, n):
            data = frames.descriptor(kind, index)
            buf.raw = data
            put(n, len(data))
            return 1

        def transfer(dev, packet, buf, size, n, overlap):
            kind, code, value, index, count = struct.unpack("<BBHHH", struct.pack("<Q", packet))
            self.assertEqual((kind, index, size, overlap), (0xC1, 0, count, None))
            buf.raw = frames.request(code, value)
            put(n, size)
            return 1

        dll.CM_Get_Device_Interface_List_SizeW.side_effect = lambda n, *_: put(n, len(PATH) + 2)
        dll.CM_Get_Device_Interface_ListW.side_effect = listed
        dll.CreateFileW.return_value = 7
        dll.WinUsb_GetDescriptor.side_effect = desc
        dll.WinUsb_ControlTransfer.side_effect = transfer
        with patch.object(ctypes, "WinDLL", return_value=dll):
            with meter.connect() as device:
                self.assertEqual(device.read().mode, 0)
                self.assertEqual(device.trigger().triggered, 17)
            frames.descriptors[1, 0] = b"bad"
            with self.assertRaises(ValueError), meter.connect():
                self.fail("unsupported descriptor accepted")
        self.assertEqual(dll.WinUsb_Free.call_count, 2)
        self.assertEqual(dll.CloseHandle.call_count, 2)
        self.assertEqual(dll.WinUsb_SetPipePolicy.call_args.args[1:4], (0, 3, 4))


class Logging(unittest.TestCase):
    def test_alternating_frames_and_return_to_synchronous_measurements(self):
        pairs = [(938, 937), (938, 939), (940, 939), (940, 941), (940, 941), (942, 942)]
        reports = [report(frames=frames, hz=1000000, hz2=50) for frames in pairs]
        self.assertEqual([meter.decode(r).delta for r in reports], [None] * 5 + [2.0])
        usb, clock, output = MockUsb(*reports), Clock(), io.StringIO()
        device = meter.Meter(usb)
        CLI["log"](device, output, device.read(), .6, 100, clock=clock, sleep=clock.advance)
        rows = list(csv.DictReader(io.StringIO(output.getvalue())))
        self.assertEqual([(r["channel"], r["frame"]) for r in rows],
                         [("CH1", "938"), ("CH2", "937"), ("CH2", "939"), ("CH1", "940"),
                          ("CH2", "941"), ("CH1", "942"), ("CH2", "942")])
        self.assertTrue(all(float(r["frequency_hz"]) == (1000000 if r["channel"] == "CH1" else 50)
                            for r in rows))
        self.assertEqual(usb.commands, [])

    def test_accuracy_advice_lists_only_inputs_with_active_warnings(self):
        for hz1, hz2, states, label in ((-2, 50, (1, 1), "CH1"), (50, -2, (1, 1), "CH2"),
                                       (-2, -2, (1, 1), "CH1 и CH2"), (-2, -2, (4, 1), "CH2"),
                                       (-2, 0, (2, 1), ""), (-1, 0, (1, 1), "")):
            with self.subTest(hz1=hz1, hz2=hz2, states=states):
                reading = meter.decode(report(hz=hz1, hz2=hz2, states=states))
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    CLI["show"](reading)
                lines = [line for line in stdout.getvalue().splitlines() if "могут быть неточны" in line]
                self.assertEqual(len(lines), int(bool(label)))
                if label:
                    self.assertTrue(lines[0].startswith(label + " · DC, AC RMS и полное RMS"))
                    self.assertIn("Увеличьте частоту выборки" if label == "CH1 и CH2"
                                  else "Измерьте быстрый сигнал отдельно", lines[0])
                if states[0] == 1:
                    self.assertIn("DC 1.25 В · RMS 2 В · AC RMS 1.5 В", stdout.getvalue())

    def test_undersampled_frequency_status_and_compatible_csv(self):
        usb = MockUsb(report(hz=50, hz2=-2), report(frames=(71, 72), hz2=0),
                      report(frames=(73, 72), hz=-2), report(frames=(74, 73)))
        device, clock = meter.Meter(usb), Clock()
        stdout, output = io.StringIO(), io.StringIO()
        first = device.read()
        with contextlib.redirect_stdout(stdout):
            CLI["show"](first)
        self.assertIn("F 50 Гц", stdout.getvalue())
        self.assertEqual(stdout.getvalue().count("Мало точек"), 1)
        self.assertNotIn("-2 Гц", stdout.getvalue())
        self.assertEqual(first.delta, 2)
        CLI["log"](device, output, first, .4, 100, clock=clock, sleep=clock.advance)
        reader = csv.DictReader(io.StringIO(output.getvalue()))
        self.assertEqual(reader.fieldnames[-2:], ["host_elapsed_ms", "frequency_undersampled"])
        self.assertEqual([(r["channel"], r["frequency_hz"], r["frequency_undersampled"]) for r in reader],
                         [("CH1", "50.0", "0"), ("CH2", "", "1"), ("CH2", "", "0"),
                          ("CH1", "", "1"), ("CH1", "1000.0", "0"), ("CH2", "2500.0", "0")])
        self.assertEqual(usb.commands, [])

    def test_cli_status_commands_and_csv_are_consistent(self):
        usb = MockUsb(closed(), report(cmd=1), report(flags=4, bits=(6, 7)),
                      report(flags=4, bits=(6, 7)))
        device = meter.Meter(usb)
        stdout, saved = io.StringIO(), io.StringIO()
        with patch.object(meter, "connect", return_value=contextlib.nullcontext(device)), \
                contextlib.redirect_stdout(stdout):
            self.assertEqual(CLI["main"](["open"]), 0)
            self.assertEqual(CLI["main"](["status"]), 0)
            with patch.object(Path, "open", return_value=contextlib.nullcontext(saved)) as output:
                self.assertEqual(CLI["main"](["log", "--seconds", ".01", "--csv", "virtual.csv"]), 0)
                output.assert_called_once_with("x", encoding="utf-8-sig", newline="")
        self.assertIn("DC CH1-CH2 1.25", stdout.getvalue())
        self.assertIn("78% 3.95", stdout.getvalue())
        self.assertEqual(usb.commands, [1])
        rows = list(csv.DictReader(io.StringIO(saved.getvalue())))
        self.assertEqual([row["display_dc_v"] for row in rows], ["1.0", "-0.25"])

    def test_disconnect_keeps_complete_rows(self):
        usb = MockUsb(report(), OSError("disconnected"))
        device, clock, output = meter.Meter(usb), Clock(), io.StringIO()
        with self.assertRaises(OSError):
            CLI["log"](device, output, device.read(), 1, 100, clock=clock, sleep=clock.advance)
        self.assertEqual(len(list(csv.DictReader(io.StringIO(output.getvalue())))), 2)
        self.assertEqual(usb.commands, [])

    def test_independent_frames_hold_rollover_and_rel(self):
        flags = 4 | 2 | 16
        usb = MockUsb(
            report(flags=flags, bits=(6, 3), frames=(0xFFFFFFFF, 4), hz=0),
            report(flags=flags | 1, bits=(6, 3), frames=(0xFFFFFFFF, 4), seq=80),
            report(flags=flags, bits=(6, 3), frames=(0, 4)),
            report(frames=(0, 9), states=(1, 2)),
            report(frames=(0xFFFFFFFF, 10), bits=(2, 1)),
        )
        device, clock, file = meter.Meter(usb), Clock(), io.StringIO()
        n = CLI["log"](device, file, device.read(), .5, 100, clock=clock, sleep=clock.advance)
        rows = list(csv.DictReader(io.StringIO(file.getvalue())))
        self.assertEqual(n, 4)
        self.assertEqual([(r["channel"], r["frame"]) for r in rows],
                         [("CH1", "4294967295"), ("CH2", "4"), ("CH1", "0"), ("CH2", "10")])
        self.assertEqual([float(r["host_elapsed_ms"]) for r in rows], [0, 0, 200, 400])
        a, b = rows[:2]
        self.assertEqual([a[k] for k in ("dc_v", "ref_v", "display_dc_v", "display_min_v",
                                        "display_max_v", "total_rms_v", "ac_rms_v", "vpp_v",
                                        "frequency_hz", "battery_pct", "battery_v", "roll", "avg4")],
                         ["1.25", "0.25", "1.0", "-1.25", "2.75", "2.0", "1.5", "4.0", "",
                          "78", "3.95", "1", "1"])
        self.assertEqual((b["ref_v"], b["dc_v"], b["display_dc_v"]), ("", "-0.75", "-0.75"))
        self.assertEqual(rows[-1]["display_min_v"], "")
        self.assertEqual(usb.commands, [])

    def test_timestamps_use_receipt_before_file_creation_and_skip_missed_polls(self):
        usb = MockUsb(report(frames=(7, 7), tick=0xffffffff), report(frames=(8, 8), tick=230))
        device, clock, output = meter.Meter(usb), Clock(), io.StringIO()
        first = device.read()
        stamp = CLI["receipt"](clock)
        clock.advance(.245)
        CLI["log"](device, output, first, .4, 100, clock=clock, sleep=clock.advance, first_at=stamp)
        data = list(csv.DictReader(io.StringIO(output.getvalue())))
        self.assertEqual([float(r["host_elapsed_ms"]) for r in data], [0, 0, 300, 300])
        self.assertEqual([int(r["report_ms"]) for r in data], [0xffffffff, 0xffffffff, 230, 230])
        self.assertEqual(data[0]["host_utc"], stamp[1])

    def test_difference_requires_same_frame_and_compatible_references(self):
        self.assertEqual(meter.decode(report()).delta, 2)
        self.assertEqual(meter.decode(report(flags=4, bits=(6, 7))).delta, 1.25)
        for data in (report(flags=4, bits=(6, 3)), report(frames=(1, 2)), report(states=(4, 1))):
            self.assertIsNone(meter.decode(data).delta)

    def test_closed_meter_does_not_open_or_create_file(self):
        usb = MockUsb(closed())
        args = CLI["parse"](["log", "--csv", "virtual-meter-test.csv"])
        with patch.object(Path, "open") as output, self.assertRaises(ValueError):
            CLI["run"](args, meter.Meter(usb))
        output.assert_not_called()
        self.assertEqual(usb.commands, [])

    def test_cli_rejects_bad_duration_before_usb(self):
        for argv in (["--seconds", "nan"], ["--seconds", "-1"], ["--period-ms", "0"]):
            with patch.object(meter, "connect") as connect, contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    CLI["main"](["log", "--csv", "virtual-meter-test.csv", *argv])
                connect.assert_not_called()
        with patch.object(meter, "connect") as connect, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                CLI["main"](["log", "--csv", __file__])
            connect.assert_not_called()


class Trigger(unittest.TestCase):
    def test_only_exact_groups_or_an_empty_report(self):
        self.assertIsNone(meter.decode_trigger(EMPTY_TRIGGER))
        p = trigger_report(time_ms=0, requested=2, captured=1, triggered=0, displayed=1, window_us=417)
        self.assertEqual(meter.decode_trigger(p), meter.TriggerReport(1, 0, 2, 1, 0, 1, 417))
        for bad in (None, b"", report(), b"DMT9" + bytes(28), EMPTY_TRIGGER[:-1], EMPTY_TRIGGER + b"\0",
                    trigger_report(0), trigger_report(window_us=0), trigger_report(requested=25),
                    trigger_report(requested=1, captured=1, triggered=1, displayed=1),
                    trigger_report(captured=0, triggered=0, displayed=0), trigger_report(captured=25),
                    trigger_report(triggered=20), trigger_report(displayed=19), trigger_report(triggered=0)):
            with self.assertRaisesRegex(ValueError, "DPA9"):
                meter.decode_trigger(bad)

    def test_single_read_never_opens_meter_or_starts_bode(self):
        for data, text in ((EMPTY_TRIGGER, "Нет данных"), (trigger_report(), "получено 19 из 24")):
            usb, out = MockUsb(data), io.StringIO()
            with patch.object(meter, "connect", return_value=contextlib.nullcontext(meter.Meter(usb))), \
                    contextlib.redirect_stdout(out):
                self.assertEqual(CLI["main"](["trigger"]), 0)
            self.assertIn(text, out.getvalue())
            self.assertEqual(usb.trace, [(0x40, 0), (0x60, 0)])

    def test_one_empty_csv_read_keeps_header_only(self):
        usb, saved, out = MockUsb(EMPTY_TRIGGER), io.StringIO(), io.StringIO()
        with patch.object(meter, "connect", return_value=contextlib.nullcontext(meter.Meter(usb))), \
                patch.object(Path, "open", return_value=contextlib.nullcontext(saved)), \
                contextlib.redirect_stdout(out):
            self.assertEqual(CLI["main"](["trigger", "--csv", "virtual.csv"]), 0)
        self.assertIn("Нет данных", out.getvalue())
        self.assertEqual(saved.getvalue().splitlines(),
                         ["host_utc,sequence,time_ms,requested,captured,triggered,displayed,window_us,host_elapsed_ms"])
        self.assertEqual(usb.trace, [(0x40, 0), (0x60, 0)])

    def test_interrupt_after_first_row_releases_interface(self):
        device, saved = Mock(), io.StringIO()
        device.trigger.side_effect = (meter.decode_trigger(trigger_report()), KeyboardInterrupt())
        with patch.object(meter, "connect", return_value=contextlib.closing(device)), \
                patch.object(Path, "open", return_value=contextlib.nullcontext(saved)), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(CLI["main"](["trigger", "--seconds", "1", "--period-ms", "5",
                                          "--csv", "virtual.csv"]), 130)
        device.close.assert_called_once_with()
        self.assertEqual(len(list(csv.DictReader(io.StringIO(saved.getvalue())))), 1)

    def test_repeated_stop_empty_slots_rollover_and_skipped_sequences(self):
        last = trigger_report(0xffffffff, time_ms=0xffffffff)
        current = trigger_report(1, time_ms=0)
        free = trigger_report(3, time_ms=40, captured=24, triggered=0, displayed=24, window_us=417)
        usb = MockUsb(last, last, current, last, EMPTY_TRIGGER, EMPTY_TRIGGER, current, free, free)
        device, clock, output, console = meter.Meter(usb), Clock(), io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(console):
            rows = CLI["trigger_log"](device, output, device.trigger(), .9, 100,
                                      clock=clock, sleep=clock.advance)
        self.assertEqual(console.getvalue().count("Нет данных"), 1)
        self.assertEqual(usb.trace, [(0x40, 0)] + [(0x60, 0)] * 9)
        self.assertEqual(rows, 3)
        data = list(csv.DictReader(io.StringIO(output.getvalue())))
        self.assertEqual([x["sequence"] for x in data], ["4294967295", "1", "3"])
        self.assertEqual([x["time_ms"] for x in data], ["4294967295", "0", "40"])
        self.assertEqual(list(data[-1].values())[3:8], ["24", "24", "0", "24", "417"])
        self.assertEqual([float(x["host_elapsed_ms"]) for x in data], [0, 200, 700])
        self.assertTrue(data[0]["host_utc"].endswith("+00:00"))

    def test_stop_console_prints_only_new_groups(self):
        group = trigger_report(4)
        usb = MockUsb(group, group, group, trigger_report(5))
        device, clock, out = meter.Meter(usb), Clock(), io.StringIO()
        with contextlib.redirect_stdout(out):
            rows = CLI["trigger_log"](device, None, device.trigger(), .4, 100,
                                      clock=clock, sleep=clock.advance)
        self.assertEqual(rows, 2)
        self.assertEqual(len(out.getvalue().splitlines()), 2)
        self.assertIn("окно Auto 2000 мкс", out.getvalue())

    def test_unsupported_firmware_creates_no_file_and_does_not_retry(self):
        for bad in (report(), TimeoutError("stall")):
            usb, err = MockUsb(bad), io.StringIO()
            with patch.object(meter, "connect", return_value=contextlib.nullcontext(meter.Meter(usb))), \
                    contextlib.redirect_stderr(err), patch.object(Path, "open") as output:
                self.assertEqual(CLI["main"](["trigger", "--csv", "virtual.csv"]), 1)
                output.assert_not_called()
            self.assertIn("DPA9", err.getvalue())
            self.assertEqual(usb.trace, [(0x40, 0), (0x60, 0)])

    def test_csv_exclusive_open_and_disconnect(self):
        args = ["trigger", "--seconds", "1", "--period-ms", "5", "--csv", "virtual.csv"]
        for collision in (False, True):
            usb, out, err = MockUsb(trigger_report(), OSError("disconnected")), io.StringIO(), io.StringIO()
            with patch.object(meter, "connect", return_value=contextlib.nullcontext(meter.Meter(usb))), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err), \
                    patch.object(Path, "open", return_value=contextlib.nullcontext(out)) as output:
                if collision:
                    output.side_effect = FileExistsError("duplicate")
                self.assertEqual(CLI["main"](args), 1)
                output.assert_called_once_with("x", encoding="utf-8-sig", newline="")
            self.assertIn("duplicate" if collision else "disconnected", err.getvalue())
            self.assertEqual(len(list(csv.DictReader(io.StringIO(out.getvalue())))), 0 if collision else 1)
            self.assertEqual(usb.trace, [(0x40, 0)] + [(0x60, 0)] * (1 if collision else 2))

    def test_reject_invalid_polling_or_existing_file_before_usb(self):
        for opts in (["--period-ms", "50"], ["--seconds", "nan"], ["--seconds", "0"],
                     ["--seconds", "1", "--period-ms", "-1"], ["--csv", __file__]):
            with patch.object(meter, "connect") as connect, contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    CLI["main"](["trigger", *opts])
                connect.assert_not_called()


@unittest.skipUnless(ARM, "pass --arm with Unicorn and a complete local Plus build")
class Firmware(unittest.TestCase):
    def test_frequency_warning_through_arm_snapshot_and_ep0(self):
        from plus.armtest import BASE
        from plus.lab import p
        from plus.monitor_test import mirror

        rig, read, issue = mirror()
        original = meter.decode(issue(1))
        # Model only the two R41 frequency results. Execute both the real
        # snapshot publisher and EP0 reader in the linked image.
        for inputs, expected in (((50, -2), [(50, False), (None, True)]),
                                 ((-2, 50), [(None, True), (50, False)]),
                                 ((0, -1), [(None, False), (None, False)])):
            rig.w(0x43060808, "dd", *inputs)
            rig.run(p["publishMeter"] - BASE, 1)
            r = meter.decode(read())
            self.assertEqual([(c.hz, c.hz_undersampled) for c in r.channels], expected)
            self.assertEqual(r.delta, original.delta)
            self.assertEqual([c.rms for c in r.channels], [c.rms for c in original.channels])

    def test_dpa9_real_setup_rejects_wrong_packets_and_leaves_active_sweep(self):
        from plus.paths import OUT
        from plus.pc_usb_test import Bus, STOP

        bus = Bus(OUT.read_bytes(), native_setup=True)
        bus.m.mem_map(0x01C19000, 0x1000)
        self.assertEqual(bus.request(9, 1, 0, kind=0), b"")
        for value, size in ((1, 32), (0, 31), (0, 33)):
            self.assertIsNone(bus.request(0x60, value, size))
        for kwargs in ({"index": 1}, {"kind": 0x41}, {"kind": 0xc0}):
            self.assertIsNone(bus.request(0x60, 0, 32, **kwargs))
        self.assertEqual(bus.request(0x60, 0, meter.DPA9.size), EMPTY_TRIGGER)
        bus.start(hz=1000, mv=600, dc=400)
        before = bus.status()
        self.assertIsNone(meter.decode_trigger(bus.request(0x60, 0, meter.DPA9.size)))
        self.assertEqual(bus.status(), before)
        bus.status(STOP)
        bus.poll()

    def test_real_ep0_and_foreground(self):
        from plus.armtest import BASE, SYS
        from plus.lab import Rig, p
        from plus.paths import OUT
        from plus.pc_usb_test import Bus, CONFIGURED, FDSS

        image = OUT.read_bytes()
        bus = Bus(image, native_setup=True)
        bus.m.mem_map(0x01C19000, 0x1000)
        self.assertEqual(bus.request(9, 1, 0, kind=0), b"")
        sizes = {(1, 0): 18, (2, 0): 25, (3, 1): 26, (3, 2): 50}
        ep = Mock()
        ep.descriptor.side_effect = lambda k, i=0: bus.request(
            6, (k << 8) | i, sizes[k, i], kind=0x80, index=0x409 if k == 3 else 0)
        ep.request.side_effect = lambda code: bus.request(code, 0, meter.setup(code, 0)[1])
        device = meter.Meter(ep)
        self.assertEqual(device.read().mode, 0)
        self.assertIsNone(device.trigger())

        rig = Rig(image)
        self.assertEqual(rig.start(), 1)
        rig.waves()
        rig.ui()
        rig.w(FDSS, "B", 5)
        rig.w(CONFIGURED, "B", 1)
        sent = []
        rig.stub(0x13128, lambda _, addr, n, *unused: sent.append((addr, n)))

        def request(code, value=0):
            rig.w(0x43100000, "Q", meter.setup(code, value)[0])
            rig.run(p["monitorRequest"] - BASE, 0x43100000)
            reply = bytes(rig.mem.mem_read(*sent.pop()))
            if code == 0x5E:
                self.assertEqual(reply[26], 0)
            return reply

        def redraw(_):
            rig.ui("touch")
            rig.ui()

        ep.request.side_effect = request
        rig.ui()
        for action in ("open", "close"):
            r = device.change(action, sleep=redraw)
            if action != "close":
                self.assertEqual([ch.hz for ch in r.channels], [1000, 2500])
                self.assertEqual(r.delta, -0.5)
                rig.waves()
                rig.w(SYS + 0xE0, "I", 64)
                rig.ui()
                zoom = device.read()
                self.assertEqual([ch.state for ch in zoom.channels], [3, 1])
                self.assertIsNone(zoom.delta)
                self.assertEqual(zoom.channels[1].hz, 2500)
        self.assertEqual(r.mode, 0)


if __name__ == "__main__":
    unittest.main()
