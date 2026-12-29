"""Offline tests of the Windows bench bridge. --arm also exercises the local ISO."""

import base64
import contextlib
import ctypes
import io
import json
import struct
import sys
import unittest
from unittest.mock import Mock, patch

from plus import bench_winusb as bench


ARM = "--arm" in sys.argv
if ARM:
    sys.argv.remove("--arm")
DRIVE = bench.Drive(1000, -500, 10, 30_000_000)
CONFIG = bench.meter.CONFIG + b"\x00\x02\x00"
HELLO = ["DPOS350P Screen Snapshot", bench.meter.DEVICE.hex(), CONFIG.hex(), bench.meter.FDSS.hex()]


class Wire:
    """Emulate both USB endpoints without opening any real handle."""
    hello = HELLO
    phase = token = mv = hz = wait = 0
    stamp = 100.0
    caps = struct.pack("<4sHH", b"DPC8", 2500, 5000)
    table = struct.pack("<4s5I", b"DBT7", 42, 501, 10, 50_000_000, 500)
    meta = struct.pack("<BBHI", 127, 1, 0, 3479)
    fail = None
    count = 2200
    step = 1

    def __init__(self):
        self.trace = []

    def __call__(self, code, value, size):
        self.trace.append(code)
        if code in (-1, bench.ROWS, bench.READ, bench.CH1, bench.CH2):
            return bytes([code & 255]) * size
        if code == bench.INFO:
            return bench.meter.FDSS
        if code in (bench.BEGIN, bench.RLE, bench.POLL, bench.END, bench.BULK):
            phase = {bench.BEGIN: 1, bench.RLE: 1, bench.END: 0}.get(code, 2)
            return bytes((127, phase, 3, 3 if phase else 0))
        if code == bench.META:
            return self.meta
        if code == bench.CLOCK:
            return struct.pack("<II", 700, 21)
        if code == bench.TIMING:
            return struct.pack("<BBHIII", 127, 1, 0, 30, 21, 5)
        if code == bench.TABLE:
            return self.table
        if code == bench.CAPS:
            return self.caps
        if code == bench.MV:
            self.new_mv = value
        elif code == bench.WAIT:
            self.new_wait = value
        elif code == bench.HIGH:
            self.upper = (value & 0x7fff) << 16
        elif code in (bench.START, bench.NEXT):
            if code == bench.START:
                self.hz, self.mv, self.wait = self.upper | value, self.new_mv, self.new_wait
            self.token = self.token % 255 + 1
            self.phase = bench.POSTED
        elif code == bench.STOP:
            self.phase = bench.IDLE if self.phase in (bench.IDLE, bench.FAILED) else bench.STOPPING
        elif code not in (bench.OPEN, bench.STATUS, bench.OFFSET):
            raise AssertionError(code)
        if self.fail == code:
            self.fail = None
            raise OSError("timeout\ncontrol")
        return struct.pack("<4s4BIHHIIIIQIIiiII", b"DPB7", self.phase, int(self.phase == bench.FAILED),
                           self.token, int(not self.mv), self.hz, self.mv, self.wait,
                           value if code == bench.OFFSET else 17, 37, self.count, self.step,
                           2_375_000_000, 1_000_000, 10_000_000, 251, 251, 63, 64)

    def sleep(self, seconds):
        self.stamp += seconds
        if self.phase == bench.STOPPING:
            self.phase = bench.IDLE

    def bridge(self, drive=None):
        return bench.Bridge(self, drive, clock=lambda: self.stamp, sleep=self.sleep)


def commands(hz=1000, wait=0, dc=-500):
    pair = [[bench.MV, 1000, 64]]
    if dc:
        pair.append([bench.OFFSET, dc & 65535, 64])
    return pair + [[bench.WAIT, wait, 64], [bench.HIGH, 0x8000 | hz >> 16, 64],
                   [bench.START, hz & 65535, 64]]


def start(link, **kwargs):
    for msg in commands(**kwargs):
        reply = link.request(msg)
    return reply[6]


