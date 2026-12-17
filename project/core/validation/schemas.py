"""
Диагностические схемы `jsonschema` для входных данных.

Схемы описывают наблюдаемый формат, но не являются обязательным условием.
Ни один файл не отклоняется из-за несоответствия схеме — расхождения только фиксируются
(лог, счётчики, сводка в UI), чтобы искажения не оставались незамеченными.

Поэтому:
* `required` не задаётся — отсутствие поля обрабатывается так же, как раньше;
* `additionalProperties` не ограничивается — новые поля поставщика допустимы;
* типы описываются мягко (`number` там, где приходит `int` или `float`).

Схемы можно отключить переменной окружения `ANALYTICS_SCHEMA_DIAGNOSTICS=0`.
"""

from __future__ import annotations

import itertools
import logging
import os
import threading
from typing import Any, Mapping

from jsonschema import Draft202012Validator

from project.core.cache import JsonFileCache

logger = logging.getLogger(__name__)

# Диагностика схем работает выборочно и с кэшем результата:

# сколько первых элементов массива проверяется в одном файле;
MAX_ITEMS_CHECKED = int(os.environ.get("ANALYTICS_SCHEMA_MAX_ITEMS", "50"))
# каждый какой файл проверяется по схеме (0 или 1 — проверять все).
# На тысячах файлов проверять каждый 25-й уже заметно; сотня сохраняет выборку.
EVERY_N_TH_IS_CHECKED = int(os.environ.get("ANALYTICS_SCHEMA_EVERY_N", "100"))
# Сколько замечаний схемы писать в консоль за процесс.
_SCHEMA_LOG_LIMIT = 30
_schema_logs_emitted = 0


def _diagnostics_enabled() -> bool:
    return os.environ.get("ANALYTICS_SCHEMA_DIAGNOSTICS", "1") not in ("0", "false", "False")


# Пропускать ли проверку этого файла по счётчику.
_counter_lock = threading.Lock()
_counter = itertools.count()


def _should_check(source: str) -> bool:
    """Выборочность: проверяем каждый `EVERY_N_TH_IS_CHECKED`-й файл."""
    if EVERY_N_TH_IS_CHECKED <= 1:
        return True
    with _counter_lock:
        index = next(_counter)
    return index % EVERY_N_TH_IS_CHECKED == 0


# Результат проверки файла кэшируется по (путь, mtime, размер):
# три прохода обновления экрана не проверяют один и тот же файл трижды.
_issues_cache = JsonFileCache(max_entries=10_000)


def _looks_like_file(source: str) -> bool:
    return source.endswith(".json")


BATCH_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "batch.json (schema_version 2 и 3)",
    "type": "object",
    "properties": {
        # 2 и 3 одинаково допустимы. Отличие только в operator и returned:
        # их может не быть (версия 2) — это не ошибка.
        "schema_version": {"type": "number"},
        # То же значение иногда приходит полем json_schema.
        "json_schema": {"type": ["number", "string"]},
        "batch_id": {"type": "string"},
        "started_at": {"type": "string"},
        # Нет поля или null: returned считается False, operator — None.
        "returned": {"type": ["boolean", "null"]},
        "operator": {"type": ["string", "null"]},
        "operators": {"type": "array", "items": {"type": "string"}},
        "counts": {
            "type": "object",
            "properties": {
                "total": {"type": "number"},
                "good": {"type": "number"},
                "bad": {"type": "number"},
                "cleanup": {"type": "number"},
            },
        },
        "parts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "part_id": {"type": ["number", "string", "null"]},
                    "category": {"type": ["string", "null"]},
                    "decision": {"type": ["string", "null"]},
                    "operator": {"type": ["string", "null"]},
                },
            },
        },
    },
}

BATCH_STATISTICS_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "batch_statistics.json (старый формат)",
    "type": "object",
    "properties": {
        "total_checked": {"type": "number"},
        "defects_by_type": {"type": "object"},
    },
}

DEFECTS_PROTOCOL_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Протокол с полем defects (ТИР / ПЛАНАР)",
    "type": "object",
    "properties": {
        "schema_version": {"type": "number"},
        "json_schema": {"type": ["number", "string"]},
        "returned": {"type": ["boolean", "null"]},
        "operator": {"type": ["string", "null"]},
        "defects": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "cell_number": {"type": ["number", "string", "null"]},
                    "type": {"type": ["string", "number", "null"]},
                },
            },
        },
    },
}

FLAT_LIST_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Список 0/1 (КОНВЕЙЕР-7, КАТАМАРАН, БКВП)",
    "type": "array",
    "items": {"type": ["number", "string", "boolean", "null"]},
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "batch.json": BATCH_SCHEMA,
    "batch_statistics.json": BATCH_STATISTICS_SCHEMA,
    "протокол defects": DEFECTS_PROTOCOL_SCHEMA,
    "список 0/1": FLAT_LIST_SCHEMA,
}

# Готовые валидаторы создаются один раз: создание на каждый файл заметно дороже.
_VALIDATORS: dict[str, Draft202012Validator] = {
    name: Draft202012Validator(schema) for name, schema in SCHEMAS.items()
}


def detect_format(payload: Any) -> str:
    """Определяет схему-описание по структуре данных."""
    if isinstance(payload, list):
        return "список 0/1"
    if isinstance(payload, Mapping):
        if "parts" in payload or "counts" in payload:
            return "batch.json"
        if "total_checked" in payload or "defects_by_type" in payload:
            return "batch_statistics.json"
        if "defects" in payload:
            return "протокол defects"
        # Версия 2/3 без parts и defects — всё равно партия, не "неизвестный формат".
        if "schema_version" in payload or "json_schema" in payload:
            return "batch.json"
    return "неизвестный формат"


