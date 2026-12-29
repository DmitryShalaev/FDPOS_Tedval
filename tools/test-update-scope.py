"""Offline tests. No USB, PnP inventory, actual volume or physical eject is used."""

import contextlib
import dataclasses
import io
import json
import os
import runpy
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from plus import scope_module, update, update_windows as windows
from plus.paths import ROOT

CLI = runpy.run_path(str(ROOT / "tools/update-scope.py"))
CURRENT, IMAGE = update.load_image("t10")


def prior_image():
    # A distinct but internally consistent file exercises rollback and
    # collisions on the mock card. Never require old release binaries.
    data = bytearray(IMAGE)
    tag = b"FDPOS_0.2.7_Plus_OLD\0"
    data[update.VERSION:update.VERSION + len(tag)] = tag
    data[-36:] = update.footer(data)
    return bytes(data)


PREVIOUS = prior_image()
PORT = "PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(3)#USB(2)"


def properties(vid=windows.MIRROR, product=windows.PROFILE, location=PORT):
    return [
        {"KeyName": "DEVPKEY_Device_HardwareIds", "Data": [vid + "&REV_0200", vid]},
        {"KeyName": "DEVPKEY_Device_LocationPaths", "Data": [location]},
        {"KeyName": "DEVPKEY_Device_BusReportedDeviceDesc", "Data": product},
    ]


def disk(**changes):
    return {
        "letter": "Z", "guid": "\\\\?\\Volume{00001111-aaaa-2222-3333-444455556666}\\",
        "parent": windows.MASS + r"\123456789",
        "properties": properties(windows.MASS, "V3S USB Devices"),
        "instance": windows.DISK + r"\123456789&0",
        "lun": 0, "usable": True, "filesystem": "FAT32", **changes
    }


