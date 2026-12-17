"""
Чтение и запись JSON-файлов.

Читает без жёсткого требования к версии схемы данных,
отсутствие данных и ошибки журналируются. Запись атомарная (temp + `os.replace`).
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from project.core.errors import (
    DataFileError,
    DataFormatError,
    DataSourceError,
    EmptyFile,
)

# Повторы чтения для Windows-окна подмены файла при `os.replace`.
_READ_RETRY_ATTEMPTS = 5
_READ_RETRY_DELAY = 0.01

# Значение предельного уровня вложенности и размера JSON настраивается перед развёртыванием.
DEFAULT_MAX_BYTES = 256 * 1024 * 1024
MAX_JSON_DEPTH = 512

# Порядок важен: utf-8-sig (BOM) → utf-8 -> cp1251 (русский Windows).
ALLOWED_ENCODINGS: tuple[str, ...] = ("utf-8-sig", "utf-8", "cp1251")

# Исключения оставлены в виде псевдонимов, чтобы существующие импорты
# `from project.core.io.json_io import ...` работали.
__all__ = ["read_json", "read_json_or_none", "atomic_write_json", "ensure_mapping",
           "ensure_list", "decode_bytes", "depth", "EmptyFile", "DataFileError",
           "DataFormatError", "DEFAULT_MAX_BYTES", "ALLOWED_ENCODINGS", "MAX_JSON_DEPTH"]

logger = logging.getLogger(__name__)

_write_lock = threading.RLock()


def decode_bytes(raw: bytes) -> str:
    """Декодирует содержимое файла, перебирая разрешённые кодировки."""
    last_error: Exception | None = None
    for encoding in ALLOWED_ENCODINGS:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError as exc:      # пробует следующую кодировку
            last_error = exc
    raise DataFormatError(
        f"Не удалось определить кодировку файла (пробовали: {', '.join(ALLOWED_ENCODINGS)})"
    ) from last_error


def depth(obj: Any, level: int = 0) -> int:
    """
    Максимальная глубина вложенности структуры файла.

    Обход итеративный и прекращается, как только глубина выше предела:
    на тысячах широких файлов рекурсия по каждому числу измерения не нужна.
    """
    if not isinstance(obj, (dict, list)):
        return level
    max_level = level
    stack: list[tuple[Any, int]] = [(obj, level)]
    while stack:
        node, node_level = stack.pop()
        if node_level > max_level:
            max_level = node_level
            if max_level > MAX_JSON_DEPTH:
                return max_level
        child_level = node_level + 1
        children = node.values() if isinstance(node, dict) else node
        for child in children:
            if isinstance(child, (dict, list)):
                if child_level > MAX_JSON_DEPTH:
                    return child_level
                stack.append((child, child_level))
            elif child_level > max_level:
                max_level = child_level
                if max_level > MAX_JSON_DEPTH:
                    return max_level
    return max_level


def read_json(
    path: Path | str,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    retry_attempts: int = _READ_RETRY_ATTEMPTS,
    retry_delay: float = _READ_RETRY_DELAY,
) -> Any:
    """
    Читает JSON-файл максимально терпимо.

    Возвращает данные "как есть" (словарь, список, число, строку) —
    точное соответствие версии схемы данных не является условием чтения.

    Отсутствие файла и переполнение по размеру определяются сразу; кратковременные отказы
    доступа (Windows: файл в этот момент подменяется записью через `os.replace`)
    пережидаются — см. `_read_bytes_tolerant`.

    Бросает:
        DataFileError   — файла нет, нет прав, файл больше настроенного предела;
        EmptyFile       — файл пуст (это «нет данных»);
        DataFormatError — содержимое не разбирается (битый JSON, глубина, кодировка).
    """
    path = Path(path)
    raw = _read_bytes_tolerant(
        path, max_bytes=max_bytes, attempts=retry_attempts, delay=retry_delay)

    text = decode_bytes(raw)

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DataFormatError(f"Некорректный JSON: {path} ({exc})") from exc
    except RecursionError as exc:
        raise DataFormatError(f"Слишком глубокая вложенность JSON: {path}") from exc

    if depth(data) > MAX_JSON_DEPTH:
        raise DataFormatError(f"Вложенность выше предела {MAX_JSON_DEPTH}: {path}")
    return data


def _read_bytes_tolerant(
    path: Path,
    *,
    max_bytes: int,
    attempts: int = _READ_RETRY_ATTEMPTS,
    delay: float = _READ_RETRY_DELAY,
) -> bytes:
    """
    Читает файл, пережидая кратковременную блокировку.

    На Windows запись состояния выполняется через `os.replace`: в момент подмены
    файла параллельный читатель может получить `PermissionError` ("файл занят")
    или `FileNotFoundError`. Это окно длится миллисекунды, поэтому несколько коротких
    повторов решают проблему, не меняя ни одного прочитанного ранее файла.

    Отсутствующий файл и превышение размера ошибками не считаются повторяемыми:
    они возвращаются вызывающему коду сразу.
    """
    last_error: OSError | None = None
    for attempt in range(max(1, attempts)):
        if attempt:
            time.sleep(delay * attempt)
        try:
            stat = os.stat(path)               # stat, а не lstat: симлинки допустимы
        except FileNotFoundError as exc:
            raise DataFileError(f"Файл недоступен: {path} ({exc})") from exc
        except PermissionError as exc:          # окно подмены файла — подождём
            last_error = exc
            continue
        except OSError as exc:
            raise DataFileError(f"Файл недоступен: {path} ({exc})") from exc

        if not os.path.isfile(path):
            raise DataFileError(f"Ожидался файл, получено иное: {path}")
        if stat.st_size == 0:
            raise EmptyFile(f"Файл пуст: {path}")
        if stat.st_size > max_bytes:
            raise DataFileError(
                f"Файл больше настроенного предела ({stat.st_size} Б > {max_bytes} Б): {path}")

        try:
            return path.read_bytes()
        except (FileNotFoundError, PermissionError) as exc:
            last_error = exc
            continue
        except OSError as exc:
            raise DataFileError(f"Не удалось прочитать файл: {path} ({exc})") from exc

    raise DataFileError(f"Не удалось прочитать файл: {path} ({last_error})") from last_error


def read_json_or_none(
    path: Path | str,
    *,
    on_error: str = "warning",
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> Any | None:
    """
    "Мягкий" вариант чтения: при любой проблеме возвращает None.

    Используется там, где отсутствие файла — нормальная ситуация. Причина не теряется:
    её логирует ядро, а вызывающий код может передать диагностику в `Diagnostics`.
    """
    try:
        return read_json(path, max_bytes=max_bytes)
    except DataSourceError as exc:                 # DataFileError | DataFormatError
        getattr(logger, "debug" if isinstance(exc, EmptyFile) else on_error)("%s", exc)
        return None


def ensure_mapping(data: Any, *, where: str) -> dict[str, Any]:
    """
    Проверяет форму данных перед обращением к `.get()`/.items().
    Форма не меняется: это защита от падения на неожиданном JSON, а не фильтр.
    """
    if not isinstance(data, dict):
        raise DataFormatError(
            f"{where}: ожидался объект JSON, получено {type(data).__name__}")
    return data


def ensure_list(data: Any, *, where: str) -> list[Any]:
    """См. `ensure_mapping`."""
    if not isinstance(data, list):
        raise DataFormatError(
            f"{where}: ожидался список JSON, получено {type(data).__name__}")
    return data


def atomic_write_json(
    path: Path | str,
    data: Any,
    *,
    ensure_ascii: bool = True,
    indent: int = 4,
    max_attempts: int = 10,
    retry_delay: float = 0.01,
) -> None:
    """
    Атомарно записывает JSON: временный файл -> `os.replace`.

    Читатель видит либо старую, либо новую версию файла, но никогда — усечённую.

    Формат сериализации сохранён как в исходном коде (`indent=4`, `ensure_ascii=True`),
    чтобы уже развёрнутые экземпляры оставались совместимыми.

    `max_attempts` и `retry_delay` — повторные попытки для Windows: там
    `os.replace` может кратковременно падать (`PermissionError`), если файл
    в этот момент открыт читателем. Повторы с небольшой паузой закрывают это
    окно; на Linux/macOS первая же попытка успешна, поведение не меняется.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    with _write_lock:
        last_error: OSError | None = None
        attempts = max(1, max_attempts)
        for attempt in range(attempts):
            if attempt:
                time.sleep(retry_delay * attempt)      # окно на закрытие файла читателем
            handle, tmp_name = tempfile.mkstemp(
                dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
            )
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as stream:
                    json.dump(data, stream, ensure_ascii=ensure_ascii, indent=indent)
                    stream.flush()
                    os.fsync(stream.fileno())
                _copy_mode(path, tmp_name)
                os.replace(tmp_name, path)     # атомарная подмена
                return
            except OSError as exc:
                last_error = exc
                with contextlib.suppress(OSError):
                    os.unlink(tmp_name)
                if attempt + 1 < attempts:
                    logger.warning(
                        "Запись %s не удалась (%s), повтор %s/%s",
                        path, type(exc).__name__, attempt + 2, attempts)
        raise DataFileError(f"Не удалось записать файл: {path} ({last_error})")


def _copy_mode(source: Path, target: str) -> None:
    """Сохраняет права доступа существующего файла (если он был)."""
    try:
        os.chmod(target, os.stat(source).st_mode & 0o777)
    except OSError:
        pass