class Protocol(unittest.TestCase):
    def test_passive_t10_segments_bound_to_header_and_only_by_request(self):
        def wire(code, value, size):
            self.assertEqual(code, 0x60)
            sent.append(value)
            if value == 3:
                return bytes(head)
            if value == 2:
                return b"DME1" + bytes(140)
            if value == 5:
                return b"DHC3" + bytes(76)
            if size == 1072:
                return b"DTR1" + head[4:12] + bytes(1060)
            n = {512: 2040, 513: 2000, 768: 2020}[value]
            data = bytearray(struct.pack("<4sIIHH", b"DBC1", 42 if value < 768 else 41, 101, value, n))
            data += bytes(4080)
            if corrupt:
                data[-1] = 1
            return bytes(data)
        head = bytearray(896)
        struct.pack_into("<4sII", head, 0, b"DSE1", 42,101)
        struct.pack_into("<I", head, 40, 1010)
        head[66:70] = bytes([3,5,2,2])
        sent, corrupt = [], False
        with self.assertRaises(ValueError):
            bench.Bridge(wire, DRIVE, segments=True)
        for link in (bench.Bridge(wire),bench.Bridge(wire,DRIVE)):
            with self.assertRaises(ValueError):
                link.request([0x60,3,896])
        link = bench.Bridge(wire, segments=True)
        for op,v,n in [(0x60,3,893),(0x60,256,1072),(0x60,512,4096),(0x60,1,80),(0x50,0,64),(0x80,0,4)]:
            with self.assertRaises(ValueError):
                link.request([op,v,n])
        self.assertEqual(sent,[])
        for value,n in [(3,896),(2,144),(5,80),(256,1072),(257,1072),(512,4096),(513,4096)]:
            self.assertEqual(len(link.request([0x60,value,n])),n)
        sent.clear()
        for v,n in [(4,1072),(258,1072),(514,4096),(768,4096),(512,4095)]:
            with self.assertRaises(ValueError):
                link.request([0x60,v,n])
        self.assertEqual(sent,[])
        corrupt = True
        with self.assertRaisesRegex(ValueError,"DBC1"):
            link.request([0x60,513,4096])
        corrupt = False
        struct.pack_into("<II",head,112,41,101)
        link.request([0x60,3,896])
        self.assertEqual(len(link.request([0x60,768,4096])),4096)
        with self.assertRaises(ValueError):
            link.request([0x60,769,4096])
        head[69]=25
        with self.assertRaises(ValueError):
            link.request([0x60,3,896])
        with self.assertRaises(ValueError):
            link.request([0x60,512,4096])
        link.close()

    def test_ctypes_ep0_and_ep1(self):
        fake, dev = Mock(), Mock()
        dev.ep.descriptor.return_value = CONFIG
        dev.ep.handle = 101
        with patch.object(ctypes, "WinDLL", return_value=fake, create=True):
            wire = bench.WinUSB(dev)
            dev.ep.descriptor.return_value = CONFIG[:-1]
            with self.assertRaises(ValueError):
                bench.WinUSB(dev)
        self.assertEqual(wire.hello, HELLO)
        self.assertEqual(fake.WinUsb_SetPipePolicy.call_args.args[:4], (101, 0x81, 3, 4))

        def copy(handle, what, buf, size, transferred, async_ptr):
            self.assertEqual(handle, 101)
            self.assertIsNone(async_ptr)
            ctypes.cast(transferred, ctypes.POINTER(ctypes.c_uint32))[0] = size
            ctypes.memset(buf, 0xab, size)
            return 1

        wire.control.side_effect = wire.read.side_effect = copy
        self.assertEqual(wire(bench.HIGH, 0x8001, 64), b"\xab" * 64)
        packet = struct.pack("<BBHHH", 0xc1, bench.HIGH, 0x8001, 0, 64)
        self.assertEqual(wire.control.call_args.args[1], int.from_bytes(packet, "little"))
        self.assertEqual(wire(-1, 0, 8222), b"\xab" * 8222)
        self.assertEqual(wire.read.call_args.args[1], 0x81)
        wire.read.side_effect = None
        with self.assertRaises(OSError):
            wire(-1, 0, 7)
        for args in ((0x80, 0, 4), (0x5F, 1, 4), (0x64, 0, 4)):
            with self.assertRaises(ValueError):
                wire(*args)

    def test_no_drive_no_active_or_arbitrary_requests(self):
        w = Wire()
        link = w.bridge()
        for code in (*range(0x51, 0x5a), 0x5d, 0x5e, 0x5f, 0x80, 0x90, 0xb9, -1, 256, 0x4a):
            with self.assertRaises(ValueError):
                link.request([code, 0, 64])
        for row in ([0x40, False, 16], [0x40, 0, 16.0], [0x49, 0, 7], [0x40, 1, 16], [0x50, 0, -1],
                    [0x50, 65536, 64], [0x50, 0, 4097], [-1, 0, bench.FRAME+1], [1, 2], "x", {}):
            with self.assertRaises(ValueError):
                link.request(row)
        link.close()
        self.assertEqual(w.trace, [])
        self.assertEqual(link.request([0x40, 0, 16]), bench.meter.FDSS)
        self.assertEqual(link.request([0x5c, 0, 8]), w.caps)
        self.assertEqual(link.request([0x50, 0, 64])[:4], b"DPB7")
        self.assertEqual(link.request([0x49, 0, 8]), struct.pack("<II", 700, 21))

    def test_hello_json_and_line_errors(self):
        out = io.StringIO()
        src = io.StringIO('[64,0,16]\nnot-json\n[128,0,4]\n[73,0,8]\n')
        w = Wire()
        with patch.object(bench, "bench_session", return_value=contextlib.nullcontext()), \
                patch.object(bench.meter, "connect", return_value=contextlib.nullcontext(object())), \
                patch.object(bench, "WinUSB", return_value=w), patch.object(sys, "stdin", src), \
                contextlib.redirect_stdout(out):
            self.assertEqual(bench.main([]), 0)
        first, header, invalid, denied, clock = out.getvalue().splitlines()
        self.assertEqual(json.loads(first), HELLO)
        self.assertEqual(base64.b64decode(header), bench.meter.FDSS)
        self.assertEqual((invalid[0], denied[0]), ("!", "!"))
        self.assertEqual(len(base64.b64decode(clock)), 8)
        self.assertEqual(w.trace, [bench.INFO, bench.CLOCK])

    def test_second_cli_cannot_touch_usb_during_first_handshake(self):
        mutex = Mock()
        mutex.CreateMutexW.side_effect = [100, 101, 102]
        stderr = io.StringIO()
        with patch.object(sys, "platform", "win32"), \
                patch.object(ctypes, "WinDLL", return_value=mutex, create=True), \
                patch.object(ctypes, "set_last_error", create=True), \
                patch.object(ctypes, "get_last_error", side_effect=[0, 183, 0], create=True), \
                patch.object(bench.meter, "connect") as connect, contextlib.redirect_stderr(stderr):
            with self.assertRaisesRegex(OSError, "unplug"):
                with bench.bench_session():
                    self.assertEqual(bench.main(["--drive", "600", "400", "10", "100000"]), 1)
                    self.assertIn("Другая команда", stderr.getvalue())
                    connect.assert_not_called()
                    mutex.CloseHandle.assert_called_once_with(101)
                    raise OSError("unplug")
            with bench.bench_session():
                pass
        self.assertEqual([x.args[0] for x in mutex.CloseHandle.call_args_list], [101, 100, 102])
        self.assertEqual(len({x.args[2] for x in mutex.CreateMutexW.call_args_list}), 1)

    def test_table_only_after_metadata_exact_blocks(self):
        w = Wire()
        link = w.bridge()
        first = [bench.ROWS, 42 << 8, 4096]
        with self.assertRaises(ValueError):
            link.request(first)
        self.assertEqual(link.request([bench.TABLE, 0, 24]), w.table)
        self.assertEqual(len(link.request(first)), 4096)
        self.assertEqual(len(link.request([bench.ROWS, 42 << 8 | 1, 1916])), 1916)
        for val, n in ((41 << 8, 4096), (42 << 8 | 1, 1915), (42 << 8 | 2, 1)):
            with self.assertRaises(ValueError):
                link.request([bench.ROWS, val, n])
        w.table = struct.pack("<4s5I", b"DBT7", 2, 502, 10, 1000, 500)
        with self.assertRaises(ValueError):
            link.request([bench.TABLE, 0, 24])
        with self.assertRaises(ValueError):
            link.request(first)

    def test_raw_fdss_ep0_last_chunk_and_end(self):
        w = Wire()
        link = w.bridge()
        link.request([bench.BEGIN, 1, 4])
        for msg in ([bench.READ, 127 << 9, 4096], [bench.POLL, 126, 4], [bench.BEGIN, 1, 4]):
            with self.assertRaises(ValueError):
                link.request(msg)
        link.request([bench.POLL, 127, 4])
        link.request([bench.TIMING, 127, 16])
        link.request([bench.READ, 127 << 9, 4096])
        last, size = divmod(bench.FRAME, 4096)
        link.request([bench.READ, 127 << 9 | last, size])
        link.close()
        link.close()
        self.assertEqual(w.trace, [0x41, 0x42, 0x48, 0x43, 0x43, 0x44])

    def test_fdss_bulk_once_in_declared_length(self):
        for codec, size in ((0, bench.FRAME), (1, 3479)):
            w = Wire()
            w.meta = struct.pack("<BBHI", 127, codec, 0, size)
            link = w.bridge()
            link.request([bench.RLE, 0, 4])
            link.request([bench.POLL, 127, 4])
            with self.assertRaises(ValueError):
                link.request([bench.BULK, 127, 4])
            link.request([bench.META, 127, 8])
            link.request([bench.BULK, 127, 4])
            with self.assertRaises(ValueError):
                link.request([-1, 0, size - 1])
            self.assertEqual(len(link.request([-1, 0, size])), size)
            with self.assertRaises(ValueError):
                link.request([-1, 0, size])
            link.request([bench.END, 127, 4])
            self.assertEqual(w.trace, [0x46, 0x42, 0x47, 0x45, -1, 0x44])

    def test_malformed_fdss_never_arms_bulk(self):
        for tok, codec, n in ((0, 1, 50), (127, 2, 24), (127, 1, 0), (127, 0, 200)):
            w = Wire()
            w.meta = struct.pack("<BBHI", tok, codec, 0, n)
            link = w.bridge()
            link.request([bench.RLE, 0, 4])
            link.request([bench.POLL, 127, 4])
            with self.assertRaises(ValueError):
                link.request([bench.META, 127, 8])
            link.close()
            self.assertEqual(w.trace, [0x46, 0x42, 0x47, 0x44])

    def test_eof_retries_end_only_on_its_own_frame(self):
        class ReleaseLost(Wire):
            def __call__(self, code, value, size):
                reply = super().__call__(code, value, size)
                if code == bench.END and self.trace.count(bench.END) == 1:
                    raise TimeoutError("lost END")
                if code == bench.POLL and self.replaced:
                    return bytes((1, 2, 3, 3))
                return reply

        for replaced in (False, True):
            w = ReleaseLost()
            w.replaced = replaced
            link = w.bridge()
            link.request([bench.RLE, 0, 4])
            if replaced:
                with self.assertRaisesRegex(ValueError, "номер кадра"):
                    link.close()
            else:
                link.close()
                link.close()
            self.assertEqual(w.trace, [bench.RLE, bench.END, bench.POLL] + ([] if replaced else [bench.END]))


