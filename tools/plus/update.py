"""Verified file-level backup and staging for the DPOS350P's stock SD updater."""

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from plus import scope_module
from plus.pack import PLUS_SHA, footer, sha
from plus.paths import BUILD, ROOT

LOCAL = ROOT / "local/dpos350p"
PORT_RECORD = LOCAL / "port.json"
IMAGE_SIZE = 948310
VERSION = 0x51020 + 0x80AA0
INDEXES = ("Screenshots/number_table.sys", "Waveform/number_table.sys", "Captures/num_table.sys")
SYSTEM_DIRS = {"system volume information", "$recycle.bin"}
# Separate optional card files, never embedded in the application.
MODULE_FILES = {
    "gain": "GAIN.MOD", "glitch": "GLITCH.MOD", "pair": "PAIR.MOD", "power": "POWER.MOD",
    "pwm": "PWM.MOD", "ripple": "RIPPLE.MOD", "stability": "STABLE.MOD",
}
EXAMPLES = tuple(MODULE_FILES)
MODULE_FILE = "SCOPE.MOD"
PAIR_TEMPS = ("T10MOD.tmp", "T10ISO.tmp")
RESERVED = re.compile(r"(?:CON|AUX|NUL|PRN|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])", re.I)


@dataclass(frozen=True)
class Release:
    filename: str
    digest: str
    tag: bytes | None
    folder: Path

    @property
    def version(self):
        return self.tag.rstrip(b"\0").decode("ascii") if self.tag else "FNIRSI 20250619"


