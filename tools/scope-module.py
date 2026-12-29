"""Сборка, автономная проверка и чтение модулей SCOPE.MOD для Plus T10."""

import argparse
import json
import math
import os
import sys
import tempfile
from pathlib import Path

from plus import scope_module as mod


def stage(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        name = Path(tmp) / "SCOPE.MOD"
        name.write_bytes(data)
        if mod.read_module(name) != data:
            raise OSError("Не совпадают записанные данные")
        os.replace(name, path)


def describe(buf):
    info = mod.decode(buf)
    info["crc"] = f'{info["crc"]:08x}'
    info["instructions"] = len(info["code"])
    return info


def simulate(buf, frames, arm=False):
    if not isinstance(frames, list) or not frames:
        raise ValueError("Ожидается непустой массив кадров с именованными входами")
    model = mod.Simulation(buf)
    if arm:
        from plus.paths import INPUTS
        sys.path.insert(0, str(INPUTS / "pylib"))
        from plus.module_arm import VirtualModule
        device = VirtualModule(buf)
    report = []
    for frame, inputs in enumerate(frames, 1):
        values = model.frame(inputs)
        if arm:
            observed = device.frame(inputs)
            for i, (x, y) in enumerate(zip(values, observed), 1):
                if (x is None) != (y is None) or x is not None and not math.isclose(x, y, rel_tol=1e-10, abs_tol=1e-12):
                    raise ValueError(f"Расхождение на кадре {frame}, строка {i}. ПК {x}, ARM {y}")
            values = observed
        report.append(values)
    return dict(name=model.module["name"], arm=arm, outputs=model.module["outputs"], frames=report)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    compile_cmd = commands.add_parser("compile", help="собрать SCOPE.MOD из описания JSON")
    compile_cmd.add_argument("source", type=Path)
    compile_cmd.add_argument("-o", "--output", type=Path, default=Path("SCOPE.MOD"))
    inspect_cmd = commands.add_parser("inspect", help="проверить файл и вывести список команд")
    inspect_cmd.add_argument("module", type=Path)
    simulate_cmd = commands.add_parser("simulate", help="выполнить формулы на тестовых данных")
    simulate_cmd.add_argument("module", type=Path)
    simulate_cmd.add_argument("frames", type=Path, help="JSON с массивом входных данных")
    simulate_cmd.add_argument("--arm", action="store_true", help="также выполнить ARM-код из локальной сборки")
    replay_cmd = commands.add_parser("replay", help="проверить модуль на первом физическом сегменте FSE2")
    replay_cmd.add_argument("module", type=Path)
    replay_cmd.add_argument("capture", type=Path, help="файл FSE2 с полными отсчётами Q6")
    replay_cmd.add_argument("--arm", action="store_true", help="сверить входы и вычисления с локальной сборкой ARM")
    commands.add_parser("read", help="прочитать последний результат с прибора по WinUSB")
    args = parser.parse_args(argv)
    try:
        if args.action == "compile":
            if args.source.resolve() == args.output.resolve():
                raise ValueError("Пути исходника и файла модуля должны различаться")
            data = mod.compile_module(mod.read_source(args.source))
            result = describe(data)
            result.pop("code")
            stage(args.output, data)
            result["path"] = str(args.output)
        elif args.action == "inspect":
            result = describe(mod.read_module(args.module))
        elif args.action == "simulate":
            result = simulate(mod.read_module(args.module), mod.read_source(args.frames), args.arm)
        elif args.action == "replay":
            from plus.module_replay import replay
            result = replay(mod.read_module(args.module), args.capture, args.arm)
        else:
            from plus.meter_winusb import connect
            with connect() as device:
                result = mod.decode_report(device.ep.request(0x60, 2))
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    except (ValueError, OSError, ImportError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
