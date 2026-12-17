"""
Парсинг протоколов инспекции и агрегация статистики.

Модуль читает данные, которые формирует система инспекции. Для процесса чтения действуют правила:

1. Набор поддерживаемых раскладок и правил интерпретации — неизменен:
   * партии в подкаталогах (`batch.json` нового формата / `batch_statistics.json старого) —
     для рабочих мест из `BATCH_WORKPLACES`;
   * файлы `Протокол_{timestamp}.json` — для рабочих мест и `PROTOCOL_FOLDER_WORKPLACES`;
   * файлы `JSON_Протокол_{workplace}_{timestamp}.json` в корне — для
     `JSON_PREFIX_WORKPLACES`;
   * ТИР: структура `{"defects": [{"cell_number": int, "type": str}, ...]}`,
     где `total = max(cell_number)`, `good = total - bad`;
   * ПЛАНАР: `{"defects": [{"type": str}, ...]}`, `total = len(defects)`;
   * остальные (КАТАМАРАН, БКВП): список 0/1, брак — только значение `0`;
   * кодировки: utf-8-sig -> utf-8 -> cp1251.
2. Чтение терпимое, но не строгое: то, что читалось раньше, читается;
   добавлены только защиты от падений (битый JSON, нечитаемая кодировка, неожиданный тип значения).

Каждая функция, считающая записи, принимает необязательный объект `Diagnostics`,
чтобы счётчики пропусков и аномалий доходили до UI.
"""

from __future__ import annotations

import logging
import math
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, Iterator, Mapping, Sequence

from project.constants import (
    BATCH_WORKPLACES,
    DEFECT_ID_MAP,
    JSON_PREFIX_WORKPLACES,
    PROTOCOL_FOLDER_WORKPLACES,
    SPECIAL_WORKPLACES,
    normalize_defect_name,
)
from project.core.diagnostics import Diagnostics
from project.core.cache import JsonFileCache, shared_cache
from project.core.errors import AppError, DataFileError, DataFormatError
from project.core.io.json_io import EmptyFile, ensure_mapping, read_json
from project.core.io.paths import data_root, iter_child_dirs, iter_files, resolve_inside
from project.core.validation.schemas import note_schema_issues

logger = logging.getLogger(__name__)

# Значение-признак непригодности типа дефекта для счётчика (см. `_defect_key`).
_SKIP_DEFECT = object()


def canonical_defect_name(name: Any) -> Any:
    """
    Возвращает имя типа дефекта по справочнику `DEFECT_ALIASES`.

    Варианты написания одного и того же дефекта объединяются в одну категорию
    (`window_geometry` -> `flatness`, `bottom_glass` -> `glass`, и т. д.):
    справочник берётся без изменений и применяется везде: в графиках, сводке, отчёте и списке чекбоксов.
    Незнакомые имена возвращаются как есть — новых типов не появляется.
    """
    return normalize_defect_name(name)


def _defect_key(value: Any) -> Any:
    """
    Ключ счётчика типов дефектов.

    Строки приводятся к каноническому виду (`canonical_defect_name`),
    прочие хэшируемые значения остаются как есть — правила чтения не меняются.
    Нехэшируемое значение (например, список в поле `type`) пропускается.
    """
    if isinstance(value, str):
        return canonical_defect_name(value)
    try:
        hash(value)
    except TypeError:
        return _SKIP_DEFECT
    return value


def _mapped_defect_name(defect_id: Any) -> Any:
    """Имя дефекта для ключа партии: идентификатор -> имя"""
    return canonical_defect_name(DEFECT_ID_MAP.get(defect_id, defect_id))


def _canonical_selection(selected_defect_types: Sequence[str] | None) -> set[str] | None:
    """
    Приводит выбор пользователя к принятым в предметной области именам.

    `None` означает «все типы».
    """
    if not selected_defect_types:
        return None
    return {canonical_defect_name(name) for name in selected_defect_types}

# Рабочие места, чьи данные лежат в подкаталогах партий.
# для этих мест ветка партий имеет приоритет над пофайловой раскладкой
BATCH_FIRST_WORKPLACES = tuple(BATCH_WORKPLACES)

# Рабочие места, партии которых лежат в подкаталогах с `batch.json` / `batch_statistics.json`.
STATISTICS_BATCH_WORKPLACES = (
    "КОНВЕЙЕР-3-1", "КОНВЕЙЕР-3-2", "КОНВЕЙЕР-3-3", "КОНВЕЙЕР-3-4",
)

# Рабочие места, партии которых лежат файлами `batch_<дата>.json` прямо в каталоге рабочего места
BATCH_FILE_WORKPLACES = (
    "КОНВЕЙЕР-7-1", "КОНВЕЙЕР-7-2", "КОНВЕЙЕР-7-3", "КОНВЕЙЕР-7-4",
)
STATISTICS_BATCH_FILE_WORKPLACES = BATCH_FILE_WORKPLACES

# Рабочие места, для которых агрегаты читают файлы "Протокол_*".
# ТИР-017-x читаются с префиксом `Протокол_` в папке вида `ТИР-017-X` — как и графики.
STATISTICS_PROTOCOL_FOLDER_WORKPLACES = (
    "ПЛАНАР-3-1", "ПЛАНАР-5-1",
    "КОНВЕЙЕР-7-1", "КОНВЕЙЕР-7-2", "КОНВЕЙЕР-7-3", "КОНВЕЙЕР-7-4",
    "ТИР-017-1", "ТИР-017-2", "ТИР-017-3",
)


def batch_files(workplace_dir: Path) -> list[Path]:
    """Файлы партий `batch_<дата>.json` в каталоге рабочего места."""
    return [
        path for path in iter_files(workplace_dir)
        if path.name.startswith("batch_")
    ]


def batch_fallback_timestamp(source: Path) -> datetime | None:
    """
    Дата из имени источника партии: каталога (`batch_20260831_065008`,
    `партия_17_2026-03-31_15-55-49`) или файла (`batch_20260830_120000.json`).
    """
    name = source.stem if source.is_file() else source.name
    return parse_timestamp_from_folder_name(name)

# Рабочие места, чьи данные лежат в файлах, а не в подкаталогах партий
FILE_BASED_WORKPLACES = tuple(
    set(PROTOCOL_FOLDER_WORKPLACES) | set(JSON_PREFIX_WORKPLACES)
)


# Чтение файлов

# Файл крупнее этого порога пишется в лог до чтения: разбор данных схемы 3
# версии с массивами измерений занимает заметное время, и без строки в консоли
# это выглядит как зависание.
_LARGE_FILE_BYTES = 8 * 1024 * 1024


def _log_large_file(file_path: str | Path) -> None:
    try:
        size = os.stat(file_path).st_size
    except OSError:
        return
    if size < _LARGE_FILE_BYTES:
        return
    logger.info("Чтение большого файла %s (%.1f МБ)", file_path, size / (1024 * 1024))


