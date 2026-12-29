"""Подготовить обновление DPOS350P через штатный режим File Sharing."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

from plus import scope_module, update, update_windows as windows


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action")
    commands.add_parser("pair", help="сохранить USB-порт активного DPOS350P Screen Snapshot")
    check = commands.add_parser("check", help="проверить локальный ISO и выбранный модуль без USB")
    check.add_argument("release", choices=update.RELEASES)
    check.add_argument("--module", action="append", choices=update.EXAMPLES,
                       help="проверить штатный пример SCOPE.MOD для T10d")
    verify = commands.add_parser("verify", help="повторно проверить резервную копию без USB")
    verify.add_argument("directory", type=Path)
    for action, help_text in (
        ("status", "проверить подключение без записи"),
        ("backup", "создать проверенную копию файлов прибора на ПК"),
        ("stage", "создать копию, поместить ISO на прибор и запросить безопасное извлечение"),
        ("eject", "повторить безопасное извлечение прибора"),
    ):
        command = commands.add_parser(action, help=help_text)
        if action == "stage":
            command.add_argument("release", choices=update.RELEASES)
            command.add_argument("--module", action="append", choices=update.EXAMPLES,
                                 help="добавить один пример SCOPE.MOD к T10d без замены существующего")
        command.add_argument("--port-record", type=Path, default=update.PORT_RECORD,
                             help="JSON со свойствами USB-порта в режиме трансляции")
    args = parser.parse_args(argv)
    if getattr(args, "module", None) is not None:
        if args.release != "t10" or len(args.module) != 1:
            parser.error("--module доступен только для t10. Укажите один пример.")
        args.module = args.module[0]
    return args


def save_port(record):
    destination = update.PORT_RECORD
    update.directory_path(destination.parent, create=True)
    previous = None
    if os.path.lexists(destination):
        previous = update.read_json(destination)
        update.require(windows.ports(previous), f"Файл занят посторонними данными: {destination}")
        if previous == record:
            return
    temporary = destination.with_suffix(f".{uuid.uuid4().hex}.tmp")
    update.write_new(temporary, json.dumps(record, indent=2).encode())
    update.require(update.read_json(temporary) == record, "Ошибка проверки записи USB-порта.")
    if previous is None:
        update.rename(temporary, destination)
    else:
        update.require(update.read_json(destination) == previous, "Привязка порта уже изменилась.")
        temporary.replace(destination)


def run(args):
    if args.action == "verify":
        saved = update.verify_backup(args.directory)
        print(f"Копия проверена · {sum(bool(v) for v in saved.values())} файлов")
        return
    if args.action in ("check", "stage"):
        release, data = update.load_image(args.release)
        example = None
        if args.module is not None:
            example = update.load_example(args.module)
            info = scope_module.decode(example.data)
            print(f"SCOPE.MOD · {example.key} · {info['name']} · CRC32 {info['crc']:08x} · "
                  f"SHA-256 {update.sha(example.data)}", flush=True)
        if args.action == "check":
            return

    devices = windows.inventory()
    if args.action == "pair" or (args.action in (None, "status") and
                                 any(windows.ports(m["properties"]) for m in devices["mirrors"])):
        record = windows.mirror(devices)
        print(windows.PROFILE, "·", sorted(windows.ports(record))[0])
        if args.action == "pair":
            save_port(record)
            print(f"Привязка сохранена в {update.PORT_RECORD}. Переключите DPOS350P в File Sharing.")
        else:
            print("Версию установленной прошивки смотрите на приборе в меню «Система».")
        return

    path = getattr(args, "port_record", update.PORT_RECORD)
    try:
        record = update.read_json(path)
    except FileNotFoundError as e:
        raise ValueError("Сначала выполните pair в режиме Screen Mirroring and Control.") from e
    volume = windows.find_volume(devices, record)
    volume.check()
    # Use the GUID path throughout. A letter can be reused after a USB reset.
    root = Path(volume.guid)
    print(f"DPOS350P · {volume.letter}: · {volume.filesystem}", flush=True)
    if args.action in (None, "status", "eject"):
        entries = update.inventory(root)
    if args.action in (None, "status"):
        print(f"Объём файлов {sum(v[0] for v in entries.values() if v)} B · "
              f"Свободно {shutil.disk_usage(root).free} B")
        images = update.iso_names(root)
        print(f"ISO в корне {len(images)}. Установленную версию смотрите в меню «Система».")
        for name in sorted(images):
            digest = update.sha(update.image_bytes(root / name))
            label = next((v.version for v in update.RELEASES.values() if v.digest == digest),
                         "сборка не подтверждена")
            print(f"{name} · {label} · SHA-256 {digest}")
            stem, _, ext = name.partition(".")
            if 0 < len(stem) < 8 and ext.lower() == "iso":
                print("У короткого имени FAT старый сканер может видеть другой регистр расширения. "
                      "До перезапуска проверьте образ и используйте его исходное длинное имя.")
            elif not stem or ext != "iso":
                print("Такое имя штатный сканер пропускает. Используйте stage для подготовки образа.")
        if len(images) > 1:
            print("В корне несколько ISO. Перед обновлением сохраните их на ПК.")
        for name, meta in entries.items():
            if name.casefold() == "scope.mod" and meta:
                try:
                    update.ordinary(root / name)
                    with (root / name).open("rb") as f:
                        info = scope_module.decode(f.read(scope_module.SIZE + 1))
                except ValueError as exc:
                    print(f"SCOPE.MOD · ошибка проверки T10 · {exc}")
                else:
                    print(f"SCOPE.MOD · {info['name']} · строк {len(info['outputs'])} · CRC32 {info['crc']:08x}")
        return
    if args.action != "eject":
        folder, saved = update.backup(root, update.LOCAL, volume.check)
        if args.action == "backup":
            return
        if windows.find_volume(windows.inventory(), record) != volume:
            raise OSError("После копирования устройство сменилось.")
        if example is None:
            update.stage(root, release, data, saved, volume.check)
        else:
            update.stage(root, release, data, saved, volume.check, module=example, backup_folder=folder)

    if windows.find_volume(windows.inventory(), record) != volume:
        raise OSError("Устройство сменилось до извлечения.")
    volume.eject()
    print("Windows подтвердила безопасное извлечение.")
    if args.action == "stage":
        print("Закройте режим USB, отсоедините кабель и перезапустите DPOS350P. "
              f"Дождитесь окончания обновления и проверьте {release.version} в меню «Система».")
        if example is not None:
            print(f"Проверьте загрузку SCOPE.MOD · {info['name']}.")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = parse()
    try:
        run(args)
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, KeyboardInterrupt) as error:
        interrupted = isinstance(error, KeyboardInterrupt)
        print("Остановлено пользователем." if interrupted else f"Остановлено. {error}", file=sys.stderr)
        if args.action == "stage":
            if args.module is not None:
                print("Проверьте оба файла в корне, ISO и SCOPE.MOD, а также возможные остатки "
                      "T10MOD.tmp и T10ISO.tmp. Автоматического удаления нет.", file=sys.stderr)
            print("Не перезапускайте прибор, пока не проверите ISO и безопасно не извлечёте том.",
                  file=sys.stderr)
        sys.exit(130 if interrupted else 1)
