"""Discover a DPOS350P in Windows without accepting an arbitrary drive letter."""

import ctypes
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


# The disk VID/PID is shared by other devices. The mirror product, physical
# port, disk's USB parent, SCSI INQUIRY data and volume must all agree.
MIRROR = r"USB\VID_1209&PID_0001"
MASS = r"USB\VID_0483&PID_5720"
DISK = r"USBSTOR\DISK&VEN_XTQKJ&PROD_V3S_DISK&REV_1.0"
PROFILE = "DPOS350P Screen Snapshot"
# Some DPOS350P descriptors include three UTF-16 units from the following
# string (0x031e, V, 3). Match that exact observed spelling, never a prefix.
DISK_PRODUCTS = ("V3S USB Devices", "V3S USB Devices\u031eV3")

# Query only PnP and storage metadata. No PowerShell input comes from a file
# name, a volume label or an argument. Keep the PnP -> disk -> volume chain.
QUERY = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
function Read-ScopeUsbProperties([string] $instance) {
    Get-PnpDeviceProperty -InstanceId $instance -KeyName DEVPKEY_Device_LocationPaths,
        DEVPKEY_Device_BusReportedDeviceDesc,DEVPKEY_Device_HardwareIds |
        Select-Object -Property KeyName,Data
}
$mirrors = @(foreach ($m in Get-PnpDevice -PresentOnly) {
    if ($m.InstanceId -like 'USB\VID_1209&PID_0001\*') {
        @{properties = @(Read-ScopeUsbProperties $m.InstanceId)}
    }
})
$disks = @(foreach ($d in Get-CimInstance -ClassName Win32_DiskDrive -Filter "InterfaceType='USB'") {
    if ($d.PNPDeviceID -notlike 'USBSTOR\Disk&Ven_XTQKJ&Prod_V3S_Disk&Rev_1.0\*') { continue }
    $parent = (Get-PnpDeviceProperty -InstanceId $d.PNPDeviceID -KeyName DEVPKEY_Device_Parent).Data
    if ($parent -notlike 'USB\VID_0483&PID_5720\*') { continue }
    $disk = Get-Disk -Number $d.Index
    $partitions = @(Get-Partition -DiskNumber $disk.Number)
    foreach ($p in $partitions) {
        if (!$p.DriveLetter) { continue }
        $v = Get-Volume -Partition $p
        @{
            parent = $parent
            properties = @(Read-ScopeUsbProperties $parent)
            instance = $d.PNPDeviceID
            lun = $d.SCSILogicalUnit
            letter = [string]$v.DriveLetter
            guid = $v.Path
            filesystem = [string]$v.FileSystem
            usable = ($disk.BusType -eq 'USB' -and !$disk.IsBoot -and !$disk.IsSystem -and
                      !$disk.IsReadOnly -and !$disk.IsOffline -and $partitions.Count -eq 1 -and
                      !$p.IsReadOnly -and !$p.IsOffline -and $v.DriveLetter -eq $p.DriveLetter -and
                      $v.HealthStatus -eq 'Healthy')
        }
    }
})
ConvertTo-Json -InputObject @{mirrors=$mirrors; disks=$disks} -Depth 7 -Compress
"""


def inventory():
    if os.name != "nt":
        raise ValueError("Для доступа к прибору нужна Windows 10 или 11.")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-Command", QUERY],
        capture_output=True, timeout=60, encoding="utf-8-sig", errors="replace"
    )
    if result.returncode:
        raise OSError("Ошибка чтения сведений о диске в Windows. " + result.stderr.strip())
    return json.loads(result.stdout)


def ports(properties, vid=MIRROR, product=PROFILE):
    try:
        props = {p["KeyName"]: p["Data"] for p in properties}
        ids = props["DEVPKEY_Device_HardwareIds"]
        paths = props["DEVPKEY_Device_LocationPaths"]
        if (props["DEVPKEY_Device_BusReportedDeviceDesc"] == product
                and isinstance(ids, list) and vid in (i.upper() for i in ids)
                and isinstance(paths, list)):
            return {p.upper() for p in paths if "#USB(" in p.upper()}
    except (AttributeError, KeyError, TypeError):
        pass
    return set()


def mirror(data):
    found = [m["properties"] for m in data["mirrors"] if ports(m["properties"])]
    if len(found) != 1:
        raise ValueError("Нужен один DPOS350P в режиме Screen Mirroring and Control.")
    return found[0]


@dataclass(frozen=True)
class Volume:
    letter: str
    guid: str
    parent: str
    instance: str
    filesystem: str

    def check(self):
        """A swapped or vanished drive must never redirect an update."""
        if volume_name(self.letter).casefold() != self.guid.casefold():
            raise OSError("Том DPOS350P изменился. Операция прервана.")

    def eject(self):
        self.check()
        request_eject(self.parent)


def find_volume(data, record):
    paths = ports(record)
    if not paths:
        raise ValueError("Нет подтверждённого USB-порта DPOS350P. Выполните pair в режиме трансляции.")
    found = []
    for disk in data["disks"]:
        locations = set().union(*(ports(disk["properties"], MASS, product) for product in DISK_PRODUCTS))
        if not paths.intersection(locations):
            continue
        d = Volume(disk["letter"], disk["guid"], disk["parent"], disk["instance"], disk["filesystem"])
        if (not d.parent.upper().startswith(MASS + "\\")
                or not d.instance.upper().startswith(DISK + "\\")
                or disk["lun"] != 0 or disk["usable"] is not True
                or not re.fullmatch("[A-Z]", d.letter)
                or not re.fullmatch(r"\\\\\?\\Volume\{[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\}\\",
                                    d.guid, re.I)
                or d.filesystem.upper() not in ("FAT", "FAT32", "EXFAT")):
            raise ValueError("Не удалось однозначно определить исправный FAT-том DPOS350P.")
        found.append(d)
    if len(found) != 1:
        raise ValueError("Нужен один диск DPOS350P в режиме File Sharing на том же USB-порту.")
    return found[0]


def volume_name(letter):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    get_name = kernel.GetVolumeNameForVolumeMountPointW
    get_name.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_ulong]
    name = ctypes.create_unicode_buffer(64)
    if not get_name(letter + ":\\", name, len(name)):
        raise ctypes.WinError(ctypes.get_last_error())
    return name.value


def request_eject(parent):
    """Ask the Windows PnP manager. Never force a dismount on a veto."""
    cfg = ctypes.WinDLL("cfgmgr32")
    word, string = ctypes.c_ulong, ctypes.c_wchar_p
    locate = cfg.CM_Locate_DevNodeW
    locate.argtypes = [ctypes.POINTER(word), string, word]
    eject = cfg.CM_Request_Device_EjectW
    eject.argtypes = [word, ctypes.POINTER(word), string, word, word]
    node, veto, detail = word(), word(), ctypes.create_unicode_buffer(260)
    rc = locate(ctypes.byref(node), parent, 0)
    if not rc:
        rc = eject(node, ctypes.byref(veto), detail, len(detail), 0)
    if rc:
        raise OSError(f"Windows не подтвердила извлечение (CM={rc}, veto={veto.value}). "
                      "Закройте окна диска и безопасно извлеките его через панель задач.")