def _load_json_file(
    file_path: str | Path,
    diagnostics: Diagnostics | None = None,
) -> Any | None:
    """
    Читает JSON-файл терпимым образом.

    Возвращает данные или None, если файла нет / он пуст / повреждён
    (причина попадает в лог и в диагностику). Исключения наружу не уходят:
    один плохой файл не ломает весь проход.
    """
    try:
        # Повторные проходы (сводка, графики) не перечитывают и не переразбирают
        # тот же файл — см. project/core/cache.py.
        _log_large_file(file_path)
        return shared_cache().get_or_load(file_path, read_json)
    except EmptyFile as exc:
        logger.debug("%s", exc)
        if diagnostics is not None:
            diagnostics.skip_file(file_path, "файл пуст")
        return None
    except DataFileError as exc:
        logger.warning("%s", exc)
        if diagnostics is not None:
            diagnostics.skip_file(file_path, "файл недоступен")
        return None
    except DataFormatError as exc:
        logger.warning("%s", exc)
        if diagnostics is not None:
            diagnostics.skip_file(file_path, "повреждённый JSON")
        return None
    except OSError as exc:                      # неожиданные ошибки ФС не роняют разбор
        logger.warning("Ошибка доступа к %s: %s", file_path, exc)
        if diagnostics is not None:
            diagnostics.skip_file(file_path, "ошибка доступа к файлу")
        return None


def _read_payload(
    file_path: Path,
    diagnostics: Diagnostics,
) -> Any | None:
    """Обёртка над `_load_json_file` с подсчётом прочитанных файлов."""
    payload = _load_json_file(file_path, diagnostics)
    if payload is not None:
        diagnostics.read()
    return payload


# Разбор имён файлов и папок

def parse_timestamp_from_folder_name(folder_name: str) -> datetime | None:
    """
    Извлекает дату и время из имени папки (партии).

    Поддерживаются два формата:
      1) `партия_17_2026-03-31_15-55-49`;
      2) `batch_20260831_065008`.

    Возвращает datetime или None, если распознать не удалось.
    """
    # Старый формат
    try:
        parts = folder_name.split("_")
        if len(parts) >= 2:
            date_part = parts[-2]
            time_part = parts[-1]
            if "-" in date_part and "-" in time_part:
                return datetime.strptime(date_part + "_" + time_part, "%Y-%m-%d_%H-%M-%S")
    except (ValueError, IndexError) as exc:
        logger.debug("Дата старого формата не распознана в %r: %s", folder_name, exc)

    # Новый формат
    try:
        if folder_name.startswith("batch_"):
            suffix = folder_name[6:]
            if len(suffix) == 15 and suffix[8] == "_":
                return datetime.strptime(suffix, "%Y%m%d_%H%M%S")
    except (ValueError, IndexError) as exc:
        logger.debug("Дата нового формата не распознана в %r: %s", folder_name, exc)

    return None


def _parse_protocol_file_time(filename: str, workplace: str) -> datetime | None:
    """
    Дата из имени файла протокола (раскладка графиков).

    * `PROTOCOL_FOLDER_WORKPLACES`: `Протокол_2026-05-20_09-19-17.json`
    * `JSON_PREFIX_WORKPLACES`:     `JSON_Протокол_{workplace}_{ts}.json`
    """
    try:
        if workplace in PROTOCOL_FOLDER_WORKPLACES:
            if not filename.startswith("Протокол_"):
                return None
            date_part = filename.replace("Протокол_", "").replace(".json", "")
            return datetime.strptime(date_part, "%Y-%m-%d_%H-%M-%S")

        if workplace in JSON_PREFIX_WORKPLACES:
            prefix = f"JSON_Протокол_{workplace}_"
            if not filename.startswith(prefix):
                return None
            date_part = filename.replace(prefix, "").replace(".json", "")
            parts = date_part.split("_")
            time_str = "-".join(parts[1].split("-")[:3])
            return datetime.strptime(f"{parts[0]}_{time_str}", "%Y-%m-%d_%H-%M-%S")
    except (ValueError, IndexError) as exc:
        logger.debug("Имя файла %r не разобрано: %s", filename, exc)
    return None


def _parse_statistics_file_time(filename: str, workplace: str) -> datetime | None:
    """
    Дата из имени файла протокола в той логике, которая исторически используется
    агрегатами (`get_statistics_for_period`, `get_all_defect_counts`).

    Отличие от `_parse_protocol_file_time` сохранено: агрегаты сопоставляют файлы
    `Протокол_*` только для ПЛАНАР-3-1/5-1 и КОНВЕЙЕР-7-x, а для ТИР-017-x ожидают
    префикс `JSON_Протокол_...`, которого у файлов ТИР нет.
    ТИР-017-x в сводную статистику сейчас не попадает.
    """
    try:
        if workplace in STATISTICS_PROTOCOL_FOLDER_WORKPLACES:
            if not filename.startswith("Протокол_"):
                return None
            date_part = filename.replace("Протокол_", "").replace(".json", "")
            return datetime.strptime(date_part, "%Y-%m-%d_%H-%M-%S")

        prefix = f"JSON_Протокол_{workplace}_"
        if not filename.startswith(prefix):
            return None
        date_part = filename.replace(prefix, "").replace(".json", "")
        parts = date_part.split("_")
        time_str = "-".join(parts[1].split("-")[:3])
        return datetime.strptime(f"{parts[0]}_{time_str}", "%Y-%m-%d_%H-%M-%S")
    except (ValueError, IndexError) as exc:
        logger.debug("Имя файла %r не разобрано (агрегаты): %s", filename, exc)
    return None


# Интерпретация содержимого протоколов

@dataclass(frozen=True)
class ProtocolParse:
    """
    Разбор содержимого одного протокола без учёта выбранных типов дефектов.

    Результат можно кэшировать и переиспользовать: и графики, и сводка считают из одного
    разбора, а фильтр по выбранным типам применяется "на лету" и цифр не меняет.

    Поля:
        kind            — `tir`, `defects`, `flat_list` или `invalid`;
        total           — "проверено" по правилам предметной области;
        bad_all         — брак без фильтра (для ТИР — число разных ячеек);
        counts_all      — сколько раз встретился каждый тип дефекта;
        cell_types      — соответствие ячеек типам дефектов (только ТИР);
        reason          — причина неудачи разбора (`kind == "invalid"`).
    """

    kind: str
    total: int = 0
    bad_all: int = 0
    counts_all: Mapping[str, int] = field(default_factory=dict)
    cell_types: Mapping[Any, tuple[str, ...]] = field(default_factory=dict)
    reason: str | None = None


def interpret_protocol_payload(workplace: str, payload: Any) -> ProtocolParse:
    """
    Разбирает содержимое протокола по правилам заданного рабочего места.

    Правила интерпретации:
    * ТИР: `total = max(cell_number)`, годная — `"good"`/`"1"`, `"defect"`/`"3"` —
      категория "Брак расстояний", иное значение — своя категория;
    * ПЛАНАР: `total = len(defects)`, годная — `"good"`;
    * списки 0/1: брак — только значение `0`.
    """
    if workplace.startswith("ТИР"):
        return _parse_tir_payload(payload)
    if workplace in ("ПЛАНАР-3-1", "ПЛАНАР-5-1"):
        return _parse_defects_payload(payload)
    return _parse_flat_list_payload(payload)


