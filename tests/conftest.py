"""
Общая конфигурация тестов.

Тесты не зависят от реальных данных: используется синтетический набор протоколов,
повторяющий все поддерживаемые раскладки (`tests/fixtures/json_protocols`).

Каталог данных подставляется через `ANALYTICS_DATA_DIR` — штатный механизм
переопределения (`project.core.io.paths.data_root`), поведение по умолчанию
не меняется.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def install_com_stubs() -> None:
    """
    Подставляет заглушки Windows COM-модулей (`pythoncom`, `win32com`, `win32api`).

    Нужно, чтобы модули, работающие с Excel/печатью, импортировались и
    проверялись в Linux-CI. На Windows (там `pywin32` установлен) функция
    ничего не делает: если модуль доступен для импорта, заглушка не
    подставляется — тесты идут с настоящим COM, как в эксплуатации.
    """
    import importlib.util
    import sys
    import types

    def _available(name: str) -> bool:
        """Модуль уже импортирован или доступен для импорта (настоящий)."""
        if name in sys.modules:
            return True
        try:
            return importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            return False

    pythoncom = types.ModuleType("pythoncom")
    pythoncom.CoInitialize = lambda: None
    pythoncom.CoUninitialize = lambda: None
    pythoncom.CoCreateInstance = lambda *args, **kwargs: types.SimpleNamespace()
    pythoncom.CLSCTX_LOCAL_SERVER = 4
    pythoncom.Missing = object()

    win32com = types.ModuleType("win32com")
    win32com_client = types.ModuleType("win32com.client")
    win32com_client.Dispatch = lambda *args, **kwargs: types.SimpleNamespace()
    win32com_client.DispatchEx = win32com_client.Dispatch
    win32com_client.gencache = types.SimpleNamespace(EnsureDispatch=win32com_client.Dispatch)
    win32com.client = win32com_client

    win32api = types.ModuleType("win32api")
    win32api.ShellExecute = lambda *args, **kwargs: None

    stub_modules = {
        "pythoncom": pythoncom,
        "win32com": win32com,
        "win32com.client": win32com_client,
        "win32api": win32api,
    }
    for name, module in stub_modules.items():
        if not _available(name):
            sys.modules[name] = module


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=4), encoding="utf-8")


@pytest.fixture()
def data_dir(tmp_path: Path) -> Path:
    """
    Пустой каталог данных, подменяющий `json_protocols`.

    Возвращает путь; файлы создаются средствами теста.
    """
    root = tmp_path / "json_protocols"
    root.mkdir()
    previous = os.environ.get("ANALYTICS_DATA_DIR")
    os.environ["ANALYTICS_DATA_DIR"] = str(root)
    try:
        yield root
    finally:
        if previous is None:
            os.environ.pop("ANALYTICS_DATA_DIR", None)
        else:
            os.environ["ANALYTICS_DATA_DIR"] = previous


def create_sample_data(root: Path) -> Path:
    """
    Создаёт эталонный синтетический набор, повторяющий все раскладки проекта.

    Вынесено из фикстуры, чтобы тем же набором можно было пользоваться
    вне pytest: см. `tools/make_sample_data.py`

    Состав:
      * ПЛАНАР-5-1  — файлы `Протокол_*` (структура `{"defects": [...]}`);
      * ТИР-017-1   — файлы `Протокол_*` с `cell_number`;
      * КОНВЕЙЕР-3-1 — партия нового формата (`batch.json`); тип дефекта записан
        вариантом написания (`window_geometry`) — проверка объединения по
        справочнику алиасов;
      * КОНВЕЙЕР-3-2 — партия старого формата (`batch_statistics.json`);
      * КОНВЕЙЕР-7-1 — партия **файлом** `batch_<дата>.json` в папке рабочего места
        (решение владельца от 2026-10-07, п. 6.8);
      * КОНВЕЙЕР-7-2 — партия подкаталогом (историческая раскладка, остаётся рабочей);
      * КАТАМАРАН-1 — файл `JSON_Протокол_*` в корне (список 0/1);
      * БКВП-1      — файл `JSON_Протокол_*` в корне (список 0/1).
    """
    # ПЛАНАР-5-1: {"defects": [{"type": ...}]}
    _write_json(root / "ПЛАНАР-5-1" / "Протокол_2026-08-01_10-00-00.json", {
        "defects": [
            {"cell_number": 1, "type": "good"},
            {"cell_number": 2, "type": "flatness"},
            {"cell_number": 3, "type": "glass"},
            {"cell_number": 4, "type": "flatness"},
        ]
    })
    _write_json(root / "ПЛАНАР-5-1" / "Протокол_2026-08-02_10-00-00.json", {
        "defects": [
            {"cell_number": 1, "type": "good"},
            {"cell_number": 2, "type": "good"},
        ]
    })

    # ТИР-017-1: {"defects": [{"cell_number": int, "type": ...}]}
    _write_json(root / "ТИР-017-1" / "Протокол_2026-08-01_11-00-00.json", {
        "defects": [
            {"cell_number": 1, "type": "good"},
            {"cell_number": 2, "type": "good"},
            {"cell_number": 3, "type": "defect"},
        ]
    })

    # КОНВЕЙЕР-3-1: партия нового формата.
    # Дефект намеренно записан вариантом написания (`window_geometry`): на этом
    # наборе видно, что справочник алиасов применяется и категория одна —
    # «Неплоскостность» (решение владельца от 2026-10-07).
    _write_json(root / "КОНВЕЙЕР-3-1" / "batch_20260831_065008" / "batch.json", {
        "schema_version": 2,
        "batch_id": "batch_20260831_065008",
        "started_at": "2026-08-31T06:50:08",
        "counts": {"total": 3, "good": 2, "bad": 1, "cleanup": 0},
        "parts": [
            {"part_id": 1, "category": "GOOD", "decision": "aborted_runtime_shutdown"},
            {"part_id": 2, "category": "BAD", "decision": "window_geometry"},
            {"part_id": 3, "category": "GOOD", "decision": "aborted_runtime_shutdown"},
        ],
    })

    # КОНВЕЙЕР-3-2: партия старого формата (числовые идентификаторы дефектов)
    _write_json(root / "КОНВЕЙЕР-3-2" / "партия_17_2026-03-31_15-55-49"
                / "batch_statistics.json", {
                    "total_checked": 10,
                    "defects_by_type": {"2": 3, "3": 1},
                })

    # КОНВЕЙЕР-7-1: партия файлом `batch_<дата>.json` (решение владельца, п. 6.8)
    _write_json(root / "КОНВЕЙЕР-7-1" / "batch_20260830_120000.json", {
        "schema_version": 2,
        "started_at": "2026-08-30T12:00:00",
        "counts": {"total": 4, "good": 3, "bad": 1, "cleanup": 1},
        "parts": [
            {"part_id": 1, "category": "GOOD"},
            {"part_id": 2, "category": "BAD", "decision": "welding"},
            {"part_id": 3, "category": "CLEANUP", "decision": "sinks"},
            {"part_id": 4, "category": "GOOD"},
        ],
    })

    # КОНВЕЙЕР-7-2: партия подкаталогом (историческая раскладка продолжает читаться)
    _write_json(root / "КОНВЕЙЕР-7-2" / "batch_20260829_090000" / "batch.json", {
        "schema_version": 2,
        "started_at": "2026-08-29T09:00:00",
        "counts": {"total": 2, "good": 1, "bad": 1, "cleanup": 0},
        "parts": [
            {"part_id": 1, "category": "GOOD"},
            {"part_id": 2, "category": "BAD", "decision": "welding"},
        ],
    })

    # КАТАМАРАН-1 / БКВП-1: списки 0/1 в корне каталога данных
    _write_json(root / "JSON_Протокол_КАТАМАРАН-1_2026-09-01_12-00-00.json",
                [1, 1, 0, 1, 0])
    _write_json(root / "JSON_Протокол_БКВП-1_2026-09-01_13-00-00.json", [1, 1, 1])

    return root


@pytest.fixture()
def sample_data(data_dir: Path) -> Path:
    """Эталонный синтетический набор для тестов (см. `create_sample_data`)."""
    return create_sample_data(data_dir)