RELEASES = {
    "t10": Release(
        "DPOS350P_Plus_T10.iso", PLUS_SHA, b"FDPOS_0.2.7_Plus_T10d\0", ROOT / "testing/plus-t10"
    ),
    # Explicit, locally built bench image. Never substitute the published T10d.
    "t10e": Release(
        "DPOS350P_Plus_T10.iso", "a8711291136295e15a6742f538b693b16a693123717196c17fcc0b18efb2d7da",
        b"FDPOS_0.2.7_Plus_T10e\0", ROOT / "build/plus-t10e"
    ),
    # Metadata also identifies a previous ISO on a card. Old releases are
    # not distributed. Optional rollback files must match these digests.
    "t10c": Release(
        "DPOS350P_Plus_T10.iso", "5f64d746bfc7640745151e4b62b074ef1a32afa2c11580b7529655a64236936d",
        b"FDPOS_0.2.7_Plus_T10c\0", ROOT / "local/plus/rollback/t10c"
    ),
    "t10b": Release(
        "DPOS350P_Plus_T10.iso", "8965645e231863b0a43e11cc283f15f453e104a009a72cf4011b85a4f1db1149",
        b"FDPOS_0.2.7_Plus_T10b\0", ROOT / "local/plus/rollback/t10b"
    ),
    "t10a": Release(
        "DPOS350P_Plus_T10.iso", "896a787e0749924e30058fc3f309c7f8b30603550ed33d5f1f44ac42c45da672",
        b"FDPOS_0.2.7_Plus_T10a\0", ROOT / "local/plus/rollback/t10a"
    ),
    "t10initial": Release(
        "DPOS350P_Plus_T10.iso", "58ad4ac0ca70dfd5af2e6fa900b591b9b03a809cee05a0d05cb996353cf35e77",
        b"FDPOS_0.2.7_Plus_T10\0", ROOT / "local/plus/rollback"
    ),
    "t9": Release(
        "DPOS350P_Plus_T9.iso", "dd85fb4b7bb24aafaaedf3ccdd090955c9784ca4220a4e98fb5628623b52f15d", b"FDPOS_0.2.7_Plus_T9d\0", ROOT / "local/plus/rollback"
    ),
    "t8d": Release(
        "DPOS350P_Plus_T8.iso",
        "f21ecb09231d5dcab545aed9b212d7248a8ee7cd1d73138b70fae59cc54a7de9",
        b"FDPOS_0.2.7_Plus_T8d\0", ROOT / "local/plus/rollback"
    ),
    "stock": Release(
        "DPOS350P-FNIRSI-2025619.iso",
        "6635ddd661fa6aa6a36672c1428e74d0f78913a24fd5a425cebedff0acefd58c",
        None, ROOT / "local/stock"
    ),
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def component(name):
    """Names copied from FAT must address exactly one file on Windows."""
    require(name and not re.search(r'[\\/:*?"<>|\x00-\x1f]', name)
            and not name.endswith((" ", "."))
            and not RESERVED.fullmatch(name.partition(".")[0].rstrip(" ")),
            f"Непереносимое имя: {name!r}")


def ordinary(path, *, directory=False, info=None):
    if info is None:
        info = path.lstat()
    require(not stat.S_ISLNK(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            f"Обнаружена ссылка: {path}")
    if directory:
        require(stat.S_ISDIR(info.st_mode), f"Ожидался каталог: {path}")
    else:
        require(stat.S_ISREG(info.st_mode) and info.st_nlink <= 1,
                f"Особый файл или жёсткая ссылка: {path}")
    return info


def directory_path(path, *, create=False):
    """Allow explicit backup locations on other drives, but never traverse a link."""
    path = path.absolute()
    here = Path(path.anchor)
    for part in path.parts[1:]:
        if part != "..":
            component(part)
        here /= part
        if create and not os.path.lexists(here):
            here.mkdir()
        ordinary(here, directory=True)


def unique_keys(items):
    result = {}
    for name, value in items:
        require(name not in result, f"Повторяющийся ключ в JSON: {name!r}")
        result[name] = value
    return result


def read_json(path):
    directory_path(path.parent)
    component(path.name)
    ordinary(path)
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)


def validate_image(data, path, release):
    require(len(data) == IMAGE_SIZE and data.startswith(b"DPOS350P\0"), f"Не тот образ DPOS350P: {path}")
    exe_length = int.from_bytes(data[0x51010:0x51014], "little")
    require(data[0x51004:0x5100C] == b"eGON.EXE" and 36 <= exe_length <= len(data) - 0x51000 - 36,
            f"Неверное приложение eGON.EXE: {path}")
    require(data[-36:] == footer(data), f"Ошибка контрольных сумм ISO: {path}")
    if release:
        # A long FAT name preserves the extension on stock / pre-T10 readers.
        require(re.fullmatch(r"[a-zA-Z0-9_-]{9,251}\.iso", release.filename), "Неверное имя ISO.")
        if release.tag:
            require(data[VERSION:VERSION + len(release.tag)] == release.tag, f"Другая версия: {path}")
        require(sha(data) == release.digest, f"Не совпадает SHA-256: {path}")


def image_bytes(path, release=None):
    ordinary(path)
    with path.open("rb") as f:
        data = f.read(IMAGE_SIZE + 1)
    validate_image(data, path, release)
    return data


def image_path(name):
    release = RELEASES[name]
    path = release.folder / release.filename
    if name in ("t9", "t10") and not os.path.lexists(path):
        path = BUILD / release.filename
    directory_path(path.parent)
    return path


def load_image(name):
    release = RELEASES[name]
    path = image_path(name)
    data = image_bytes(path, release)
    print(f"Локальный образ · {release.version}\n{path}\nSHA-256 {release.digest} · {len(data)} B",
          flush=True)
    return release, data


@dataclass(frozen=True)
class Example:
    key: str
    data: bytes
    source_sha: str


def module_bytes(path, expected):
    ordinary(path)
    with path.open("rb") as f:
        data = f.read(scope_module.SIZE + 1)
    scope_module.decode(data)
    require(data == expected, f"SCOPE.MOD не совпадает с программой из JSON: {path}")
    return data


def load_example(key):
    """Only bundled, independently recompiled examples. Never accept a path."""
    require(key in EXAMPLES, "Выберите штатный пример SCOPE.MOD для T10d.")
    source = ROOT / "modules" / (key + ".json")
    module = RELEASES["t10"].folder / "modules" / MODULE_FILES[key]
    directory_path(source.parent)
    directory_path(module.parent)
    require(ordinary(source).st_size <= scope_module.MAX_SOURCE, "Исходник превышает 16 КиБ.")
    digest = file_hash(source)
    compiled = scope_module.compile_module(scope_module.read_source(source))
    require(file_hash(source) == digest, f"Во время компиляции изменился {source}")
    return Example(key, module_bytes(module, compiled), digest)


def write_new(path, data):
    with path.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def tree(root, *, source=True):
    """Include hidden CAL, CFG, SYS and nested user data. Never follow links."""
    entries = {}

    def visit(folder):
        names = set()
        for item in folder.iterdir():
            component(item.name)
            relative = item.relative_to(root).as_posix()
            key = item.name.casefold()
            require(key not in names, f"Имена различаются только регистром: {relative}")
            names.add(key)
            s = item.lstat()
            if stat.S_ISDIR(s.st_mode):
                ordinary(item, directory=True, info=s)
                if source and folder == root and key in SYSTEM_DIRS:
                    continue
                entries[relative] = None
                visit(item)
            else:
                ordinary(item, info=s)
                entries[relative] = (s.st_size, s.st_mtime_ns)

    ordinary(root, directory=True)
    visit(root)
    return entries


def inventory(root, *, source=True):
    # Check only the known layout before enumerating an unfamiliar card.
    ordinary(root, directory=True)
    for name in INDEXES:
        try:
            ordinary((root / name).parent, directory=True)
            ordinary(root / name)
            break
        except FileNotFoundError:
            continue
    else:
        raise ValueError("Не найдены служебные таблицы DPOS350P. Запись запрещена.")
    return tree(root, source=source)


def file_hash(path, output=None):
    hasher = hashlib.sha256()
    ordinary(path)
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            hasher.update(block)
            if output is not None:
                output.write(block)
    return hasher.hexdigest()


def manifest_entries(path):
    saved = read_json(path)
    require(isinstance(saved, dict) and saved.get("model") == "DPOS350P"
            and type(saved.get("format")) is int and saved["format"] == 1
            and isinstance(saved.get("entries"), dict), "Неверный манифест.")
    for name, record in saved["entries"].items():
        for part in name.split("/"):
            component(part)
        if record is not None:
            require(isinstance(record, dict) and type(record.get("size")) is int and record["size"] >= 0
                    and type(record.get("mtime_ns")) is int and isinstance(record.get("sha256"), str)
                    and re.fullmatch(r"[a-f0-9]{64}", record["sha256"]),
                    f"Неверная запись в манифесте: {name}")
    return saved["entries"]


def verify_files(root, saved, *, source=False):
    entries = inventory(root, source=source)
    require(saved.keys() == entries.keys(), "Изменился состав исходных данных или резервной копии.")
    for path, meta in entries.items():
        # Always open the enumerated path, never a path supplied by the manifest.
        record = saved[path]
        if meta is None:
            require(record is None, f"Отсутствует файл: {path}")
            continue
        if not source:
            directory_path((root / path).parent)
        require(record is not None and meta[0] == record["size"]
                and (not source or meta[1] == record["mtime_ns"])
                and file_hash(root / path) == record["sha256"],
                f"Данные изменились во время копирования: {path}" if source
                else f"Ошибка проверки копии: {path}")
    require(inventory(root, source=source) == entries, "Файлы изменились во время проверки.")


def verify_backup(folder):
    directory_path(folder)
    require(not os.path.lexists(folder / "manifest.pending"),
            "Копия не завершена. Создайте новую копию.")
    try:
        saved = manifest_entries(folder / "manifest.json")
    except FileNotFoundError as e:
        raise ValueError("Нет manifest.json. Проверьте путь или создайте новую копию.") from e
    verify_files(folder / "files", saved)
    require(manifest_entries(folder / "manifest.json") == saved, "Манифест изменился во время проверки.")
    return saved


def backup(root, local, check):
    check()
    require(not local.resolve().is_relative_to(root.resolve()), "Копия должна храниться вне прибора.")
    entries = inventory(root)
    directory_path(local, create=True)
    size = sum(meta[0] for meta in entries.values() if meta)
    require(shutil.disk_usage(local).free > size, "Недостаточно места для копии на ПК.")
    prefix = datetime.now().strftime("%Y%m%d-%H%M%S-")
    folder = Path(tempfile.mkdtemp(prefix=prefix, dir=local))
    print(f"Копирование в {folder} · {size} B", flush=True)
    files = folder / "files"
    files.mkdir()
    saved = {}
    for path, meta in entries.items():
        target = files / path
        # Newly created archives must not pass through junctions, aliases or
        # preexisting files, even if a directory changed after enumeration.
        directory_path(target.parent)
        if not meta:
            target.mkdir()
            saved[path] = None
            continue
        with target.open("xb") as out:
            digest = file_hash(root / path, out)
            out.flush()
            os.fsync(out.fileno())
        saved[path] = {"size": meta[0], "mtime_ns": meta[1], "sha256": digest}
    manifest = {"model": "DPOS350P", "format": 1, "entries": saved}
    pending = folder / "manifest.pending"
    write_new(pending, json.dumps(manifest, indent=2).encode())
    verify_files(files, saved)
    check()
    # FAT can preserve the same timestamp and length across two writes.
    verify_files(root, saved, source=True)
    check()
    require(manifest_entries(pending) == saved, "Ошибка проверки манифеста.")
    rename(pending, folder / "manifest.json")
    print(f"Копия проверена · {sum(bool(v) for v in saved.values())} файлов · {folder}", flush=True)
    return folder, saved


def iso_names(root):
    return [p.name for p in root.iterdir() if p.name.lower().endswith(".iso")]


def rename(source, dest):
    # Windows rename is no-replace. Both names always refer to the same volume.
    require(not os.path.lexists(dest), f"Имя занято: {dest}")
    source.rename(dest)


def check_stage_files(root, saved, temp=None):
    """Recheck boot files even if FAT rounded two writes to the same timestamp."""
    entries = inventory(root)
    if temp is not None:
        require(entries.pop(temp.name, None), "Не найден временный файл ISO.")
    original = {name: (v["size"], v["mtime_ns"]) if v else None for name, v in saved.items()}
    require(entries == original, "Состав диска изменился после копирования.")
    for name, meta in entries.items():
        if meta and name.lower().endswith((".cfg", ".cal", ".mod", ".sys")):
            require(file_hash(root / name) == saved[name]["sha256"],
                    f"Данные изменились после копирования: {name}")


def _stage_pair(root, release, data, saved, check, example, folder, previous):
    """Prepare both files before publishing either. A FAT rename commits only one name."""
    require(release == RELEASES["t10"] and isinstance(example, Example),
            "Установить штатный модуль вместе с ISO можно только для T10d.")
    require(folder is not None and not folder.resolve().is_relative_to(root.resolve()),
            "Для установки комплекта нужна проверенная резервная копия на ПК.")
    require(verify_backup(folder) == saved, "Резервная копия изменилась.")
    expected = dict(saved)
    module = root / MODULE_FILE
    final = root / release.filename
    mod_tmp, iso_tmp = (root / name for name in PAIR_TEMPS)
    names = {name.casefold() for name in saved}
    require(MODULE_FILE.casefold() not in names and not os.path.lexists(module),
            "В корне уже есть SCOPE.MOD. Существующий модуль не заменяется.")
    for tmp in (mod_tmp, iso_tmp):
        require(tmp.name.casefold() not in names and not os.path.lexists(tmp),
                f"Остался временный файл {tmp.name}. Проверьте незавершённую установку.")
    current = (previous is not None and previous.name == release.filename
               and saved[previous.name]["sha256"] == release.digest)
    if previous and not current:
        inactive = root / f"{previous.stem}-{uuid.uuid4().hex[:8]}.bak"
        require(not os.path.lexists(inactive), f"Имя занято: {inactive}")

    def verify(*, full=True):
        check()
        if full:
            verify_files(root, expected, source=True)
        else:
            # Keep the interval between publishing MOD and ISO short.
            # All files, including large user captures, are hashed again
            # after both renames. Check boot files at each intermediate step.
            check_stage_files(root, expected)
        require(load_example(example.key) == example, "После проверки изменился выбранный пример.")
        require(file_hash(image_path("t10")) == release.digest, "После проверки изменился локальный ISO.")
        check()

    def prepare(path, payload):
        check()
        write_new(path, payload)
        check()
        info = ordinary(path)
        expected[path.name] = {"size": len(payload), "mtime_ns": info.st_mtime_ns, "sha256": sha(payload)}

    def move(src, dest):
        check()
        rename(src, dest)
        check()
        expected[dest.name] = expected.pop(src.name)

    verify()
    required = len(example.data) + (0 if current else len(data))
    require(shutil.disk_usage(root).free >= required, "Недостаточно места для ISO и SCOPE.MOD.")
    prepare(mod_tmp, example.data)
    module_bytes(mod_tmp, example.data)
    if not current:
        prepare(iso_tmp, data)
        image_bytes(iso_tmp, release)
    verify()
    if previous and not current:
        move(previous, inactive)
        require(file_hash(inactive) == saved[previous.name]["sha256"], "Старый ISO изменился.")
        print(f"Прежний образ переименован в {inactive.name}", flush=True)
        verify(full=False)

    # Record the attempt before rename: Ctrl+C may arrive just after the OS
    # completed it. A collision leaves the source in place and the target alone.
    publishing = []

    def publish(tmp, dest, payload):
        stamp = ordinary(tmp)
        require(file_hash(tmp) == sha(payload), f"Изменился временный файл {tmp.name}.")
        publishing.append((tmp, dest, payload, stamp))
        move(tmp, dest)

    try:
        publish(mod_tmp, module, example.data)
        module_bytes(module, example.data)
        if not current:
            verify(full=False)
            publish(iso_tmp, final, data)
        image_bytes(final, release)
        module_bytes(module, example.data)
        verify()
    except (Exception, KeyboardInterrupt):
        # Never change anything on a vanished/swapped volume or move a
        # third-party file. Keep all data, including the inactive prior ISO.
        for tmp, dest, payload, stamp in reversed(publishing):
            check()
            if os.path.lexists(tmp) or not os.path.lexists(dest):
                continue
            # A damaged file can still be quarantined if its volume and file
            # ID survived the rename. Some FAT drivers provide no stable ID.
            same = stamp.st_ino and os.path.samestat(stamp, ordinary(dest))
            require(same or file_hash(dest) == sha(payload),
                    f"Файл {dest.name} изменился. До перезапуска проверьте содержимое диска.")
            check()
            rename(dest, tmp)
            check()
        raise
    print(f"Комплект записан и проверен · {release.filename} · {MODULE_FILE} ({example.key})",
          flush=True)


def stage(root, release, data, saved, check, *, module=None, backup_folder=None):
    """Activate the verified file last. Keep both partial files and old ISOs inert."""
    check()
    validate_image(data, release.filename, release)
    check_stage_files(root, saved)
    old = iso_names(root)
    require(len(old) <= 1, "В корне несколько ISO. Копия сохранена, диск не изменён.")
    final = root / release.filename
    previous = None
    if old:
        previous = root / old[0]
        require(old[0] in saved and saved[old[0]]
                and re.fullmatch(r"DPOS350P_Plus_T\d+\.iso|DPOS350P-FNIRSI-2025619\.iso|"
                                 r"FDPOS_Tedval_v0_2_7\.iso", old[0], re.I),
                "В корне посторонний ISO. Копия сохранена, диск не изменён.")
        old_digest = sha(image_bytes(previous))
        require(old_digest == saved[old[0]]["sha256"], "Существующий ISO изменился после копирования.")
    if module is not None:
        return _stage_pair(root, release, data, saved, check, module, backup_folder, previous)
    if old and old[0] == release.filename and old_digest == release.digest:
        print("Этот образ уже проверен и готов к установке.")
        return
    require(shutil.disk_usage(root).free >= len(data), "На приборе нет места для нового ISO.")
    token = uuid.uuid4().hex[:8]
    temp = root / f"{token}.tmp"
    if old:
        inactive = root / f"{previous.stem}-{token}.bak"
        require(not os.path.lexists(inactive), f"Имя занято: {inactive}")
    check()
    write_new(temp, data)
    check()
    image_bytes(temp, release)
    require(iso_names(root) == old, "Набор ISO изменился. Установка прервана.")
    check_stage_files(root, saved, temp)
    if old:
        require(file_hash(previous) == old_digest, "Старый ISO изменился. Установка прервана.")
        check()
        rename(previous, inactive)
        require(file_hash(inactive) == old_digest, "Не совпала сумма сохранённого старого ISO.")
        print(f"Прежний образ переименован в {inactive.name}", flush=True)
    check()
    require(not iso_names(root), "В корне неожиданно появился другой ISO.")
    try:
        rename(temp, final)
        check()
        require(iso_names(root) == [release.filename], "Не удалось подтвердить единственный ISO.")
        image_bytes(final, release)
    except (Exception, KeyboardInterrupt):
        # A failed check must not leave the new image visible to the scanner.
        # A no-replace failure leaves temp present. Do not touch the other ISO.
        check()
        if not os.path.lexists(temp) and os.path.lexists(final):
            ordinary(final)
            rename(final, temp)
        raise
    print(f"ISO записан и проверен · {release.filename}", flush=True)