def _parse_tir_payload(payload: Any) -> ProtocolParse:
    """ТИР: `{"defects": [{"cell_number": int, "type": str}, ...]}`."""
    if not isinstance(payload, Mapping):
        return ProtocolParse(kind="invalid", reason="ТИР: ожидался объект с полем 'defects'")
    defects = payload.get("defects", [])
    if not isinstance(defects, list) or not defects:
        return ProtocolParse(kind="tir")

    all_cells: set[int] = set()
    cell_types: dict[Any, set[str]] = {}
    counts_all: dict[str, int] = {}

    for item in defects:
        if not isinstance(item, Mapping):
            logger.debug("Элемент 'defects' не является объектом: %r", item)
            continue
        cell = item.get("cell_number")
        dtype = item.get("type")
        if not isinstance(cell, (int, float)) or isinstance(cell, bool):
            logger.debug("Некорректный cell_number: %r", cell)
            continue
        all_cells.add(cell)

        if dtype == "good" or dtype == "1":
            continue

        normalized = _defect_key("Брак расстояний" if dtype in ("defect", "3") else dtype)
        if normalized is _SKIP_DEFECT:
            logger.debug("Непригодный тип дефекта: %r", dtype)
            continue
        cell_types.setdefault(cell, set()).add(normalized)
        counts_all[normalized] = counts_all.get(normalized, 0) + 1

    total = int(max(all_cells)) if all_cells else 0
    return ProtocolParse(
        kind="tir",
        total=total,
        bad_all=len(cell_types),
        counts_all=counts_all,
        cell_types={cell: tuple(sorted(types)) for cell, types in cell_types.items()},
    )


def _parse_defects_payload(payload: Any) -> ProtocolParse:
    """ПЛАНАР: `{"defects": [{"type": "good"|<дефект>}, ...]}`."""
    if not isinstance(payload, Mapping):
        return ProtocolParse(kind="invalid", reason="ПЛАНАР: ожидался объект с полем 'defects'")
    defects = payload.get("defects", [])
    if not isinstance(defects, list):
        return ProtocolParse(kind="invalid", reason="ПЛАНАР: 'defects' не список")

    total = 0
    counts_all: dict[str, int] = {}
    for item in defects:
        if not isinstance(item, Mapping):
            continue
        total += 1
        dtype = item.get("type")
        if dtype == "good":
            continue
        key = _defect_key(dtype)
        if key is _SKIP_DEFECT:
            logger.debug("Непригодный тип дефекта: %r", dtype)
            continue
        counts_all[key] = counts_all.get(key, 0) + 1
    return ProtocolParse(
        kind="defects", total=total, bad_all=sum(counts_all.values()), counts_all=counts_all)


def _parse_flat_list_payload(payload: Any) -> ProtocolParse:
    """Список 0/1: `0` — брак, всё остальное — не брак."""
    if not isinstance(payload, list):
        return ProtocolParse(kind="invalid", reason="ожидался список 0/1")
    bad = sum(1 for value in payload if value == 0)
    return ProtocolParse(
        kind="flat_list",
        total=len(payload),
        bad_all=bad,
        counts_all={"general_defect": bad} if bad else {},
    )


def _selected_cells(parse: ProtocolParse, selected_defect_types: Sequence[str] | None) -> int:
    """Сколько разных ячеек ТИР имеют хотя бы один выбранный тип дефекта."""
    selected = _canonical_selection(selected_defect_types)
    if selected is None:
        return parse.bad_all
    return sum(1 for types in parse.cell_types.values() if selected.intersection(types))


def _selected_counts(
    parse: ProtocolParse,
    selected_defect_types: Sequence[str] | None,
) -> dict[str, int]:
    """Счётчики только выбранных типов дефектов."""
    selected = _canonical_selection(selected_defect_types)
    if selected is None:
        # Пустой набор трактуется как "все типы"
        return dict(parse.counts_all)
    return {name: count for name, count in parse.counts_all.items() if name in selected}


# Кэш разбора содержимого: `(файл, mtime, размер) -> ProtocolParse`.
# Разбор не зависит от выбранных типов дефектов и переиспользуется всеми вызовами обновления экрана.
_parse_cache = JsonFileCache(max_entries=20_000)


def cached_protocol_parse(file_path: Path, payload: Any, workplace: str) -> ProtocolParse:
    """Разбор протокола с кэшированием по файлу."""
    return _parse_cache.get_or_load(
        file_path, lambda _path: interpret_protocol_payload(workplace, payload))


# Партии (batch.json / batch_statistics.json)

def _timestamp_from_name(name: str) -> datetime | None:
    """
    Дата из имени каталога или файла партии.

    Поддерживаются те же два  формата, что и в `parse_timestamp_from_folder_name`:
    `партия_17_2026-03-31_15-55-49` и `batch_20260831_065008`.
    """
    return parse_timestamp_from_folder_name(Path(name).stem)


_RETURNED_TRUE = {"true", "1", "yes", "да"}


def json_returned_flag(payload: Any) -> bool:
    """
    Флаг возврата с первого уровня JSON.

    `schema_version` 2 поля не содержит, у версии 3 оно может быть.
    Нет поля, `null` или ложь — возврата не было (`False`): такие данные идут
    на график первичной проверки. Истиной считается только явное `true` / `1`.
    """
    if not isinstance(payload, Mapping) or "returned" not in payload:
        return False
    value = payload["returned"]
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value == 1
    if isinstance(value, str):
        return value.strip().lower() in _RETURNED_TRUE
    return False


def json_operator(payload: Any) -> str | None:
    """
    Технолог с первого уровня JSON.

    Версия 2 поля не содержит, версия 3 может передать строку или `null`.
    Нет поля, `null` и пустая строка — `None`.
    """
    if not isinstance(payload, Mapping):
        return None
    value = payload.get("operator")
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _public_batch_info(parsed: Mapping[str, Any]) -> dict[str, Any]:
    """Словарь данных о партии для построения графиков и сводки, включающий флаг возврата."""
    return {
        "timestamp": parsed["timestamp"] or datetime.now(),
        "timestamp_source": parsed.get("timestamp_source", "started_at"),
        "total": parsed["total"],
        "defects_by_type": parsed["defects_by_type"],
        "bad_count": parsed["bad_count"],
        "cleanup_count": parsed["cleanup_count"],
        "returned": bool(parsed.get("returned")),
        "operator": parsed.get("operator"),
        # Фильтр технолога смотрит и на отдельные детали, не только на файл в целом.
        "parts": parsed.get("parts") or [],
    }


