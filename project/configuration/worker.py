"""
Чтение и запись JSON-состояния приложения.

Модуль - обёртка над `project.core.io.json_io`:
внешний API (`read_from_json`, `write_to_json`) сохранён без изменений,
поэтому вызывающий код (`statistics.py`, `colors.py`) править не пришлось.

* запись атомарна;
* в случае битого/нечитаемого файла ошибка логируется, возвращается None (для чтения);
* тип данных проверяется до обращения к `.get()`;
* формат записи не изменился (`indent=4`, `ensure_ascii=True`), поэтому
  уже развёрнутые файлы `state.json` совместимы;

Ни одно значение из файла не отвергается, проверки вводятся только там, где раньше было падение.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from project.core.errors import DataFileError, DataFormatError
from project.core.io.json_io import atomic_write_json, ensure_mapping, read_json_or_none

logger = logging.getLogger(__name__)


def _load_mapping(path: Path | str, *, where: str) -> dict:
    """
    Загружает JSON-объект или возвращает пустой словарь.

    Ошибки журналируются.
    """
    data = read_json_or_none(path)
    if data is None:
        return {}
    try:
        return ensure_mapping(data, where=where)
    except DataFormatError as exc:
        logger.warning("%s", exc)
        return {}


def read_from_json(path: Path | str, key: str) -> Any | None:
    """
    Читает значение по ключу из JSON-файла.

    Параметры:
        path (str): путь к файлу;
        key (str): ключ, значение которого нужно получить.

    Возвращает:
        Значение по ключу либо None, если файла нет, он пуст/повреждён или ключ отсутствует.
    """
    data = _load_mapping(path, where=f"state-файл {path}")
    return data.get(key, None)


def write_to_json(path: Path | str, key: str, value: Any) -> None:
    """
    Записывает значение по ключу в JSON-файл (атомарно).

    Параметры:
        path (str): путь к файлу (создаётся при отсутствии);
        key (str): ключ, по которому сохраняется значение;
        value (any): сохраняемое значение.

    Существующие ключи не теряются: содержимое файла дополняется.
    """
    data = _load_mapping(path, where=f"state-файл {path}")
    data[key] = value
    try:
        atomic_write_json(path, data)
    except DataFileError as exc:
        # Не роняет приложение из-за невозможности сохранить настройку,
        # но причина журналируется.
        logger.error("Не удалось сохранить состояние: %s", exc)
