#!/usr/bin/env python
"""
Проверка лок-файлов зависимостей.

Лок-файлы (`requirements-win.lock.txt`, `requirements-dev.lock.txt`) содержат
точные версии всех пакетов, включая транзитивные, с контрольными суммами
(`--hash`). Они позволяют установить ровно тот набор, который тестировался,
и обнаружить подмену пакета в хранилище.

Скрипт проверяет две вещи:

1. Актуальность. Пересобирает лок из `requirements*.txt` и сравнивает с
   записанным: если кто-то поменял требования и забыл обновить лок — будет
   ошибка.
2. Целостность структуры. У каждого пакета есть хеш (иначе `--require-hashes`
   не сработает и смысл лока теряется).

Запуск::
    python tools/check_locks.py            # проверка
    python tools/check_locks.py --update   # пересобрать лок-файлы

Для пересборки нужен `uv` (`pip install uv`).
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# лок-файл, исходные требования, дополнительные аргументы резолвера
LOCKS = [
    (
        "requirements-win.lock.txt",
        "requirements.txt",
        ["--python-platform", "windows", "--python-version", "3.12"],
    ),
    (
        "requirements-dev.lock.txt",
        "requirements-dev.txt",
        ["--python-version", "3.12"],
    ),
]

def compile_lock(source: str, extra: list[str], target: Path) -> None:
    """Пересобирает лок-файл во временный путь (без заголовка комментариев)."""
    command = [
        "uv", "pip", "compile", source,
        "--generate-hashes", "--no-header", "-o", str(target), *extra,
    ]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(
            f"Не удалось пересобрать лок из {source}:\n{result.stderr.strip()}\n"
            f"Команда: {' '.join(command)}"
        )


def without_header(text: str) -> str:
    """Отбрасывает пояснительный заголовок — сравниваются только данные."""
    lines = text.splitlines()
    body = [line for line in lines if not line.startswith("# ") and line != "#"]
    return "\n".join(body).strip() + "\n"


def check_structure(path: Path) -> list[str]:
    """Возвращает список пакетов без хешей."""
    missing: list[str] = []
    current: str | None = None
    hashed = False

    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if "==" in line and not line.lstrip().startswith("--"):
            if current and not hashed:
                missing.append(current)
            current = line.split("==")[0].strip()
            hashed = "--hash=" in line
        elif "--hash=sha256" in line:
            hashed = True
        elif current and not line.lstrip().startswith("--"):
            if not hashed:
                missing.append(current)
            current, hashed = None, False

    if current and not hashed:
        missing.append(current)
    return missing


def main() -> int:
    parser = argparse.ArgumentParser(description="Проверка лок-файлов зависимостей")
    parser.add_argument("--update", action="store_true",
                        help="пересобрать лок-файлы вместо проверки")
    args = parser.parse_args()

    if shutil.which("uv") is None:
        raise SystemExit("Не найден `uv`. Установите: pip install uv")

    problems: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        for lock_name, source, extra in LOCKS:
            lock_path = ROOT / lock_name
            fresh = Path(tmp) / lock_name
            compile_lock(source, extra, fresh)
            fresh_text = without_header(fresh.read_text(encoding="utf-8"))

            if args.update:
                header = "\n".join(
                    line for line in lock_path.read_text(encoding="utf-8").splitlines()
                    if line.startswith("#")
                )
                lock_path.write_text(f"{header}\n{fresh_text}", encoding="utf-8")
                print(f"обновлён: {lock_name}")
                continue

            if not lock_path.exists():
                problems.append(f"{lock_name}: файла нет (запустите с --update)")
                continue

            recorded = without_header(lock_path.read_text(encoding="utf-8"))
            if recorded != fresh_text:
                problems.append(
                    f"{lock_name}: лок устарел — состав пакетов отличается от "
                    f"{source}. Пересоберите: python tools/check_locks.py --update"
                )
                continue

            missing = check_structure(lock_path)
            if missing:
                problems.append(f"{lock_name}: без хешей: {', '.join(missing)}")
            else:
                print(f"{lock_name}: актуален, у всех пакетов есть хеши")

    if problems:
        print("\nПроблемы:", file=sys.stderr)
        for problem in problems:
            print(f"  * {problem}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