def parse_batch_json(
    file_path: str | Path,
    diagnostics: Diagnostics | None = None,
    fallback_timestamp: datetime | None = None,
) -> dict[str, Any] | None:
    """
    Выполняет разбор `batch.json` нового формата.

    Возвращает словарь с ключами timestamp/total/defects_by_type/bad_count/
    cleanup_count/parts либо None, если файл не прочитан.
    """
    data = _load_json_file(file_path, diagnostics)
    if data is None:
        return None
    # Диагностика схемы анализирует формат, но не влияет на чтение
    note_schema_issues(
        data, source=str(file_path), diagnostics=diagnostics, schema_name="batch.json")

    try:
        payload = ensure_mapping(data, where=f"batch.json {file_path}")
    except DataFormatError as exc:
        logger.warning("%s", exc)
        if diagnostics is not None:
            diagnostics.skip_item(file_path, "batch.json: корень не объект")
        return None

    timestamp: datetime | None = None
    started_at = payload.get("started_at")
    if started_at is not None:
        if not isinstance(started_at, str):
            logger.debug("started_at не строка в %s: %r", file_path, started_at)
        else:
            try:
                # fromisoformat не понимает суффикс 'Z' до Python 3.11
                timestamp = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
            except ValueError as exc:
                logger.info("Дата партии не разобрана в %s: %s", file_path, exc)

    timestamp_source = "started_at"
    if timestamp is None:
        # При битом или отсутствующем `started_at` дата и время берутся из имени
        # сначала каталога партии, затем самого файла: имя содержит datetime.
        # Текущее время остаётся только крайней мерой (если и имя не разобрано).
        path = Path(file_path)
        # Имя каталога партии (`batch_20260831_065008`, `партия_17_2026-03-31_15-55-49`),
        # затем имя самого файла — оба содержат дату и время.
        name_candidates = ((path.parent.name, "folder_name"), (path.stem, "file_name"))
        resolved = None
        for name, source in name_candidates:
            resolved = _timestamp_from_name(name)
            if resolved is not None:
                timestamp, timestamp_source = resolved, source
                break

        if resolved is None and fallback_timestamp is not None:
            timestamp, timestamp_source = fallback_timestamp, "folder_name"
            resolved = fallback_timestamp

        if resolved is None:
            timestamp = datetime.now()
            timestamp_source = "fallback_now"
            if diagnostics is not None:
                diagnostics.note(
                    "batch.json: дата партии не разобрана ни в started_at, ни в имени, "
                    "использовано текущее время"
                )
        elif diagnostics is not None:
            where = "каталога партии" if timestamp_source == "folder_name" else "файла"
            diagnostics.note(
                f"batch.json: started_at не разобран, дата взята из имени {where}"
            )

    counts = payload.get("counts")
    total = counts.get("total", 0) if isinstance(counts, Mapping) else 0
    if not isinstance(total, (int, float)) or isinstance(total, bool):
        logger.debug("counts.total не число в %s: %r", file_path, total)
        total = 0

    parts = payload.get("parts", [])
    if not isinstance(parts, list):
        logger.debug("parts не список в %s", file_path)
        parts = []

    defects_by_type: dict[str, int] = {}
    bad_count = 0
    cleanup_count = 0

    for part in parts:
        if not isinstance(part, Mapping):
            if diagnostics is not None:
                diagnostics.skip_item(file_path, "batch.json: элемент parts не объект")
            continue
        category = part.get("category")
        if category in ("BAD", "CLEANUP"):
            decision = part.get("decision", "unknown")
            if not isinstance(decision, str):
                decision = str(decision)
            # Варианты написания объединяются в одну категорию (DEFECT_ALIASES).
            decision = canonical_defect_name(decision)
            defects_by_type[decision] = defects_by_type.get(decision, 0) + 1
            if category == "BAD":
                bad_count += 1
            else:
                cleanup_count += 1

    return {
        "timestamp": timestamp,
        "timestamp_source": timestamp_source,
        "total": int(total),
        "defects_by_type": defects_by_type,
        "bad_count": bad_count,
        "cleanup_count": cleanup_count,
        "parts": parts,
        "returned": json_returned_flag(payload),
        "operator": json_operator(payload),
    }


def _parse_old_batch_payload(
    payload: Mapping[str, Any],
    source: Path,
    fallback_timestamp: datetime | None,
    diagnostics: Diagnostics | None,
) -> dict[str, Any]:
    """Общая часть разбора старого формата (`batch_statistics.json`)."""
    total = payload.get("total_checked", 0)
    if not isinstance(total, (int, float)) or isinstance(total, bool):
        logger.debug("total_checked не число в %s: %r", source, total)
        total = 0

    defects_by_type = payload.get("defects_by_type", {})
    if not isinstance(defects_by_type, Mapping):
        logger.debug("defects_by_type не объект в %s", source)
        defects_by_type = {}

    # Дата: переданное значение (имя каталога) -> имя источника -> текущее время.
    timestamp = fallback_timestamp or batch_fallback_timestamp(source)
    if timestamp is None:
        if diagnostics is not None:
            diagnostics.note(
                "batch_statistics.json: дата не распознана ни в имени, ни в started_at, "
                "использовано текущее время"
            )
        timestamp = datetime.now()

    bad_count = sum(
        value for value in defects_by_type.values()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    )
    return {
        "timestamp": timestamp,
        "timestamp_source": "folder_name" if fallback_timestamp else "file_name",
        "total": int(total),
        "defects_by_type": dict(defects_by_type),
        "bad_count": bad_count,
        "cleanup_count": 0,
        "returned": json_returned_flag(payload),
        "operator": json_operator(payload),
    }


def _get_batch_file_info(
    file_path: Path,
    fallback_timestamp: datetime | None,
    diagnostics: Diagnostics | None,
) -> dict[str, Any] | None:
    """
    Информация о партии из файла `batch_<дата>.json`.

    Формат определяется по содержимому: старый (`total_checked` /
    `defects_by_type`) или новый (`parts` / `counts` / `schema_version`).
    """
    data = _load_json_file(file_path, diagnostics)
    if data is None:
        return None

    fallback = fallback_timestamp or batch_fallback_timestamp(file_path)

    if isinstance(data, Mapping) and ("total_checked" in data or "defects_by_type" in data):
        note_schema_issues(
            data, source=str(file_path), diagnostics=diagnostics, schema_name="batch_statistics.json")
        return _parse_old_batch_payload(data, file_path, fallback, diagnostics)

    parsed = parse_batch_json(file_path, diagnostics, fallback)
    if parsed is None:
        return None
    return _public_batch_info(parsed)