def collect_schema_issues(
    payload: Any,
    *,
    source: str,
    schema_name: str | None = None,
) -> list[str]:
    """
    Полная проверка данных по схеме. Не бросает исключений и не влияет на чтение.
    Вызывается явно (тесты, инструменты); путь чтения по умолчанию использует
    `note_schema_issues` с выборкой и кэшем.
    """
    if not _diagnostics_enabled():
        return []

    name = schema_name or detect_format(payload)
    validator = _VALIDATORS.get(name)
    if validator is None:
        return [f"{source}: неизвестный формат данных (схема не описана)"]

    target, truncated = _sample_payload(payload)
    issues: list[str] = []
    # Сообщение jsonschema — repr всего несовпавшего значения. У schema 3 в таком поле лежат
    # массивы измерений: одна строка лога становится сотнями мегабайт, консоль "не пишется",
    # колесо крутится. В журнал идёт только путь и имя проверки, не само значение.
    for error in validator.iter_errors(target):
        path = "/".join(str(part) for part in list(error.path)[:8]) or "<root>"
        kind = error.validator or "schema"
        issues.append(f"{source}: [{name}] {path}: {kind}")
        if len(issues) >= 20:
            issues.append(f"{source}: [{name}] дальнейшие замечания схемы не пишутся")
            break
    if truncated:
        issues.append(f"{source}: [{name}] проверены первые {MAX_ITEMS_CHECKED} элементов")
    return issues


def _sample_payload(payload: Any) -> tuple[Any, bool]:
    """
    Ужимает данные перед проверкой схемы.

    Проверяется начало структуры, не весь файл.
    """
    budget = [400]
    shrunk, truncated = _shrink_for_schema(payload, budget, depth_left=6)
    return shrunk, truncated or budget[0] <= 0


def _shrink_for_schema(value: Any, budget: list[int], depth_left: int) -> tuple[Any, bool]:
    """Копия значения с ограничением ширины, глубины и длины строк."""
    if budget[0] <= 0:
        return None, True
    budget[0] -= 1
    if isinstance(value, str):
        if len(value) > 180:
            return value[:180], True
        return value, False
    if isinstance(value, list):
        truncated = len(value) > MAX_ITEMS_CHECKED or depth_left <= 0
        if depth_left <= 0:
            return [], True
        items = []
        for item in value[:MAX_ITEMS_CHECKED]:
            if budget[0] <= 0:
                truncated = True
                break
            child, child_cut = _shrink_for_schema(item, budget, depth_left - 1)
            truncated = truncated or child_cut
            items.append(child)
        return items, truncated
    if isinstance(value, Mapping):
        truncated = len(value) > MAX_ITEMS_CHECKED or depth_left <= 0
        if depth_left <= 0:
            return {}, True
        shrunk: dict[Any, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= MAX_ITEMS_CHECKED or budget[0] <= 0:
                truncated = True
                break
            child, child_cut = _shrink_for_schema(item, budget, depth_left - 1)
            truncated = truncated or child_cut
            shrunk[key] = child
        return shrunk, truncated
    return value, False


def _cached_issues(payload: Any, source: str, schema_name: str) -> list[str]:
    """Проверка файла с кэшированием по `(путь, mtime, размер)`."""
    if not _looks_like_file(source):
        return collect_schema_issues(payload, source=source, schema_name=schema_name)
    try:
        issues: list[str] = _issues_cache.get_or_load(
            source,
            lambda path: collect_schema_issues(payload, source=source, schema_name=schema_name),
        )
        return issues
    except OSError:      # pragma: no cover - защита от неожиданностей ФС
        return collect_schema_issues(payload, source=source, schema_name=schema_name)


def _log_schema_issues(issues: list[str]) -> None:
    """В консоль — не больше `_SCHEMA_LOG_LIMIT` строк за процесс."""
    global _schema_logs_emitted
    if not issues:
        return
    for issue in issues:
        if _schema_logs_emitted >= _SCHEMA_LOG_LIMIT:
            logger.debug("Схема: %s", issue)
            continue
        logger.info("Схема: %s", issue)
        _schema_logs_emitted += 1
        if _schema_logs_emitted == _SCHEMA_LOG_LIMIT:
            logger.info(
                "Дальнейшие замечания схемы не пишутся в консоль: файлов может быть тысячи")


def note_schema_issues(
    payload: Any,
    *,
    source: str,
    diagnostics: Any | None = None,
    schema_name: str | None = None,
) -> list[str]:
    """
    Диагностика схемы в горячем пути чтения файлов.

    Отличия от `collect_schema_issues` (и причина, по которой они разделены):

    * определение формата (дешёвое) выполняется всегда — неизвестная структура
      данных по-прежнему фиксируется, как и раньше;
    * дорогая проверка по схеме идёт выборочно (`EVERY_N_TH_IS_CHECKED`) и кэшируется по файлу:
    три прохода обновления экрана не проверяют одни и те же файлы трижды.
    * замечания пишутся в лог и в диагностику, но никогда не отклоняют файл.
    """
    if not _diagnostics_enabled():
        return []

    name = schema_name or detect_format(payload)
    if name not in _VALIDATORS:
        issues = [f"{source}: неизвестный формат данных (схема не описана)"]
    elif not _should_check(source):
        issues = []
    else:
        issues = _cached_issues(payload, source, name)

    _log_schema_issues(issues)
    if diagnostics is not None and issues:
        for _ in issues:
            diagnostics.note("расхождение со схемой данных")
    return issues