class Discovery(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows PowerShell 5.1")
    def test_powershell_metadata_pipeline_with_stubs(self):
        # All hardware-facing calls are shadowed in this child shell.
        stubs = r"""
        function Get-PnpDevice([switch]$PresentOnly) {
            [pscustomobject]@{InstanceId='USB\VID_1209&PID_0001\TEST'}
        }
        function Get-CimInstance($ClassName,$Filter) {
            [pscustomobject]@{PNPDeviceID='USBSTOR\Disk&Ven_XTQKJ&Prod_V3S_Disk&Rev_1.0\TEST&0';
                              Index=1; SCSILogicalUnit=0}
        }
        function Get-PnpDeviceProperty($InstanceId,$KeyName) {
            if ($KeyName -eq 'DEVPKEY_Device_Parent') {
                [pscustomobject]@{Data='USB\VID_0483&PID_5720\TEST'}
                return
            }
            $description = if ($InstanceId -like '*VID_1209*') {'DPOS350P Screen Snapshot'}
                           else {'V3S USB Devices'}
            [pscustomobject]@{KeyName='DEVPKEY_Device_BusReportedDeviceDesc'; Data=$description}
            [pscustomobject]@{KeyName='DEVPKEY_Device_HardwareIds'; Data=@($InstanceId -replace '\\TEST$','')}
            [pscustomobject]@{KeyName='DEVPKEY_Device_LocationPaths'; Data=@('PCIROOT(0)#USB(3)')}
        }
        function Get-Disk($Number) { [pscustomobject]@{BusType='USB'; Number=$Number} }
        function Get-Partition($DiskNumber) { [pscustomobject]@{DriveLetter='Z'} }
        function Get-Volume($Partition) {
            [pscustomobject]@{Path='\\?\Volume{00001111-aaaa-2222-3333-444455556666}\';
                             HealthStatus='Healthy'; DriveLetter=$Partition.DriveLetter; FileSystem='FAT32'}
        }
        """
        with patch.object(windows, "QUERY", stubs + windows.QUERY):
            data = windows.inventory()
        volume = windows.find_volume(data, windows.mirror(data))
        self.assertEqual(volume.guid, disk()["guid"])

    def test_strict_identity(self):
        data = {"mirrors": [{"properties": properties()}, {"properties": properties(product="Other")}]}
        record = windows.mirror(data)
        with self.assertRaises(ValueError):
            windows.mirror({"mirrors": data["mirrors"] * 2})
        target = windows.find_volume({"disks": [disk()]}, record)
        self.assertEqual(target.letter, "Z")
        observed = disk(properties=properties(windows.MASS, "V3S USB Devices\u031eV3"))
        self.assertEqual(windows.find_volume({"disks": [observed]}, record), target)
        for disks in ([], [disk(), disk()], [disk(lun=1)], [disk(usable=False)],
                      [disk(properties=properties(windows.MASS, "V3S USB Devices Extra"))],
                      [disk(filesystem="NTFS")], [disk(properties=properties(windows.MASS, "Other"))],
                      [disk(parent=r"USB\VID_9999&PID_0000\1")], [disk(instance="V3S RAM Disk")],
                      [disk(guid="C:\\")], [disk(letter="Z:\\")]):
            with self.subTest(disks=disks), self.assertRaises(ValueError):
                windows.find_volume({"disks": disks}, record)
        for record in (properties(location=PORT + "#USB(3)"), properties(product="DPOS3560P"), []):
            with self.assertRaises(ValueError):
                windows.find_volume({"disks": [disk()]}, record)
        with patch.object(windows, "volume_name", return_value="swapped"), \
             patch.object(windows, "request_eject") as eject:
            with self.assertRaises(OSError):
                target.eject()
            eject.assert_not_called()

    def test_windows_eject_veto_is_reported_without_forcing(self):
        cfg = Mock()
        cfg.CM_Locate_DevNodeW.return_value = 0
        cfg.CM_Request_Device_EjectW.return_value = 23
        with patch.object(windows.ctypes, "WinDLL", create=True, return_value=cfg):
            with self.assertRaisesRegex(OSError, "CM=23"):
                windows.request_eject(disk()["parent"])
        self.assertEqual(cfg.CM_Request_Device_EjectW.call_count, 1)
        self.assertEqual(cfg.CM_Request_Device_EjectW.call_args.args[-1], 0)


class VirtualCard(unittest.TestCase):
    def setUp(self):
        build = ROOT / "build"
        build.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=build)
        self.addCleanup(temp.cleanup)
        self.root, self.local = Path(temp.name) / "card", Path(temp.name) / "local"
        self.root.mkdir()
        (self.root / "Screenshots").mkdir()
        (self.root / update.INDEXES[0]).write_bytes(bytes(182))
        (self.root / "Screenshots/Тест.bmp").write_bytes(b"fixture")
        (self.root / "Waveform").mkdir()
        (self.root / "System Volume Information").mkdir()
        (self.root / "T4ZERO0.CAL").write_bytes(b"important")
        self.check = Mock()
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def copy(self):
        return update.backup(self.root, self.local, self.check)

    def stage(self, saved, release=CURRENT, data=IMAGE):
        update.stage(self.root, release, data, saved, self.check)

    def test_t10e_is_separate_and_has_no_release_fallback(self):
        bench = update.RELEASES["t10e"]
        self.assertNotEqual(bench.folder, CURRENT.folder)
        self.assertNotEqual(bench.digest, CURRENT.digest)
        self.assertEqual(bench.version, "FDPOS_0.2.7_Plus_T10e")
        with self.assertRaisesRegex(ValueError, "версия"):
            update.validate_image(IMAGE, bench.filename, bench)
        # A renamed T10d with corrected checksums must still be rejected.
        fake = bytearray(IMAGE)
        fake[update.VERSION:update.VERSION + len(bench.tag)] = bench.tag
        fake[-36:] = update.footer(fake)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            update.validate_image(fake, bench.filename, bench)
        with patch.dict(update.RELEASES, t10e=dataclasses.replace(bench, folder=self.root)):
            self.assertEqual(update.image_path("t10e"), self.root / bench.filename)
            with self.assertRaises(FileNotFoundError):
                update.load_image("t10e")

    def test_t10e_round_trip_on_mock_card(self):
        bench = update.RELEASES["t10e"]
        if not (bench.folder / bench.filename).is_file():
            self.skipTest("Run build-plus.py --t10e to test the separate bench ISO")
        _, binary = update.load_image("t10e")
        image = self.root / CURRENT.filename
        image.write_bytes(IMAGE)
        original, saved = self.copy()
        self.stage(saved, bench, binary)
        self.assertEqual(update.image_bytes(image, bench), binary)
        self.assertEqual((self.root / "T4ZERO0.CAL").read_bytes(), b"important")
        self.assertEqual(update.verify_backup(original), saved)
        second, updated = self.copy()
        self.stage(updated)
        self.assertEqual(update.image_bytes(image, CURRENT), IMAGE)
        self.assertEqual(update.iso_names(self.root), [CURRENT.filename])
        self.assertEqual((self.root / "T4ZERO0.CAL").read_bytes(), b"important")
        self.assertEqual(update.verify_backup(second), updated)

    def test_container(self):
        path = self.root / "test.bin"
        path.write_bytes(IMAGE)
        self.assertEqual(update.image_bytes(path, CURRENT), IMAGE)
        for release in (dataclasses.replace(CURRENT, tag=b"xxx"), dataclasses.replace(CURRENT, digest="0" * 64),
                        dataclasses.replace(CURRENT, filename="foo.bar.iso"),
                        dataclasses.replace(CURRENT, filename="foo.ISO")):
            with self.assertRaises(ValueError):
                update.image_bytes(path, release)
        for bad in [IMAGE[:-1], b"DPOS3560P" + IMAGE[9:], IMAGE + b"x",
                    IMAGE[:8192] + bytes([IMAGE[8192] ^ 1]) + IMAGE[8193:],
                    IMAGE[:-36] + bytes(36)]:
            path.write_bytes(bad)
            with self.assertRaises(ValueError):
                update.image_bytes(path)
        for offset, value in ((0x51004, b"eGON.BMP"), (0x51010, bytes(4)), (0x51010, b"\xff" * 4)):
            bad = bytearray(IMAGE)
            bad[offset:offset + len(value)] = value
            bad[-36:] = update.footer(bad)
            with self.assertRaisesRegex(ValueError, "eGON"):
                update.validate_image(bad, path, None)

    def test_backup_covers_user_files_and_detects_changes(self):
        folder, saved = self.copy()
        self.assertEqual(set(saved), {"Screenshots", update.INDEXES[0], "Screenshots/Тест.bmp",
                                      "Waveform", "T4ZERO0.CAL"})
        self.assertEqual(update.verify_backup(folder), saved)
        (folder / "files/T4ZERO0.CAL").write_bytes(b"important"[:-1] + b"!")
        with self.assertRaises(ValueError):
            update.verify_backup(folder)
        with self.assertRaises(ValueError):
            update.backup(self.root, self.root / "local", self.check)
        (self.root / "Screenshots").rename(self.root / "not-a-scope")
        with self.assertRaises(ValueError):
            self.copy()

    def test_external_copy_and_untrusted_manifest(self):
        folder, saved = self.copy()
        moved = self.root.parent / "other-location" / "архив"
        shutil.copytree(folder, moved)
        self.assertEqual(update.verify_backup(moved), saved)
        CLI["run"](CLI["parse"](["verify", str(moved)]))
        meta = moved / "manifest.json"
        clean = json.loads(meta.read_text())
        meta.write_text('{"format":0,' + json.dumps(clean)[1:])
        with self.assertRaisesRegex(ValueError, "Повторяющийся"):
            update.verify_backup(moved)
        for path in ("../escape", "/absolute", "x//file", "./a", r"C:\test", r"\\server\share",
                     "foo/../x", "name:stream", "NUL", "aUX .bin", "com¹.log", "x. ", "x.", "x\\y"):
            invalid = dict(saved)
            invalid[path] = invalid.pop("T4ZERO0.CAL")
            meta.write_text(json.dumps({**clean, "entries": invalid}))
            with self.subTest(path=path), patch.object(update, "file_hash") as read, \
                    self.assertRaises(ValueError):
                update.verify_backup(moved)
            read.assert_not_called()
        for changed in ({"size": True}, {"mtime_ns": None}, {"sha256": "z" * 64}):
            entries = dict(saved)
            entries["T4ZERO0.CAL"] = {**saved["T4ZERO0.CAL"], **changed}
            meta.write_text(json.dumps({**clean, "entries": entries}))
            with self.assertRaisesRegex(ValueError, "манифесте"):
                update.verify_backup(moved)
        meta.write_text(json.dumps(clean))
        (moved / "files/System Volume Information").mkdir()
        with self.assertRaisesRegex(ValueError, "состав"):
            update.verify_backup(moved)

    def test_case_collisions_and_hardlinks(self):
        source = self.root / "T4ZERO0.CAL"
        children = list(self.root.iterdir()) + [source.with_name("t4zero0.cal")]
        listing = Path.iterdir

        def fake_list(folder):
            return iter(children) if folder == self.root else listing(folder)

        with patch.object(Path, "iterdir", fake_list), self.assertRaisesRegex(ValueError, "регистром"):
            self.copy()
        folder, _ = self.copy()
        original = Path.lstat

        def linked(path, *args, **kwargs):
            s = original(path, *args, **kwargs)
            if path == folder / "files/T4ZERO0.CAL":
                return Mock(st_mode=s.st_mode, st_file_attributes=0, st_nlink=2)
            return s

        with patch.object(Path, "lstat", linked), self.assertRaisesRegex(ValueError, "жёсткая ссылка"):
            update.verify_backup(folder)

    def test_reparse_points_at_every_boundary(self):
        folder, _ = self.copy()
        original = Path.lstat
        for link in (folder, folder / "manifest.json", folder / "files",
                     folder / "files/Screenshots", folder / "files/T4ZERO0.CAL",
                     self.root / "Screenshots", self.local):
            def reparse(path, *args, **kwargs):
                s = original(path, *args, **kwargs)
                if path == link:
                    return Mock(st_mode=s.st_mode, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
                return s

            with self.subTest(path=link), patch.object(Path, "lstat", reparse), \
                    self.assertRaisesRegex(ValueError, "ссылка"):
                if link == self.local or link.parent == self.root:
                    self.copy()
                else:
                    update.verify_backup(folder)

    def test_no_manifest_before_completion_and_clean_retry(self):
        for fn, failure in (("file_hash", KeyboardInterrupt()), ("write_new", OSError("disk full")),
                            ("rename", KeyboardInterrupt())):
            before = set(self.local.iterdir()) if self.local.exists() else set()
            with patch.object(update, fn, side_effect=failure), self.assertRaises(type(failure)):
                self.copy()
            folder, = set(self.local.iterdir()) - before
            self.assertFalse((folder / "manifest.json").exists())
            with self.assertRaises(ValueError):
                update.verify_backup(folder)
        complete, saved = self.copy()
        self.assertEqual(update.verify_backup(complete), saved)

    def test_changed_pending_manifest_is_not_published(self):
        def tamper():
            if self.check.call_count == 3:
                pending, = self.local.glob("*/manifest.pending")
                pending.write_bytes(b"{}")

        self.check.side_effect = tamper
        with self.assertRaisesRegex(ValueError, "манифест"):
            self.copy()
        self.assertEqual(list(self.local.glob("*/manifest.json")), [])

    def test_pair_replaces_only_a_recognized_port_record(self):
        path = self.local / "port.json"
        with patch.object(update, "PORT_RECORD", path):
            CLI["save_port"](properties())
            self.assertEqual(update.read_json(path), properties())
            newer = properties(location=PORT + "#USB(3)")
            CLI["save_port"](newer)
            self.assertEqual(update.read_json(path), newer)
            path.write_bytes(b'{"unrelated": 1}')
            with self.assertRaises(ValueError):
                CLI["save_port"](properties())
            self.assertEqual(path.read_bytes(), b'{"unrelated": 1}')

    def test_stage_name_collisions_leave_existing_data_untouched(self):
        previous = self.root / "DPOS350P_Plus_T7.iso"
        previous.write_bytes(PREVIOUS)
        fake = Mock(hex="abcd1234" + "0" * 24)
        for name in (f"{previous.stem}-abcd1234.bak", "abcd1234.tmp"):
            conflict = self.root / name
            conflict.write_bytes(b"belongs to someone else")
            _, saved = self.copy()
            with patch.object(update.uuid, "uuid4", return_value=fake), \
                    self.assertRaises((ValueError, FileExistsError)):
                self.stage(saved)
            self.assertEqual(conflict.read_bytes(), b"belongs to someone else")
            self.assertEqual(update.iso_names(self.root), [previous.name])
            conflict.rename(conflict.with_suffix(".kept"))

    def test_keyboard_interrupt_during_publication(self):
        _, saved = self.copy()
        original = update.rename

        def interrupted(src, dst):
            original(src, dst)
            if dst.suffix == ".iso":
                raise KeyboardInterrupt

        with patch.object(update, "rename", side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            self.stage(saved)
        self.assertEqual(update.iso_names(self.root), [])
        self.assertEqual(next(self.root.glob("*.tmp")).read_bytes(), IMAGE)
        self.stage(self.copy()[1])
        self.assertEqual(update.iso_names(self.root), [CURRENT.filename])

    def test_prior_iso_is_preserved_and_stage_is_idempotent(self):
        prior = PREVIOUS
        previous = self.root / "DPOS350P_Plus_T7.iso"
        previous.write_bytes(prior)
        folder, saved = self.copy()
        self.stage(saved)
        self.assertEqual((folder / "files" / previous.name).read_bytes(), prior)
        self.assertEqual(next(self.root.glob("*.bak")).read_bytes(), prior)
        self.assertEqual(update.iso_names(self.root), [CURRENT.filename])
        before = update.inventory(self.root)
        self.stage(self.copy()[1])
        self.assertEqual(before, update.inventory(self.root))

    def test_foreign_or_multiple_updates_are_not_touched(self):
        other = self.root / "other.ISO"
        other.write_bytes(b"unknown")
        for _ in range(2):
            saved = self.copy()[1]
            with self.assertRaises(ValueError):
                self.stage(saved)
            self.assertEqual(other.read_bytes(), b"unknown")
            (self.root / CURRENT.filename).write_bytes(IMAGE)
        self.assertEqual(len(update.iso_names(self.root)), 2)

    def test_detect_changed_old_image_or_unverified_candidate(self):
        previous = self.root / CURRENT.filename
        previous.write_bytes(IMAGE)
        _, saved = self.copy()
        previous.write_bytes(PREVIOUS)
        before = update.inventory(self.root)
        with self.assertRaisesRegex(ValueError, "после копирования"):
            self.stage(saved)
        with self.assertRaises(ValueError):
            self.stage(saved, release=dataclasses.replace(CURRENT, filename="foo.bar.iso"))
        with self.assertRaises(ValueError):
            self.stage(saved, data=IMAGE[:-1])
        self.assertEqual(update.inventory(self.root), before)

    def test_t9_candidate_build_path_and_rollback_on_mock_card(self):
        image = bytearray(IMAGE)
        t9 = update.RELEASES["t9"]
        image[update.VERSION:update.VERSION + len(t9.tag)] = t9.tag
        image[-36:] = update.footer(image)
        t9 = dataclasses.replace(t9, digest=update.sha(image), folder=self.local / "packaged")
        self.local.mkdir()
        (self.local / t9.filename).write_bytes(image)
        with patch.dict(update.RELEASES, t9=t9), patch.object(update, "BUILD", self.local):
            release, data = update.load_image("t9")
        self.stage(self.copy()[1], release, data)
        self.assertEqual(update.iso_names(self.root), ["DPOS350P_Plus_T9.iso"])
        self.assertEqual(update.image_bytes(self.root / t9.filename, t9), image)
        rollback, saved = self.copy()
        self.stage(saved)
        self.assertEqual(update.iso_names(self.root), [CURRENT.filename])
        self.assertEqual(update.image_bytes(self.root / CURRENT.filename, CURRENT), IMAGE)
        self.assertEqual(next(self.root.glob("*.bak")).read_bytes(), image)
        self.assertEqual((rollback / "files" / t9.filename).read_bytes(), image)
        self.assertEqual((self.root / "T4ZERO0.CAL").read_bytes(), b"important")

    def test_t10_keeps_module_both_on_card_and_in_verified_backup(self):
        image = bytearray(IMAGE)
        release = update.RELEASES["t10"]
        image[update.VERSION:update.VERSION + len(release.tag)] = release.tag
        image[-36:] = update.footer(image)
        module = self.root / "SCOPE.MOD"
        module.write_bytes(b"keep this separate file")
        release = dataclasses.replace(release, digest=update.sha(image), folder=self.local / "dist")
        self.local.mkdir()
        (self.local / release.filename).write_bytes(image)
        with patch.dict(update.RELEASES, t10=release), patch.object(update, "BUILD", self.local):
            target, data = update.load_image("t10")
        backup, saved = self.copy()
        self.stage(saved, target, data)
        self.assertEqual(update.iso_names(self.root), [release.filename])
        self.assertEqual((self.root / release.filename).read_bytes(), image)
        self.assertEqual(module.read_bytes(), b"keep this separate file")
        self.assertEqual((backup / "files/SCOPE.MOD").read_bytes(), module.read_bytes())

    def test_no_overwrite_when_another_file_appears_at_publish(self):
        _, saved = self.copy()
        final = self.root / CURRENT.filename
        original = update.rename

        def collided(source, target):
            if target == final:
                target.write_bytes(b"arrived late")
            original(source, target)

        with patch.object(update, "rename", side_effect=collided), self.assertRaises(ValueError):
            self.stage(saved)
        self.assertEqual(final.read_bytes(), b"arrived late")
        self.assertEqual(next(self.root.glob("*.tmp")).read_bytes(), IMAGE)

    def test_late_file_aborts_before_writing(self):
        _, saved = self.copy()
        (self.root / "T4RUN0.CFG").write_bytes(b"added later")
        with self.assertRaisesRegex(ValueError, "после копирования"):
            self.stage(saved)
        self.assertEqual(update.iso_names(self.root), [])

    def test_change_with_identical_fat_size_and_time_aborts_publication(self):
        previous = self.root / "DPOS350P_Plus_T7.iso"
        previous.write_bytes(PREVIOUS)
        write_new = update.write_new
        for late in (False, True):
            for name in ("scope.mod", "T4ZERO0.CAL", "T4RUN0.CFG", update.INDEXES[0]):
                with self.subTest(late=late, name=name):
                    path = self.root / name
                    path.write_bytes(b"before")
                    meta = path.stat()
                    folder, saved = self.copy()

                    def modify():
                        path.write_bytes(b"after!")
                        os.utime(path, ns=(meta.st_atime_ns, meta.st_mtime_ns))
                        self.assertEqual(path.stat().st_mtime_ns, meta.st_mtime_ns)

                    def during_write(tmp, data):
                        write_new(tmp, data)
                        modify()

                    if not late:
                        modify()
                    with patch.object(update, "write_new", side_effect=during_write) as write, \
                            self.assertRaisesRegex(ValueError, "после копирования"):
                        self.stage(saved)
                    self.assertEqual(write.call_count, int(late))
                    self.assertEqual(update.iso_names(self.root), [previous.name])
                    self.assertEqual((folder / "files" / name).read_bytes(), b"before")
                    self.assertEqual(path.read_bytes(), b"after!")
                    self.assertFalse(list(self.root.glob("*.bak")))

    def test_new_file_during_temp_write_preserves_old_iso(self):
        previous = self.root / "DPOS350P_Plus_T7.iso"
        previous.write_bytes(PREVIOUS)
        _, saved = self.copy()

        def late_file(tmp, data):
            tmp.write_bytes(data)
            (self.root / "SCOPE.MOD").write_bytes(b"new")

        with patch.object(update, "write_new", side_effect=late_file), \
                self.assertRaisesRegex(ValueError, "после копирования"):
            self.stage(saved)
        self.assertEqual(update.iso_names(self.root), [previous.name])
        self.assertEqual((self.root / "SCOPE.MOD").read_bytes(), b"new")

    def test_corrupted_temp_and_mid_copy_change(self):
        _, saved = self.copy()

        def faulty_write(path, data):
            path.write_bytes(data[:-512])

        with patch.object(update, "write_new", side_effect=faulty_write):
            with self.assertRaises(ValueError):
                self.stage(saved)
        self.assertEqual(update.iso_names(self.root), [])
        original = update.verify_files

        def change_after_copy(folder, saved, *, source=False):
            if source:
                # FAT can round the mtime of two updates to the same value.
                file = self.root / "T4ZERO0.CAL"
                s = file.stat()
                file.write_bytes(b"important"[:-1] + b"!")
                os.utime(file, ns=(s.st_atime_ns, s.st_mtime_ns))
                self.assertEqual(update.inventory(self.root)["T4ZERO0.CAL"], (s.st_size, s.st_mtime_ns))
            return original(folder, saved, source=source)

        with patch.object(update, "verify_files", side_effect=change_after_copy):
            with self.assertRaisesRegex(ValueError, "изменились"):
                self.copy()
        self.assertEqual(len(list(self.local.glob("*/manifest.pending"))), 1)

    def test_io_failure_before_and_after_rename(self):
        _, saved = self.copy()
        with patch.object(update, "write_new", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.stage(saved)
        self.assertEqual(update.iso_names(self.root), [])
        with patch.object(update, "image_bytes", side_effect=[IMAGE, ValueError("bad readback")]):
            with self.assertRaises(ValueError):
                self.stage(saved)
        self.assertEqual(update.iso_names(self.root), [])
        self.assertEqual(len(list(self.root.glob("*.tmp"))), 1)

    def test_real_cli_with_fake_windows_volume(self):
        record = self.local.with_suffix(".json")
        record.write_text(json.dumps(properties()))
        volume = Mock(letter="Z", filesystem="FAT32", guid=str(self.root))
        args = CLI["parse"](["stage", "t10", "--port-record", str(record)])
        with patch.object(windows, "inventory", return_value={}), \
             patch.object(windows, "find_volume", return_value=volume) as find, \
             patch.object(update, "LOCAL", self.local):
            find.side_effect = [volume, Mock()]
            with self.assertRaises(OSError):
                CLI["run"](args)
            volume.eject.assert_not_called()
            self.assertEqual(update.iso_names(self.root), [])
            find.side_effect = None
            CLI["run"](args)
            volume.eject.assert_called_once()
            self.assertEqual((self.root / CURRENT.filename).read_bytes(), IMAGE)

    def pair_variant(self):
        target = Path(tempfile.mkdtemp(dir=self.root.parent)) / "card"
        shutil.copytree(self.root, target)
        return patch.object(self, "root", target)

    def stage_pair(self, snapshot, example=None):
        folder, saved = snapshot
        update.stage(self.root, CURRENT, IMAGE, saved, self.check,
                     module=example or update.load_example("ripple"), backup_folder=folder)

    def test_examples_fixed_allowlist_and_offline_check(self):
        names = ("gain", "glitch", "pair", "power", "pwm", "ripple", "stability")
        self.assertEqual(update.EXAMPLES, names)
        with patch.object(windows, "inventory", side_effect=AssertionError("USB")):
            for name in names:
                example = update.load_example(name)
                compiled = scope_module.compile_module(scope_module.read_source(ROOT / "modules" / (name + ".json")))
                self.assertEqual(example.data, compiled)
                self.assertEqual(len(example.data), 612)
                CLI["run"](CLI["parse"](["check", "t10", "--module", name]))
            for tokens in ("stage stock --module gain", "stage t10c --module gain", "stage t10b --module gain", "stage t10a --module gain", "stage t10initial --module ripple",
                           "stage t10 --module pwm --module gain", "check t9 --module gain",
                           "stage t10 --module ../gain", "backup --module gain", "stage t10 --module frames"):
                with self.subTest(tokens=tokens), contextlib.redirect_stderr(io.StringIO()), \
                        self.assertRaises(SystemExit):
                    CLI["parse"](tokens.split())
        for key in ("frames", "gain.json", "../ripple", "custom", "SCOPE.MOD"):
            with self.assertRaises(ValueError):
                update.load_example(key)

    def test_example_must_match_json_and_decoder_even_if_another_valid_file(self):
        release = dataclasses.replace(CURRENT, folder=self.root.parent / "package")
        module = release.folder / "modules/RIPPLE.MOD"
        module.parent.mkdir(parents=True)
        other = update.load_example("pwm").data
        with patch.dict(update.RELEASES, t10=release):
            for bad, reason in ((other[:-1], "612"), (other + b"x", "612"),
                                (other[:-1] + bytes([other[-1] ^ 1]), "CRC32"), (other, "JSON")):
                module.write_bytes(bad)
                with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                    update.load_example("ripple")

    def test_stage_pair_via_virtual_cli_checks_backup_first_and_publishes_iso_last(self):
        record = self.local.with_suffix(".json")
        record.write_text(json.dumps(properties()))
        volume = Mock(letter="Z", filesystem="FAT32", guid=str(self.root))
        args = CLI["parse"](["stage", "t10", "--module", "ripple", "--port-record", str(record)])
        writes = []
        create, rename = update.write_new, update.rename

        def write(path, data):
            if path.parent == self.root:
                folder, = self.local.iterdir()
                saved = update.verify_backup(folder)
                self.assertNotIn("SCOPE.MOD", saved)
                self.assertNotIn(CURRENT.filename, saved)
                writes.append(path.name)
            create(path, data)

        def publish(src, dest):
            if dest.parent == self.root:
                writes.append(dest.name)
            rename(src, dest)

        with patch.object(windows, "inventory", return_value={}), \
                patch.object(windows, "find_volume", return_value=volume), \
                patch.object(update, "LOCAL", self.local), patch.object(update, "write_new", write), \
                patch.object(update, "rename", publish):
            CLI["run"](args)
            volume.eject.assert_called_once()
            self.assertEqual(writes, ["T10MOD.tmp", "T10ISO.tmp", "SCOPE.MOD", CURRENT.filename])
            self.assertEqual((self.root / "SCOPE.MOD").read_bytes(), update.load_example("ripple").data)
            self.assertEqual((self.root / CURRENT.filename).read_bytes(), IMAGE)
            self.assertEqual((self.root / "T4ZERO0.CAL").read_bytes(), b"important")
            with self.assertRaisesRegex(ValueError, "SCOPE.MOD"):
                CLI["run"](args)
            volume.eject.assert_called_once()
            self.assertEqual(len(writes), 4)

    def test_stage_pair_existing_module_or_incomplete_temps_refused_before_any_write(self):
        for name in ("scope.mod", "ScOpE.MoD", "T10MOD.TMP", "t10iso.tmp"):
            with self.subTest(name=name), self.pair_variant():
                (self.root / name).write_bytes(b"untouched")
                snapshot = self.copy()
                before = update.inventory(self.root)
                with patch.object(update, "write_new") as create, self.assertRaisesRegex(ValueError, "MOD|ISO"):
                    self.stage_pair(snapshot)
                create.assert_not_called()
                self.assertEqual(update.inventory(self.root), before)
                self.assertEqual((snapshot[0] / "files" / name).read_bytes(), b"untouched")

    def test_stage_pair_prior_images_are_preserved(self):
        for old in (PREVIOUS, IMAGE):
            with self.subTest(current=old == IMAGE), self.pair_variant():
                path = self.root / CURRENT.filename
                path.write_bytes(old)
                stamp = path.stat().st_mtime_ns
                snapshot = self.copy()
                self.stage_pair(snapshot, update.load_example("pair"))
                self.assertEqual((snapshot[0] / "files" / path.name).read_bytes(), old)
                self.assertEqual(path.read_bytes(), IMAGE)
                self.assertEqual((self.root / "SCOPE.MOD").read_bytes(), update.load_example("pair").data)
                self.assertFalse(list(self.root.glob("*.tmp")))
                previous = list(self.root.glob("*.bak"))
                if old == IMAGE:
                    self.assertFalse(previous)
                    self.assertEqual(path.stat().st_mtime_ns, stamp)
                else:
                    self.assertEqual(len(previous), 1)
                    self.assertEqual(previous[0].read_bytes(), old)

    def test_stage_pair_needs_complete_verified_backup_and_free_space(self):
        folder, saved = snapshot = self.copy()
        module = update.load_example("ripple")
        with patch.object(update, "write_new") as create:
            with self.assertRaisesRegex(ValueError, "копия"):
                update.stage(self.root, CURRENT, IMAGE, saved, self.check, module=module)
            with patch.object(update.shutil, "disk_usage", return_value=Mock(free=len(IMAGE) + 611)), \
                    self.assertRaisesRegex(ValueError, "места"):
                self.stage_pair(snapshot, module)
            (folder / "files/T4ZERO0.CAL").write_bytes(b"corrupted")
            with self.assertRaisesRegex(ValueError, "копии"):
                self.stage_pair(snapshot, module)
            create.assert_not_called()

    def test_stage_pair_detects_late_source_and_same_timestamp_user_changes(self):
        for source in (False, True):
            with self.subTest(source=source), self.pair_variant():
                project = self.root.parent / "project"
                (project / "modules").mkdir(parents=True)
                spec = project / "modules/ripple.json"
                shutil.copyfile(ROOT / "modules/ripple.json", spec)
                old = self.root / CURRENT.filename
                old.write_bytes(PREVIOUS)
                snapshot = self.copy()
                create = update.write_new
                path = spec if source else self.root / "Screenshots/Тест.bmp"

                def modify(tmp, payload):
                    create(tmp, payload)
                    if tmp.name == "T10ISO.tmp":
                        stamp = path.stat()
                        raw = path.read_bytes()
                        path.write_bytes(raw.replace(b"  ", b"\t ", 1) if source else b"changed")
                        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

                with patch.object(update, "ROOT", project), patch.object(update, "write_new", modify), \
                        self.assertRaisesRegex(ValueError, "изменил"):
                    self.stage_pair(snapshot)
                self.assertEqual(old.read_bytes(), PREVIOUS)
                self.assertFalse((self.root / "SCOPE.MOD").exists())
                self.assertFalse(list(self.root.glob("*.bak")))

    def test_stage_pair_write_failure_or_invalid_temp_is_inert_and_preserved(self):
        for name in update.PAIR_TEMPS:
            for failure in (False, True):
                with self.subTest(name=name, failure=failure), self.pair_variant():
                    snapshot = self.copy()
                    create = update.write_new

                    def truncate(path, data):
                        create(path, data[:31] if path.name == name else data)
                        if path.name == name and failure:
                            raise OSError("disk full")

                    with patch.object(update, "write_new", truncate), \
                            self.assertRaises(OSError if failure else ValueError):
                        self.stage_pair(snapshot)
                    self.assertFalse(update.iso_names(self.root))
                    self.assertFalse((self.root / "SCOPE.MOD").exists())
                    self.assertEqual((self.root / name).stat().st_size, 31)
                    with self.assertRaisesRegex(ValueError, "временный"):
                        self.stage_pair(self.copy())

    def test_stage_pair_never_overwrites_a_late_module_or_iso(self):
        for name in ("SCOPE.MOD", CURRENT.filename):
            with self.subTest(name=name), self.pair_variant():
                snapshot = self.copy()
                rename = update.rename

                def collide(src, dest):
                    if dest.name == name:
                        dest.write_bytes(b"belongs to someone else")
                    rename(src, dest)

                with patch.object(update, "rename", collide), self.assertRaisesRegex(ValueError, "занято"):
                    self.stage_pair(snapshot)
                self.assertEqual((self.root / name).read_bytes(), b"belongs to someone else")
                self.assertEqual((self.root / "T10MOD.tmp").read_bytes(), update.load_example("ripple").data)
                self.assertEqual((self.root / "T10ISO.tmp").read_bytes(), IMAGE)
                other = CURRENT.filename if name == "SCOPE.MOD" else "SCOPE.MOD"
                self.assertFalse((self.root / other).exists())

    def test_stage_pair_interrupted_after_either_rename_rolls_back_only_owned_names(self):
        for name in ("SCOPE.MOD", CURRENT.filename):
            with self.subTest(name=name), self.pair_variant():
                (self.root / CURRENT.filename).write_bytes(PREVIOUS)
                snapshot = self.copy()
                rename = update.rename

                def interrupt(src, dest):
                    rename(src, dest)
                    if dest.name == name:
                        raise KeyboardInterrupt

                with patch.object(update, "rename", interrupt), self.assertRaises(KeyboardInterrupt):
                    self.stage_pair(snapshot)
                self.assertFalse(update.iso_names(self.root))
                self.assertFalse((self.root / "SCOPE.MOD").exists())
                self.assertEqual((self.root / "T10MOD.tmp").read_bytes(), update.load_example("ripple").data)
                self.assertEqual((self.root / "T10ISO.tmp").read_bytes(), IMAGE)
                self.assertEqual(next(self.root.glob("*.bak")).read_bytes(), PREVIOUS)

    def test_stage_pair_cli_never_touches_a_disconnected_volume_or_ejects_after_failure(self):
        record = self.local.with_suffix(".json")
        record.write_text(json.dumps(properties()))
        volume = Mock(letter="Z", filesystem="FAT32", guid=str(self.root))
        args = CLI["parse"](["stage", "t10", "--module", "pwm", "--port-record", str(record)])
        rename = update.rename
        published = []

        def disconnect(src, dest):
            if dest.parent == self.root:
                published.append(dest.name)
            rename(src, dest)
            if dest.name == "SCOPE.MOD":
                volume.check.side_effect = OSError("device removed")

        with patch.object(windows, "inventory", return_value={}), \
                patch.object(windows, "find_volume", return_value=volume), \
                patch.object(update, "LOCAL", self.local), patch.object(update, "rename", disconnect), \
                self.assertRaisesRegex(OSError, "device removed"):
            CLI["run"](args)
        volume.eject.assert_not_called()
        self.assertEqual(published, ["SCOPE.MOD"])
        self.assertFalse(update.iso_names(self.root))
        self.assertEqual((self.root / "T10ISO.tmp").read_bytes(), IMAGE)
        self.assertEqual((self.root / "SCOPE.MOD").read_bytes(), update.load_example("pwm").data)
        folder, = self.local.iterdir()
        self.assertEqual(update.verify_backup(folder)["T4ZERO0.CAL"]["size"], 9)

    def test_stage_pair_corrupt_file_after_rename_is_retained_and_deactivated(self):
        for name in ("SCOPE.MOD", CURRENT.filename):
            with self.subTest(name=name), self.pair_variant():
                snapshot = self.copy()
                rename = update.rename

                def broken(src, dest):
                    rename(src, dest)
                    if dest.name == name:
                        with dest.open("r+b") as out:
                            out.write(b"!")

                with patch.object(update, "rename", broken), self.assertRaises(ValueError):
                    self.stage_pair(snapshot)
                self.assertFalse(update.iso_names(self.root))
                self.assertFalse((self.root / "SCOPE.MOD").exists())
                bad = "T10MOD.tmp" if name == "SCOPE.MOD" else "T10ISO.tmp"
                self.assertEqual((self.root / bad).read_bytes()[:1], b"!")

    def test_stage_pair_rechecks_user_data_after_publication_before_success(self):
        snapshot = self.copy()
        path = self.root / "Screenshots/Тест.bmp"
        stamp = path.stat()
        rename = update.rename

        def change(src, dest):
            rename(src, dest)
            if dest.name == CURRENT.filename:
                path.write_bytes(b"changed")
                os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

        with patch.object(update, "rename", change), self.assertRaisesRegex(ValueError, "изменил"):
            self.stage_pair(snapshot)
        self.assertFalse(update.iso_names(self.root))
        self.assertFalse((self.root / "SCOPE.MOD").exists())
        self.assertEqual(path.read_bytes(), b"changed")
        self.assertEqual((snapshot[0] / "files/Screenshots/Тест.bmp").read_bytes(), b"fixture")
        self.assertEqual((self.root / "T10ISO.tmp").read_bytes(), IMAGE)
        self.assertEqual((self.root / "T10MOD.tmp").read_bytes(), update.load_example("ripple").data)

    def test_status_distinguishes_staged_file_from_running_version(self):
        record = self.local.with_suffix(".json")
        record.write_text(json.dumps(properties()))
        volume = Mock(letter="Z", filesystem="FAT32", guid=str(self.root))
        args = CLI["parse"](["status", "--port-record", str(record)])
        (self.root / "wrong.name.iso").write_bytes(IMAGE)
        out = io.StringIO()
        with patch.object(windows, "inventory", return_value={"mirrors": []}), \
                patch.object(windows, "find_volume", return_value=volume), contextlib.redirect_stdout(out):
            CLI["run"](args)
        self.assertIn("FDPOS_0.2.7_Plus_T10d", out.getvalue())
        self.assertIn("Установленную версию", out.getvalue())
        self.assertIn("сканер пропускает", out.getvalue())
        volume.eject.assert_not_called()

    def test_status_short_fat_name_and_boot_module(self):
        record = self.local.with_suffix(".json")
        record.write_text(json.dumps(properties()))
        volume = Mock(letter="Z", filesystem="FAT32", guid=str(self.root))
        args = CLI["parse"](["status", "--port-record", str(record)])
        module = scope_module.compile_module(scope_module.read_source(ROOT / "modules/gain.json"))
        for filename, data, message in (("test.ISO", module, scope_module.decode(module)["name"]),
                                        ("TEST01.iso", module[:-1], "612")):
            with self.subTest(filename=filename):
                (self.root / filename).write_bytes(IMAGE)
                (self.root / "scope.mod").write_bytes(data)
                out = io.StringIO()
                with patch.object(windows, "inventory", return_value={"mirrors": []}), \
                        patch.object(windows, "find_volume", return_value=volume), contextlib.redirect_stdout(out):
                    CLI["run"](args)
                self.assertIn("короткого имени FAT", out.getvalue())
                self.assertIn("SCOPE.MOD", out.getvalue())
                self.assertIn(message, out.getvalue())
                self.assertNotIn("сканер пропускает", out.getvalue())
                (self.root / filename).rename(self.root / (filename + ".old"))
        volume.eject.assert_not_called()


if __name__ == "__main__":
    unittest.main()