def get_batch_info(
    batch_path: str | Path,
    fallback_timestamp: datetime | None = None,
    diagnostics: Diagnostics | None = None,
) -> dict[str, Any] | None:
    """
    Информация о партии. Поддерживаются:

    * каталог партии с `batch.json` (новый формат) или `batch_statistics.json` (старый);
    * файл `batch_<дата>.json` (партии КОНВЕЙЕР-7-x).

    Возвращает словарь статистики либо None, если данные не прочитаны.
    """
    batch_dir = Path(batch_path)

    if batch_dir.is_file():
        return _get_batch_file_info(batch_dir, fallback_timestamp, diagnostics)

    old_file = batch_dir / "batch_statistics.json"
    if old_file.exists():
        data = _load_json_file(old_file, diagnostics)
        if data is None:
            return None
        note_schema_issues(data, source=str(old_file), diagnostics=diagnostics)
        try:
            payload = ensure_mapping(data, where=f"batch_statistics.json {old_file}")
        except DataFormatError as exc:
            logger.warning("%s", exc)
            if diagnostics is not None:
                diagnostics.skip_item(old_file, "batch_statistics.json: корень не объект")
            return None

        # fallback_timestamp приходит от вызывающего (имя каталога партии);
        # если его нет — дата берётся из имени каталога/файла.
        return _parse_old_batch_payload(payload, batch_dir, fallback_timestamp, diagnostics)

    new_file = batch_dir / "batch.json"
    if new_file.exists():
        parsed = parse_batch_json(new_file, diagnostics, fallback_timestamp)
        if parsed is None:
            return None
        return _public_batch_info(parsed)

    return None


# Фильтры

def _timestamp_sort_key(record: Mapping[str, Any]) -> float:
    """
    Ключ сортировки, устойчивый к смеси naive/aware datetime.

    Для однородных данных порядок не меняется.
    """
    timestamp = record.get("timestamp")
    if not isinstance(timestamp, datetime):
        return float("inf")
    return timestamp.timestamp()


def filter_by_date_range(
    protocols_data: Sequence[Mapping[str, Any]],
    start_date,
    end_date,
) -> list[Mapping[str, Any]]:
    """
    Фильтрует протоколы по диапазону дат (включая границы).

    Если `start_date` и `end_date` не заданы, возвращает список как есть.
    Записи с некорректной меткой времени не отбрасываются без пометки:
    они пропускаются только в фильтре по датам и учтены в диагностике выше.
    """
    if not start_date and not end_date:
        return list(protocols_data)

    filtered: list[Mapping[str, Any]] = []
    for protocol in protocols_data:
        timestamp = protocol.get("timestamp")
        if not isinstance(timestamp, datetime):
            continue
        ts_date = timestamp.date()
        if start_date and ts_date < start_date or end_date and ts_date > end_date:
            continue
        filtered.append(protocol)
    return filtered


# Группировка по дням для графиков


def chart_bucket_step(selected_days: int, max_points: int = 40) -> int:
    """
    Шаг укрупнения графика в днях.

    Если выбранных дней не больше `max_points` — шаг 1 (точка на каждый день).
    Иначе шаг `k = ceil(selected_days / max_points)`: во сколько раз число
    выбранных дней больше `max_points` (с округлением вверх), столько дней
    складывается в одну точку. При этом число точек не превышает `max_points`.
    """
    if max_points <= 0:
        raise ValueError("max_points должен быть положительным")
    if selected_days <= max_points:
        return 1
    return math.ceil(selected_days / max_points)


def _record_day(record: Mapping[str, Any]) -> date | None:
    """Календарный день записи или None, если временная метка не распознана."""
    timestamp = record.get("timestamp")
    if isinstance(timestamp, datetime):
        return timestamp.date()
    if isinstance(timestamp, date):
        return timestamp
    return None


def group_records_by_day(
    records: Sequence[Mapping[str, Any]],
) -> dict[date, dict[str, Any]]:
    """
    Складывает записи по календарным дням.

    Несколько партий/файлов за один день дают одну дневную запись с суммой показателей.
    Дни без партий в результат не попадают — на графике они не отображаются.
    """
    daily: dict[date, dict[str, Any]] = {}
    for record in records:
        day = _record_day(record)
        if day is None:
            continue
        bucket = daily.setdefault(day, {"total": 0, "good": 0, "bad": 0, "cleanup": 0})
        bucket["total"] += record.get("total", 0) or 0
        bucket["good"] += record.get("good", 0) or 0
        bucket["bad"] += record.get("bad", 0) or 0
        bucket["cleanup"] += record.get("cleanup", 0) or 0
    return daily


def selected_days_count(
    daily: Mapping[date, Any],
    start_date,
    end_date,
) -> int:
    """
    Сколько дней выбрано через календари в диапазоне.

    При заданных обеих границах — длина диапазона в днях (включая границы).
    При одной границе — расстояние от неё до дальнего дня с данными. Без границ — число дней с данными.
    """
    if not daily:
        if start_date and end_date:
            return (end_date - start_date).days + 1
        return 0
    days = sorted(daily)
    if start_date and end_date:
        return (end_date - start_date).days + 1
    if start_date:
        return (days[-1] - start_date).days + 1
    if end_date:
        return (end_date - days[0]).days + 1
    return len(days)


def bucket_daily_records(
    daily: Mapping[date, Mapping[str, Any]],
    start_date,
    end_date,
    max_points: int = 40,
) -> list[dict[str, Any]]:
    """
    Укрупняет дневные суммы в точки графика.

    При шаге 1 каждая точка — один день с данными. При шаге `k > 1` дни складываются
    в календарные "корзины" по `k` дней, отсчитываемые от начала диапазона
    (или от первого дня с данными, если начало не задано);
    пустые корзины пропускаются. Метка точки — первый день корзины (datetime в полночь).
    """
    if not daily:
        return []
    days = sorted(daily)
    anchor = start_date if start_date else days[0]
    step = chart_bucket_step(selected_days_count(daily, start_date, end_date), max_points)

    buckets: dict[int, dict[str, Any]] = {}
    for day in days:
        index = (day - anchor).days // step
        bucket = buckets.setdefault(
            index, {"total": 0, "good": 0, "bad": 0, "cleanup": 0})
        sums = daily[day]
        bucket["total"] += sums.get("total", 0) or 0
        bucket["good"] += sums.get("good", 0) or 0
        bucket["bad"] += sums.get("bad", 0) or 0
        bucket["cleanup"] += sums.get("cleanup", 0) or 0

    return [
        {
            "timestamp": datetime.combine(
                anchor + timedelta(days=index * step), datetime.min.time()),
            **buckets[index],
        }
        for index in sorted(buckets)
    ]


# Обход данных рабочего места

def _workplace_dir(workplace: str) -> Path:
    """
    Каталог данных рабочего места.

    Имя проверяется как один сегмент пути: значение из `state.json` не может
    вывести чтение за пределы каталога данных, но при этом не требуется
    соответствие справочнику — новые рабочие места читаются.
    """
    base = data_root()
    if workplace in SPECIAL_WORKPLACES:
        try:
            return resolve_inside(base, workplace)
        except AppError as exc:
            logger.warning(
                "Недопустимое имя рабочего места %r (%s) — используется корневой каталог",
                workplace, exc,
            )
            return base
    return base