class Generator(unittest.TestCase):
    def test_drive_limits_before_connect(self):
        for args in ((9, 0, 10, 1000), (5001, 0, 10, 1000), (5000, 501, 10, 1000),
                     (1001, -2500, 10, 1000), (10, 2501, 10, 1000), (100, 0, 9, 1000),
                     (100, 0, 10, 30_000_001), (5000, 0, 101, 100)):
            with patch.object(bench.meter, "connect") as connect, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(bench.main(["--drive", *map(str, args)]), 1)
                connect.assert_not_called()
        for mv, offset in ((10, 2500), (1000, -2500), (1001, 2499), (5000, -500)):
            bench.Drive(mv, offset, 10, 30_000_000)

    def test_external_only(self):
        for hz in (9, 30000001, 1000.0, False):
            with self.assertRaises(ValueError):
                bench.External(hz)
        with self.assertRaises(ValueError):
            bench.Drive(0, 0, 1000, 1000)
        ok = commands(dc=0)
        ok[0][1] = 0
        for seq in (commands(dc=0), [ok[0], [bench.OFFSET, 0, 64]],
                    ok[:-1] + [[bench.START, 1001, 64]]):
            w = Wire()
            link = w.bridge(bench.External(1000))
            with self.assertRaises(ValueError):
                for req in seq:
                    link.request(req)
            link.close()
            self.assertNotIn(bench.OFFSET, w.trace)
            self.assertNotIn(bench.START, w.trace)
        w = Wire()
        link = w.bridge(bench.External(1000))
        for req in ok:
            link.request(req)
        self.assertEqual((w.hz, w.mv), (1000, 0))
        link.close()

    def test_no_staging_if_unsupported(self):
        for caps in (b"BAD!" + bytes(4), b"", struct.pack("<4sHH", b"DPC8", 499, 5000),
                     struct.pack("<4sHH", b"DPC8", 2500, 999)):
            w = Wire()
            w.caps = caps
            with self.assertRaises(ValueError):
                start(w.bridge(DRIVE))
            self.assertEqual(w.trace, [bench.OPEN, bench.CAPS])

    def test_boundaries_and_token_wrap(self):
        w = Wire()
        w.token, w.hz, w.mv = 255, 750, 50
        link = w.bridge(DRIVE)
        self.assertEqual(start(link, hz=30_000_000, wait=60000), 1)
        self.assertEqual((w.hz, w.wait), (30_000_000, 60000))
        w.phase = bench.AVAILABLE
        self.assertEqual(start(link, hz=10), 2)
        self.assertEqual(w.hz, 10)
        link.close()
        self.assertEqual((w.phase, w.trace.count(bench.STOP)), (bench.IDLE, 1))

    def test_reject_wrong_drive_or_staging(self):
        for payload in ([[bench.MV, 999, 64]], commands(dc=0), commands(dc=-499),
                        commands(wait=60001), commands(hz=999), commands(hz=65536),
                        commands()[1:], commands()[:2] + commands()[3:]):
            w = Wire()
            link = w.bridge(bench.Drive(1000, -500, 1000, 1000))
            with self.assertRaises(ValueError):
                for msg in payload:
                    link.request(msg)
            link.close()
            self.assertNotIn(bench.START, w.trace)
        w = Wire()
        link = w.bridge(DRIVE)
        link.request(commands()[0])
        w.sleep(2.0)
        with self.assertRaises(ValueError):
            link.request(commands()[1])
        link.close()
        self.assertNotIn(bench.OFFSET, w.trace)
        self.assertEqual(w.trace[-1], bench.STOP)

    def test_frame_reads_require_own_available_token(self):
        w = Wire()
        link = w.bridge(bench.Drive(1000, 0, 1000, 1000))
        t = start(link, dc=0)
        first = [bench.CH1, t << 8, 4096]
        with self.assertRaises(ValueError):
            link.request(first)
        w.phase = bench.AVAILABLE
        link.request([bench.STATUS, t, 64])
        link.request(first)
        link.request([bench.CH2, t << 8 | 1, 304])
        for msg in ([bench.CH1, t << 8 | 1, 303], [bench.STATUS, t+1, 64], [bench.NEXT, t+1, 64]):
            with self.assertRaises(ValueError):
                link.request(msg)
        link.request([bench.NEXT, t, 64])
        with self.assertRaises(ValueError):
            link.request(first)
        self.assertEqual(link.request([bench.STOP, 0, 64])[4], bench.STOPPING)
        link.close()
        self.assertEqual((w.phase, w.trace.count(bench.STOP)), (bench.IDLE, 1))

    def test_compressed_adc_window_cannot_cross_the_original_record(self):
        w = Wire()
        link = w.bridge(DRIVE)
        t = start(link)
        w.phase, w.step, w.count = bench.AVAILABLE, 2, 100481
        link.request([bench.STATUS, t, 64])
        w.count += 1  # 37 + 2 * 100482 exceeds 201000 by one sample.
        with self.assertRaisesRegex(ValueError, "границы"):
            link.request([bench.STATUS, t, 64])
        with self.assertRaises(ValueError):
            link.request([bench.CH1, t << 8, 4096])
        link.close()
        self.assertNotIn(bench.CH1, w.trace)
        self.assertEqual((w.phase, w.trace.count(bench.STOP)), (bench.IDLE, 1))

    def test_foreign_session_cannot_be_cancelled_or_renewed(self):
        for drive in (None, DRIVE):
            w = Wire()
            w.phase, w.hz, w.token, w.mv = bench.AVAILABLE, 1000, 11, 1000
            link = w.bridge(drive)
            link.request([bench.OPEN, 0, 64])
            for msg in ([bench.STOP, 0, 64], [bench.STATUS, 11, 64], [bench.NEXT, 11, 64],
                        [bench.MV, 1000, 64], [bench.CH2, 11 << 8, 4096]):
                with self.assertRaises(ValueError):
                    link.request(msg)
            link.close()
            self.assertEqual(set(w.trace), {bench.OPEN})

    def test_foreign_session_replaces_own_before_stop(self):
        w = Wire()
        link = w.bridge(DRIVE)
        start(link)
        w.hz += 1  # Same 8-bit token is not enough.
        with self.assertRaises(ValueError):
            link.request([bench.STOP, 0, 64])
        link.close()
        self.assertNotIn(bench.STOP, w.trace)

    def test_lost_start_or_repeat_ack_does_not_leak_generator(self):
        for code in (bench.START, bench.NEXT):
            w = Wire()
            w.fail = code
            link = w.bridge(DRIVE)
            if code == bench.NEXT:
                t = start(link)
                w.phase = bench.AVAILABLE
                link.request([bench.STATUS, t, 64])
                requests = [[bench.NEXT, t, 64]]
            else:
                requests = commands()
            output = io.StringIO()
            bench.serve(link, map(json.dumps, requests), output)
            self.assertEqual(output.getvalue().splitlines()[-1], "!timeout control")
            self.assertEqual((w.phase, w.trace.count(bench.STOP)), (bench.IDLE, 1))

    def test_eof_error_and_broken_stdout(self):
        for error in ("eof", "json", "pipe"):
            w = Wire()
            link = w.bridge(DRIVE)
            start(link)
            link.request([bench.BEGIN, 0, 4])
            if error == "pipe":
                output = Mock()
                output.write.side_effect = BrokenPipeError()
                with self.assertRaises(BrokenPipeError):
                    bench.serve(link, [], output)
            else:
                bench.serve(link, ["bad"] if error == "json" else [], io.StringIO())
            self.assertEqual((w.phase, w.trace.count(bench.STOP)), (bench.IDLE, 1))
            self.assertEqual(w.trace[-1], bench.END)

    def test_disconnect_with_lost_probe_or_stop_ack_rechecks_before_retry(self):
        for lost in (bench.OPEN, bench.STOP):
            w = Wire()
            link = w.bridge(DRIVE)
            start(link)
            w.fail = lost
            bench.serve(link, [], io.StringIO())
            self.assertEqual((w.phase, w.trace.count(bench.STOP)), (bench.IDLE, 1))
            self.assertEqual(w.trace[-1], bench.OPEN)

    def test_keyboard_interrupt_after_start_commit(self):
        class Interrupted(Wire):
            def __call__(self, code, value, size):
                reply = super().__call__(code, value, size)
                if code == bench.START:
                    raise KeyboardInterrupt
                return reply

        w = Interrupted()
        with self.assertRaises(KeyboardInterrupt):
            bench.serve(w.bridge(DRIVE), map(json.dumps, commands()), io.StringIO())
        self.assertEqual((w.phase, w.trace.count(bench.STOP)), (bench.IDLE, 1))

    def test_lost_probe_then_foreign_owner_is_not_stopped(self):
        class Replaced(Wire):
            def sleep(self, seconds):
                super().sleep(seconds)
                self.token += 1

        w = Replaced()
        link = w.bridge(DRIVE)
        start(link)
        w.fail = bench.OPEN
        with self.assertRaisesRegex(ValueError, "чужой"):
            link.close()
        self.assertNotIn(bench.STOP, w.trace)

    def test_unplug_is_bounded_and_reports_unconfirmed_generator(self):
        class Unplugged(Wire):
            offline = False

            def __call__(self, code, value, size):
                if self.offline:
                    self.trace.append(code)
                    raise OSError("device gone")
                return super().__call__(code, value, size)

        w = Unplugged()
        link, output = w.bridge(DRIVE), io.StringIO()
        start(link)
        link.request([bench.BEGIN, 0, 4])
        w.offline = True
        w.trace.clear()
        with self.assertRaisesRegex(OSError, "GEN"):
            bench.serve(link, ["bad"], output)
        self.assertEqual(w.trace, [bench.OPEN, bench.OPEN, bench.END, bench.POLL])
        self.assertIn("GEN", output.getvalue().splitlines()[-1])

    def test_timed_out_stop_is_not_treated_as_idle(self):
        class Busy(Wire):
            def sleep(self, seconds):
                self.stamp += seconds

        w = Busy()
        link = w.bridge(DRIVE)
        start(link)
        with self.assertRaisesRegex(ValueError, "GEN"):
            link.close()
        self.assertLess(w.stamp, 103.1)
        self.assertEqual(w.trace.count(bench.STOP), 1)


