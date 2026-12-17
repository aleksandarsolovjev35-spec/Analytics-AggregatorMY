"""
Тесты безопасного слоя ввода-вывода: чтение, атомарная запись, пути.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from project.core.errors import DataFileError, DataFormatError, EmptyFile, ValidationError
from project.core.io.json_io import (
    atomic_write_json,
    ensure_list,
    ensure_mapping,
    read_json,
    read_json_or_none,
)
from project.core.io.paths import iter_files, resolve_inside, validate_segment

# Чтение


def test_read_json_accepts_all_supported_encodings(tmp_path):
    payload = {"defects": [{"type": "Стекло"}]}
    text = json.dumps(payload, ensure_ascii=False)

    paths = {}
    for name, encoding in (("utf8", "utf-8"), ("bom", "utf-8-sig"), ("cp1251", "cp1251")):
        path = tmp_path / f"{name}.json"
        path.write_bytes(text.encode(encoding))
        paths[name] = path

    for path in paths.values():
        assert read_json(path) == payload


def test_read_json_raises_typed_errors(tmp_path):
    empty = tmp_path / "empty.json"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(EmptyFile):
        read_json(empty)

    broken = tmp_path / "broken.json"
    broken.write_text('{"total": ', encoding="utf-8")
    with pytest.raises(DataFormatError):
        read_json(broken)

    missing = tmp_path / "нет.json"
    with pytest.raises(DataFileError):
        read_json(missing)

    deep = tmp_path / "deep.json"
    deep.write_text("[" * 200_000 + "]" * 200_000, encoding="utf-8")
    with pytest.raises(DataFormatError):
        read_json(deep)


def test_read_json_respects_size_limit(tmp_path):
    path = tmp_path / "big.json"
    path.write_text(json.dumps({"payload": "x" * 5000}), encoding="utf-8")
    with pytest.raises(DataFileError):
        read_json(path, max_bytes=100)


def test_read_json_returns_structure_as_is(tmp_path):
    """Соответствие схеме данных не является условием: список/строка возвращаются как есть."""
    for raw in ("[1, 0, 1]", '"строка"', "42", "null"):
        path = tmp_path / "value.json"
        path.write_text(raw, encoding="utf-8")
        assert read_json(path) == json.loads(raw)


def test_read_json_or_none_never_raises(tmp_path):
    assert read_json_or_none(tmp_path / "нет.json") is None
    path = tmp_path / "broken.json"
    path.write_text("{", encoding="utf-8")
    assert read_json_or_none(path) is None


def test_ensure_helpers_report_shape(tmp_path):
    assert ensure_mapping({"a": 1}, where="test") == {"a": 1}
    assert ensure_list([1, 2], where="test") == [1, 2]
    with pytest.raises(DataFormatError):
        ensure_mapping([1, 2], where="state.json")
    with pytest.raises(DataFormatError):
        ensure_list({"a": 1}, where="protocol")


# Запись


def test_atomic_write_keeps_previous_version_readable(tmp_path):
    """
    Регресс на воспроизведённый дефект: параллельный читатель не должен видеть усечённый файл.

    Читатель — тот же код, что и в приложении (`read_json`): на Windows он пережидает
    окно подмены файла (`os.replace`), поэтому список ошибок пуст и там.
    """
    path = tmp_path / "state.json"
    atomic_write_json(path, {"payload": "x" * 200_000})

    errors: list[str] = []
    stop = threading.Event()

    def reader() -> None:
        while not stop.is_set():
            try:
                read_json(path)
            except Exception as exc:                     # noqa: BLE001 - фиксируем факт
                errors.append(f"{type(exc).__name__}: {exc}")

    thread = threading.Thread(target=reader)
    thread.start()
    try:
        for _ in range(200):
            atomic_write_json(path, {"payload": "y" * 200_000})
    finally:
        stop.set()
        thread.join()

    assert errors == []


def test_read_json_retries_transient_permission_error(tmp_path, monkeypatch):
    """
    Windows: во время `os.replace` чтение может кратко падать с PermissionError.

    Проверяем, что чтение пережидает это окно и возвращает данные, а не ошибку.
    """
    path = tmp_path / "state.json"
    path.write_text('{"a": 1}', encoding="utf-8")

    real_read_bytes = Path.read_bytes
    calls = {"count": 0}

    def flaky_read_bytes(self):
        calls["count"] += 1
        if calls["count"] <= 2:
            raise PermissionError(13, "файл занят другим процессом")
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", flaky_read_bytes)
    assert read_json(path, retry_delay=0) == {"a": 1}
    assert calls["count"] == 3                           # две неудачи и успех


def test_read_json_reports_error_when_file_stays_locked(tmp_path, monkeypatch):
    """Если файл так и не отпустили — возвращается ошибка, а не "пусто"."""
    path = tmp_path / "state.json"
    path.write_text('{"a": 1}', encoding="utf-8")

    def locked(self):
        raise PermissionError(13, "файл занят другим процессом")

    monkeypatch.setattr(Path, "read_bytes", locked)
    with pytest.raises(DataFileError):
        read_json(path, retry_attempts=2, retry_delay=0)


def test_read_json_does_not_wait_for_missing_file(tmp_path):
    """Отсутствующий файл — не "окно блокировки": ошибка возвращается сразу."""
    with pytest.raises(DataFileError):
        read_json(tmp_path / "нет-такого.json")


def test_atomic_write_retries_when_target_is_locked(tmp_path, monkeypatch):
    """
    Windows: `os.replace` может кратковременно падать, если файл открыт читателем.

    Проверяет, что запись повторяется и в итоге завершается успешно,
    а не роняет приложение с первой же ошибки.
    """
    path = tmp_path / "state.json"
    real_replace = os.replace
    calls = {"count": 0}

    def flaky_replace(source, target):
        calls["count"] += 1
        if calls["count"] <= 2:
            raise PermissionError(13, "файл занят читателем")
        return real_replace(source, target)

    monkeypatch.setattr(os, "replace", flaky_replace)
    atomic_write_json(path, {"a": 1}, retry_delay=0)

    assert calls["count"] == 3                           # две неудачи и успех
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}
    assert not list(path.parent.glob("*.tmp"))           # временный файл убран


def test_atomic_write_reports_error_after_attempts(tmp_path, monkeypatch):
    """После исчерпания повторов возвращается понятная ошибка, а не "тихая" потеря данных."""
    path = tmp_path / "state.json"

    def always_locked(source, target):
        raise PermissionError(13, "файл занят читателем")

    monkeypatch.setattr(os, "replace", always_locked)
    with pytest.raises(DataFileError):
        atomic_write_json(path, {"a": 1}, max_attempts=3, retry_delay=0)
    assert not list(path.parent.glob("*.tmp"))


def test_atomic_write_preserves_serialization_format(tmp_path):
    """Формат записи не изменился (indent=4, ensure_ascii=True)."""
    path = tmp_path / "state.json"
    atomic_write_json(path, {"product_type": "КЮЯЛ.431433.002"})

    raw = path.read_text(encoding="utf-8")
    assert raw.startswith("{\n    \"product_type\"")
    assert "\\u041a\\u042e\\u042f\\u041b" in raw            # ensure_ascii=True, как раньше
    assert json.loads(raw) == {"product_type": "КЮЯЛ.431433.002"}


def test_atomic_write_creates_parent_dirs_and_keeps_other_keys(tmp_path):
    path = tmp_path / "nested" / "dir" / "state.json"
    atomic_write_json(path, {"a": 1})
    atomic_write_json(path, {"a": 1, "b": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1, "b": 2}
    assert not list(path.parent.glob("*.tmp"))             # временные файлы убраны


# Пути


@pytest.mark.parametrize("bad", ["..", ".", "", "   ", "a/b", "a\\b", "/etc", "a\x00b"])
def test_validate_segment_rejects_unsafe_names(bad):
    with pytest.raises(ValidationError):
        validate_segment(bad, field_name="рабочее место")


def test_validate_segment_allows_real_names():
    """Легитимные имена (в т.ч. вне справочника) остаются допустимыми."""
    for good in ("ТИР-017-1", "КОНВЕЙЕР-7-4", "НОВОЕ-МЕСТО-42", "ПЛАНАР-3-1"):
        assert validate_segment(good) == good


def test_resolve_inside_blocks_escape(tmp_path):
    base = tmp_path / "json_protocols"
    base.mkdir()

    assert resolve_inside(base, "ТИР-017-1") == base / "ТИР-017-1"

    for escape in ("..", "../..", "../../../etc", "/etc"):
        with pytest.raises(ValidationError):
            resolve_inside(base, escape)


def test_iter_files_only_json_and_sorted(tmp_path):
    (tmp_path / "b.json").write_text("{}", encoding="utf-8")
    (tmp_path / "a.json").write_text("{}", encoding="utf-8")
    (tmp_path / "readme.txt").write_text("x", encoding="utf-8")
    (tmp_path / "sub").mkdir()

    names = [path.name for path in iter_files(tmp_path)]
    assert names == ["a.json", "b.json"]


# Обёртки состояния (worker.py)


def test_worker_roundtrip_and_missing_key(tmp_path):
    from project.configuration.worker import read_from_json, write_to_json

    path = tmp_path / "state.json"
    write_to_json(path, "product_type", "КЮЯЛ.431433.002")
    write_to_json(path, "selected_workplaces", ["ТИР-017-1"])

    assert read_from_json(path, "product_type") == "КЮЯЛ.431433.002"
    assert read_from_json(path, "selected_workplaces") == ["ТИР-017-1"]
    assert read_from_json(path, "нет_такого_ключа") is None
    assert read_from_json(tmp_path / "нет_файла.json", "theme") is None


def test_worker_tolerates_corrupt_and_list_root(tmp_path):
    """Раньше: JSONDecodeError/AttributeError наружу -> падение приложения."""
    from project.configuration.worker import read_from_json, write_to_json

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text('{"theme": "li', encoding="utf-8")
    assert read_from_json(corrupt, "theme") is None

    list_root = tmp_path / "list.json"
    list_root.write_text("[]", encoding="utf-8")            # как в бывшем statistics.json
    assert read_from_json(list_root, "theme") is None

    # запись поверх повреждённого файла не падает и создаёт валидный JSON
    write_to_json(corrupt, "theme", "light")
    assert read_from_json(corrupt, "theme") == "light"


def test_worker_write_to_missing_dir_does_not_raise(tmp_path):
    """Раньше: FileNotFoundError; теперь каталог создаётся, ошибки — в лог."""
    from project.configuration.worker import read_from_json, write_to_json

    path = tmp_path / "новый" / "state.json"
    write_to_json(path, "theme", "dark")
    assert read_from_json(path, "theme") == "dark"