def _iter_batch_records(
    workplace: str,
    workplace_dir: Path,
    selected_defect_types: Sequence[str] | None,
    diagnostics: Diagnostics,
    operator: str | None = None,
) -> Iterator[dict[str, Any]]:
    """
    Записи по партиям рабочего места.

    Источники: файлы `batch_<дата>.json` в каталоге рабочего места
    и подкаталоги партий с `batch.json` / `batch_statistics.json`.
    """
    for source in batch_sources(workplace, workplace_dir):
        fallback_timestamp = batch_fallback_timestamp(source)
        if fallback_timestamp is None:
            diagnostics.note(f"партия {source.name}: дата из имени не распознана")

        batch_info = get_batch_info(source, fallback_timestamp, diagnostics)
        if batch_info is None:
            diagnostics.skip_file(source, "партия: нет данных партии")
            continue

        diagnostics.read()
        if not payload_has_operator(batch_info, operator):
            continue
        if batch_info.get("timestamp_source") == "fallback_now":
            # Если дата не найдена ни в started_at, ни в имени, запись переходит
            # в текущее время и может изменить попадание в период.
            diagnostics.note(
                f"партия {source.name}: дата не распознана ни в started_at, ни в имени"
            )
        defects_by_type = batch_info["defects_by_type"]
        selected = _canonical_selection(selected_defect_types)
        bad_selected = 0
        for defect_id, count in defects_by_type.items():
            name = _mapped_defect_name(defect_id)
            if selected is None or name in selected:
                bad_selected += count

        cleanup = batch_info["cleanup_count"]
        total_checked = batch_info["total"]
        good = total_checked - bad_selected - cleanup

        yield {
            "timestamp": batch_info["timestamp"],
            "timestamp_source": batch_info.get("timestamp_source", "started_at"),
            "total": total_checked,
            "good": good,
            "bad": bad_selected,
            "cleanup": cleanup,
            "returned": bool(batch_info.get("returned")),
            "defect_counts": {
                _mapped_defect_name(key): value
                for key, value in defects_by_type.items()
                if selected is None or _mapped_defect_name(key) in selected
            },
        }


def _iter_file_records(
    workplace: str,
    workplace_dir: Path,
    selected_defect_types: Sequence[str] | None,
    diagnostics: Diagnostics,
    operator: str | None = None,
) -> Iterator[dict[str, Any]]:
    """
    Записи пофайлово (раскладка графиков: `Протокол_*` и `JSON_Протокол_*`).

    Содержимое файла разбирается один раз (`cached_protocol_parse`) и переиспользуется сводкой.
    """
    for file_path in iter_files(workplace_dir):
        file_time = _parse_protocol_file_time(file_path.name, workplace)
        if file_time is None:
            diagnostics.skip_file(file_path, "имя файла не соответствует раскладке")
            continue

        payload = _read_payload(file_path, diagnostics)
        if payload is None:
            continue

        # Диагностика схемы фиксирует расхождения, не отклоняя файл.
        note_schema_issues(payload, source=str(file_path), diagnostics=diagnostics)
        if not payload_has_operator(payload, operator):
            continue

        parse = cached_protocol_parse(file_path, payload, workplace)
        if parse.kind == "invalid":
            diagnostics.skip_item(file_path, parse.reason or "содержимое не распознано")
            continue

        defect_counts = _selected_counts(parse, selected_defect_types)
        if parse.kind == "tir":
            # ТИР: "годные" считаются от всего брака, "брак" — только выбранные типы.
            bad_selected = _selected_cells(parse, selected_defect_types)
            good = parse.total - parse.bad_all
        elif parse.kind == "defects":
            bad_selected = sum(defect_counts.values())
            good = parse.total - bad_selected
            if good < 0:
                # Возможно только на несогласованных данных;
                # запись не отбрасывается, но случай фиксируется.
                diagnostics.note("ПЛАНАР: отрицательное число годных в файле")
                good = 0
        else:  # flat_list
            good = parse.total - parse.bad_all
            selected = _canonical_selection(selected_defect_types)
            if selected is not None and "general_defect" not in selected:
                # Брак в списках 0/1 учитывается только при выбранном типе "general_defect".
                bad_selected = 0
                defect_counts = {}
            else:
                bad_selected = parse.bad_all

        yield {
            "timestamp": file_time,
            "timestamp_source": "file_name",
            "total": parse.total,
            "good": good,
            "bad": bad_selected,
            "cleanup": 0,
            "returned": json_returned_flag(payload),
            "defect_counts": defect_counts,
        }


def _iter_workplace_records(
    workplace: str,
    selected_defect_types: Sequence[str] | None,
    diagnostics: Diagnostics | None = None,
    operator: str | None = None,
) -> Iterator[dict[str, Any]]:
    """
    Записи по инспекции для одного рабочего места.

    Порядок ветвей соответствует историческому: партии имеют приоритет над
    пофайловой раскладкой.
    """
    diagnostics = diagnostics or Diagnostics()
    workplace_dir = _workplace_dir(workplace)

    if not workplace_dir.is_dir():
        diagnostics.skip_file(workplace_dir, "каталог данных рабочего места не найден")
        return

    if workplace in BATCH_FIRST_WORKPLACES:
        yield from _iter_batch_records(
            workplace, workplace_dir, selected_defect_types, diagnostics, operator
        )
        return

    if workplace not in FILE_BASED_WORKPLACES:
        diagnostics.skip_file(workplace_dir, f"раскладка данных для {workplace} неизвестна")
        return

    yield from _iter_file_records(
        workplace, workplace_dir, selected_defect_types, diagnostics, operator
    )


# Публичный API

def _collect_chart_records(
    workplaces: Sequence[str],
    selected_defect_types: Sequence[str] | None,
    diagnostics: Diagnostics,
    operator: str | None = None,
) -> list[dict[str, Any]]:
    """Все записи графиков по выбранным рабочим местам, без фильтра дат."""
    records: list[dict[str, Any]] = []
    for workplace in workplaces:
        workplace_diagnostics = Diagnostics()
        records.extend(
            _iter_workplace_records(
                workplace, selected_defect_types, workplace_diagnostics, operator)
        )
        diagnostics.merge(workplace_diagnostics)
    return records


def _series_from_records(
    records: Sequence[Mapping[str, Any]],
    start_date,
    end_date,
    max_points: int,
    diagnostics: Diagnostics,
    *,
    returned: bool | None = None,
) -> tuple[list, list, list, list]:
    """
    Четыре списка графика из уже прочитанных записей.

    `returned=True`  — только партии/файлы с флагом возврата,
    `returned=False` — без флага или с `returned: false`,
    `returned=None`  — все записи.
    """
    if returned is not None:
        records = [record for record in records if bool(record.get("returned")) is returned]
    if not records:
        return [], [], [], []

    ordered = sorted(records, key=_timestamp_sort_key)
    filtered_data = filter_by_date_range(ordered, start_date, end_date)
    if any(_record_day(record) is None for record in filtered_data):
        # Записи без распознанной даты нельзя отнести к дню
        diagnostics.note("графики: записи без даты не отнесены ни к одному дню")
    daily = group_records_by_day(filtered_data)
    buckets = bucket_daily_records(daily, start_date, end_date, max_points)

    timestamps = [bucket["timestamp"] for bucket in buckets]
    good_counts = [bucket["good"] for bucket in buckets]
    # bad_counts включает зачистку
    bad_counts = [bucket["bad"] + bucket["cleanup"] for bucket in buckets]
    cleanup_counts = [bucket["cleanup"] for bucket in buckets]
    return timestamps, good_counts, bad_counts, cleanup_counts