@unittest.skipUnless(ARM, "pass --arm with Unicorn and a complete local Plus build")
class Firmware(unittest.TestCase):
    def test_raw_segments_and_previous_minimum(self):
        from plus.events_test import Capture, example, fixture
        from plus.deep_test import source_bytes
        from plus.paths import OUT
        b = Capture(OUT.read_bytes(),example("glitch"))
        b.capture()
        previous = source_bytes([b.source[3]],3)
        b.wave = lambda i,k,n: fixture(i,k,n,25)
        b.capture()
        current = source_bytes(b.source,3)
        link = bench.Bridge(b.request,segments=True)
        def read(v,n):
            return link.request([0x60,v,n])
        h = read(3,896)
        self.assertEqual(read(2,144)[:4],b"DME1")
        self.assertEqual(read(5,80)[:4],b"DHC3")
        self.assertNotEqual(h[4:12],h[112:120])
        self.assertEqual(read(4,1072)[:12],b"DTR1"+h[112:120])
        for i in range(h[69]):
            self.assertEqual(read(0x100+i,1072)[:12],b"DTR1"+h[4:12])
        for start,row in ((0x200,current),(0x300,previous)):
            for i,offset in enumerate(range(0,len(row),4080)):
                chunk = row[offset:offset+4080]
                self.assertEqual(read(start+i,4096)[16:],chunk.ljust(4080,b"\0"))
        link.close()

    def test_virtual_ep0_stop_committed_but_ack_lost_at_eof(self):
        from plus.paths import OUT
        from plus.pc_usb_test import Bus

        b = Bus(OUT.read_bytes(), native_setup=True)
        b.m.mem_map(0x01C19000, 0x1000)
        self.assertEqual(b.request(9, 1, 0, kind=0), b"")
        trace = []

        def wire(code, value, size):
            trace.append(code)
            result = b.request(code, value, size)
            if code == bench.STOP:
                self.assertEqual(result[4], bench.STOPPING)
                raise TimeoutError("lost ack")
            return result

        link = bench.Bridge(wire, DRIVE, sleep=lambda _: b.poll())
        start(link)
        b.poll()
        self.assertEqual(b.gen_dc[-1], -500)
        link.close()
        self.assertEqual(trace[-3:], [bench.OPEN, bench.STOP, bench.OPEN])
        b.restored()

    def test_real_ep0_table_frame_generator_repeat_restore(self):
        from plus.armtest import B
        from plus.paths import OUT
        from plus.pc_usb_test import Bus

        b = Bus(OUT.read_bytes(), native_setup=True)
        b.m.mem_map(0x01C19000, 0x1000)
        b.w(0x42e68cf4, "I", 1)  # Connected, high speed in the emulated controller.
        b.w(0x42e68d20, "B", 3)
        self.assertEqual(b.request(9, 1, 0, kind=0), b"")
        link = bench.Bridge(b.request, DRIVE, sleep=lambda _: b.poll())
        self.assertEqual(link.request([bench.INFO, 0, 16]), bench.meter.FDSS)
        self.assertEqual(len(link.request([bench.CLOCK, 0, 8])), 8)
        frame = link.request([bench.BEGIN, 0, 4])[0]
        self.assertEqual(link.request([bench.END, frame, 4])[1], 0)
        b.w(B + 0x47, "B", 1)
        b.w(B + 0x4c, "I", 1200)
        b.w(B + 0x54, "III", 20, 1_000_000, 1)
        b.w(B + 0xad19, "BB", 1, 1)
        b.w(B + 0x3ee8, "dd", -4.5, 5.25)
        b.w(B + 0x7d68, "hh", 60, -8)
        b.gate("pc_remember")
        table = link.request([bench.TABLE, 0, 24])
        self.assertEqual(link.request([bench.ROWS, table[4] << 8, 24]),
                         struct.pack("<didi", -4.5, 60, 5.25, -8))
        token = start(link)
        b.poll()
        self.assertEqual(b.gen_dc[-1], -500)
        for _ in range(2):
            b.record()
            b.poll()
        status = link.request([bench.STATUS, token, 64])
        self.assertEqual(status[4], bench.AVAILABLE)
        for code in (bench.CH1, bench.CH2):
            self.assertEqual(link.request([code, token << 8, 3958]), struct.pack("<H", 251 * 64) * 1979)
        repeat = link.request([bench.NEXT, token, 64])[6]
        b.poll()
        b.record()
        b.poll()
        self.assertEqual(link.request([bench.STATUS, repeat, 64])[4], bench.AVAILABLE)
        link.close()
        b.restored()
        self.assertEqual(b.status().phase, bench.IDLE)


if __name__ == "__main__":
    unittest.main()
