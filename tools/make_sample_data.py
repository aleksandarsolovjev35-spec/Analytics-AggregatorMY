#!/usr/bin/env python
"""
Создаёт эталонный синтетический набор данных (`tests/fixtures/json_protocols`).

Набор повторяет все поддерживаемые раскладки и нужен для:
* ручной проверки приложения без производственных данных;

Запуск:
    python tools/make_sample_data.py                # в tests/fixtures/json_protocols
    python tools/make_sample_data.py --out <путь>   # в свой каталог
    python tools/make_sample_data.py --force        # перезаписать существующий
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

DEFAULT_OUT = ROOT / "tests" / "fixtures" / "json_protocols"


def main() -> int:
    parser = argparse.ArgumentParser(description="Эталонный синтетический набор данных")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--force", action="store_true",
                        help="очистить каталог перед созданием (по умолчанию — дополнить)")
    args = parser.parse_args()

    from conftest import create_sample_data  # тестовый помощник, не часть приложения

    if args.out.exists() and args.force:
        shutil.rmtree(args.out)
    args.out.mkdir(parents=True, exist_ok=True)
    create_sample_data(args.out)

    files = sorted(path.relative_to(args.out) for path in args.out.rglob("*.json"))
    print(f"Набор создан: {args.out}")
    for path in files:
        print(f"  {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