def parse_protocols_for_charts(
    workplaces: Sequence[str],
    start_date,
    end_date,
    selected_defect_types: Sequence[str] | None,
    max_points: int = 40,
    diagnostics: Diagnostics | None = None,
    *,
    returned: bool | None = None,
    operator: str | None = None,
) -> tuple[list, list, list, list]:
    """
    Возвращает 4 списка:
        timestamps, good_counts, bad_counts, cleanup_counts

    Данные группируются по календарным дням, а не по файлам/партиям:
    несколько партий за один день складываются в одну точку, дни без партий
    на графике не отображаются. Если выбранных через календари дней больше
    `max_points`, точки укрупняются: раз в `k` дней, где
    `k = ceil(selected_days / max_points)` (см. `chart_bucket_step`).

    Метка точки — первый день точки (datetime в полночь). `bad_counts` включает зачистку.

    `returned` делит записи по полю первого уровня JSON:
    `True` — только возврат, `False` — первичная проверка
    (поля нет или оно ложно), `None` — все записи, как раньше.

    `operator` оставляет только файлы, в JSON которых указан этот технолог.
    Пустое значение — все файлы.
    """
    diagnostics = diagnostics or Diagnostics()
    records = _collect_chart_records(
        workplaces, selected_defect_types, diagnostics, operator)
    return _series_from_records(
        records, start_date, end_date, max_points, diagnostics, returned=returned)


def chart_series_by_return(
    workplaces: Sequence[str],
    start_date,
    end_date,
    selected_defect_types: Sequence[str] | None,
    max_points: int = 40,
    diagnostics: Diagnostics | None = None,
    operator: str | None = None,
) -> tuple[tuple[list, list, list, list], tuple[list, list, list, list]]:
    """
    Две четвёрки списков за один обход файлов: (первичная проверка, после возврата).

    При первичной проверке `returned` отсутствует или ложно. После возврата `returned` истинно.
    `operator` оставляет только файлы, в JSON которых указан этот технолог.
    """
    diagnostics = diagnostics or Diagnostics()
    records = _collect_chart_records(
        workplaces, selected_defect_types, diagnostics, operator)
    primary = _series_from_records(
        records, start_date, end_date, max_points, diagnostics, returned=False)
    after_return = _series_from_records(
        records, start_date, end_date, max_points, diagnostics, returned=True)
    return primary, after_return


def _iter_operator_values(payload: Any) -> Iterator[str]:
    """
    Непустые строки `operator` из корня файла и по отдельным деталям.

    Поддерживает два уровня вложенности. `null` и пустая строка —
    не имя (operator по умолчанию None). Массив `operators` не читается.
    """
    if not isinstance(payload, Mapping):
        return
    top = json_operator(payload)
    if top:
        yield top
    parts = payload.get("parts")
    if not isinstance(parts, list):
        return
    for item in parts:
        if not isinstance(item, Mapping):
            continue
        name = json_operator(item)
        if name:
            yield name


def payload_has_operator(payload: object, operator: str | None) -> bool:
    """
    Файл входит в выбор конкретного технолога, если имя есть в его JSON.

    `None` и пустая строка — "Все": ограничение не применяется. Сравнение точное,
    после той же нормализации, что и у пунктов списка. Достаточно совпадения
    на корне или в любом элементе `parts`.
    """
    if operator is None or not str(operator).strip():
        return True
    target = str(operator).strip()
    return any(name == target for name in _iter_operator_values(payload))


def collect_operator_names(root: Path | None = None) -> list[str]:
    """
    Уникальные значения поля `operator` по всем JSON каталога данных.

    Имена сортируются без учёта регистра. Поле `operators` (массив) само по
    себе не читается — только ключ `operator`, в том числе внутри `parts`.
    Битый файл пропускается и не роняет сбор списка.
    """
    base = data_root() if root is None else root
    if not base.is_dir():
        return []
    names: set[str] = set()
    scanned = 0
    # os.walk не следует symlink-каталогам (followlinks=False). rglob за ними
    # ходит и на цикле ссылок не возвращает управление — окно при этом не появляется.
    logger.info("Сбор имён технологов: %s", base)
    for dirpath, _dirnames, filenames in os.walk(base, followlinks=False):
        for filename in filenames:
            if not filename.endswith(".json") or filename.startswith("."):
                continue
            path = Path(dirpath) / filename
            if not path.is_file():
                continue
            scanned += 1
            if scanned == 1 or scanned % 500 == 0:
                # Реже, чем на каждый файл: каталог бывает на тысячи JSON.
                logger.info("Сбор имён технологов: просмотрено файлов %s", scanned)
            payload = _load_json_file(path)
            if payload is None:
                continue
            names.update(_iter_operator_values(payload))
    logger.info(
        "Сбор имён технологов завершён: файлов %s, имён %s", scanned, len(names))
    return sorted(names, key=str.casefold)


@dataclass(frozen=True)
class StatisticsEntry:
    """
    Единица агрегации: одна партия или один файл статистики.

    Этот тип — "единственный источник" цифр сводки: и `get_statistics_for_period`, и
    `get_all_defect_counts` считают по одному и тому же обходу. Поле `counts` содержит все типы
    дефектов файла без фильтрации: фильтр по выбранным типам применяется один раз, при суммировании.
    """

    total: int
    cleanup: int
    counts: Mapping[str, int]
    source: str
    timestamp: datetime | None = None


def iter_statistics_entries(
    workplaces: Sequence[str],
    start_date,
    end_date,
    diagnostics: Diagnostics | None = None,
    operator: str | None = None,
) -> Iterator[StatisticsEntry]:
    """
    Единый обход данных для агрегатов.

    Правила обхода:
    * рабочие места из `STATISTICS_BATCH_WORKPLACES` читаются только как
      партии (подкаталоги с `batch.json`/`batch_statistics.json`);
    * остальные — пофайлово, с сопоставлением имени по `_parse_statistics_file_time`;
    * ПЛАНАР: `total = len(defects)`, дефекты — по типам;
    * списки 0/1: `total = len(payload)`, брак — только значение `0`
      (категория `general_defect`).

    Запись без распознанной даты в период не отбрасывается.
    Расхождения и пропуски фиксируются в `diagnostics`, но не меняют цифры.
    `operator` оставляет только файлы, в JSON которых указан этот технолог.
    """
    diagnostics = diagnostics or Diagnostics()

    for workplace in workplaces:
        workplace_dir = _workplace_dir(workplace)

        if not workplace_dir.is_dir():
            diagnostics.skip_file(workplace_dir, "каталог данных рабочего места не найден")
            continue

        if workplace in STATISTICS_BATCH_WORKPLACES or \
                workplace in STATISTICS_BATCH_FILE_WORKPLACES:
            for entry in _iter_batch_entries(
                    batch_sources(workplace, workplace_dir), diagnostics, operator):
                if _entry_in_period(entry, start_date, end_date):
                    yield entry
            continue

        if workplace in PROTOCOL_FOLDER_WORKPLACES and \
                workplace not in STATISTICS_PROTOCOL_FOLDER_WORKPLACES:
            # Агрегаты не сопоставляют файлы `Протокол_*` для этих рабочих мест (ТИР-017-x).
            # Цифры не меняются, но случай фиксируется.
            diagnostics.note(
                f"агрегаты: файлы 'Протокол_*' рабочего места {workplace} "
                f"не учитываются историческим правилом (PLAN §6.2, п. 6.8)"
            )

        for entry in _iter_statistics_file_entries(
                workplace, workplace_dir, diagnostics, operator):
            if _entry_in_period(entry, start_date, end_date):
                yield entry


def batch_sources(workplace: str, workplace_dir: Path) -> list[Path]:
    """
    Источники партий рабочего места в порядке чтения.

    * `КОНВЕЙЕР-7-x`:
        файлы `batch_<дата>.json` в каталоге рабочего места, затем — подкаталоги партий, если есть;
    * остальные: только подкаталоги партий.
    """
    sources: list[Path] = []
    if workplace in BATCH_FILE_WORKPLACES:
        sources.extend(batch_files(workplace_dir))
    sources.extend(iter_child_dirs(workplace_dir))
    return sources


def _entry_in_period(
    entry: StatisticsEntry,
    start_date,
    end_date,
) -> bool:
    """
    Проверка попадания записи в период.

    Запись без даты считается попадающей в период.
    """
    if entry.timestamp is None:
        return True
    entry_date = entry.timestamp.date()
    if start_date and entry_date < start_date:
        return False
    if end_date and entry_date > end_date:
        return False
    return True


def _iter_batch_entries(
    sources: Sequence[Path],
    diagnostics: Diagnostics,
    operator: str | None = None,
) -> Iterator[StatisticsEntry]:
    """
    Партии рабочего места: подкаталоги с `batch.json` (новый) или
    `batch_statistics.json` (старый) и файлы `batch_<дата>.json`.
    """
    for source in sources:
        fallback_timestamp = batch_fallback_timestamp(source)
        batch_info = get_batch_info(source, fallback_timestamp, diagnostics)
        if batch_info is None:
            diagnostics.skip_file(source, "партия: нет данных партии")
            continue
        diagnostics.read()

        if not payload_has_operator(batch_info, operator):
            continue
        yield StatisticsEntry(
            total=batch_info["total"],
            cleanup=batch_info["cleanup_count"],
            counts={
                _mapped_defect_name(defect_id): count
                for defect_id, count in batch_info["defects_by_type"].items()
            },
            source=str(source),
            timestamp=batch_info["timestamp"],
        )


def _iter_statistics_file_entries(
    workplace: str,
    workplace_dir: Path,
    diagnostics: Diagnostics,
    operator: str | None = None,
) -> Iterator[StatisticsEntry]:
    """Файлы статистики рабочего места без партий."""
    matched_files = 0
    for file_path in iter_files(workplace_dir):
        file_time = _parse_statistics_file_time(file_path.name, workplace)
        if file_time is None:
            continue
        matched_files += 1

        payload = _read_payload(file_path, diagnostics)
        if payload is None:
            continue

        note_schema_issues(payload, source=str(file_path), diagnostics=diagnostics)
        if not payload_has_operator(payload, operator):
            continue

        # Тот же разбор, что и у графиков (кэш общий): цифры не могут разойтись.
        parse = cached_protocol_parse(file_path, payload, workplace)
        if parse.kind == "invalid":
            diagnostics.skip_item(file_path, parse.reason or "содержимое не распознано")
            continue

        yield StatisticsEntry(
            total=parse.total,
            cleanup=0,
            counts=parse.counts_all,
            source=str(file_path),
            timestamp=file_time,
        )

    if matched_files == 0 and any(path.is_dir() for path in workplace_dir.iterdir()):
        # Данные лежат партиями, а сводная статистика их не читает.
        # Не исправляет (это изменило бы цифры), но сообщает.
        diagnostics.note(
            f"агрегаты: в {workplace} данные лежат в подкаталогах партий, "
            f"которые сводная статистика не учитывает."
        )


def summarize_statistics(
    workplaces: Sequence[str],
    start_date,
    end_date,
    selected_defect_types: Sequence[str] | None,
    diagnostics: Diagnostics | None = None,
    operator: str | None = None,
) -> tuple[int, int, int, int, dict[str, int]]:
    """
    Сводка по единому обходу: (total, good, defective, cleanup, defect_counts).

    `selected_defect_types=None` означает "все типы" (для списка чекбоксов).
    """
    total_all = defective_all = cleanup_all = 0
    defect_counts: dict[str, int] = {}

    selected = _canonical_selection(selected_defect_types)
    for entry in iter_statistics_entries(
            workplaces, start_date, end_date, diagnostics, operator):
        total_all += entry.total
        cleanup_all += entry.cleanup
        for name, count in entry.counts.items():
            if selected is not None and name not in selected:
                continue
            defective_all += count
            defect_counts[name] = defect_counts.get(name, 0) + count

    good_all = total_all - defective_all - cleanup_all
    return total_all, good_all, defective_all, cleanup_all, defect_counts


def get_statistics_for_period(
    workplaces: Sequence[str],
    start_date,
    end_date,
    selected_defect_types: Sequence[str],
    diagnostics: Diagnostics | None = None,
    operator: str | None = None,
) -> tuple[int, int, int, int, dict[str, int]]:
    """
    Агрегированная статистика за период по выбранным рабочим местам.

    Возвращает (total, good, defective, cleanup, defect_counts).
    Тонкая обёртка над единым обходом `iter_statistics_entries`.
    `operator` оставляет только файлы, в JSON которых указан этот технолог.
    """
    return summarize_statistics(
        workplaces, start_date, end_date, selected_defect_types, diagnostics, operator
    )


def get_all_defect_counts(
    workplaces: Sequence[str],
    start_date,
    end_date,
    diagnostics: Diagnostics | None = None,
    operator: str | None = None,
) -> dict[str, int]:
    """
    Все типы дефектов за период без фильтрации по выбранным (для списка чекбоксов).

    Обход — тот же, что и у `get_statistics_for_period`.
    """
    _total, _good, _defective, _cleanup, counts = summarize_statistics(
        workplaces, start_date, end_date, None, diagnostics, operator
    )
    return counts
