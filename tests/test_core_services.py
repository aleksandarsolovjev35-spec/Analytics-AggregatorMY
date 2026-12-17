"""
Тесты ядра: журнал, диагностика, справочники, безопасность путей.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from project.constants import normalize_defect_name, get_russian_names
from project.core import logging_setup
from project.core.diagnostics import MAX_EXAMPLES, Diagnostics
from project.core.errors import ValidationError
from project.core.io import paths


# Журнал

@pytest.fixture()
def logging_env(tmp_path, monkeypatch):
    """Изолирует настройку журнала: свой каталог логов и сброс состояния модуля."""
    monkeypatch.setenv("ANALYTICS_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setattr(logging_setup, "_configured", False)
    root = logging.getLogger()
    saved_handlers = root.handlers[:]
    saved_level = root.level
    for handler in list(root.handlers):
        root.removeHandler(handler)
    yield tmp_path / "logs"
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    for handler in saved_handlers:
        root.addHandler(handler)
    root.setLevel(saved_level)
    monkeypatch.setattr(logging_setup, "_configured", False)


def test_setup_logging_creates_file_and_rotates(logging_env):
    log_file = logging_setup.setup_logging("DEBUG")

    assert log_file is not None and log_file.exists()
    assert log_file.parent == logging_env

    handlers = [type(handler).__name__ for handler in logging.getLogger().handlers]
    assert "RotatingFileHandler" in handlers and "StreamHandler" in handlers

    logging.getLogger("project.test").info("проверка записи")
    for handler in logging.getLogger().handlers:
        handler.flush()
    assert "проверка записи" in log_file.read_text(encoding="utf-8")

    # Ограничения ротации заданы: файл не растёт бесконечно
    rotating = next(
        h for h in logging.getLogger().handlers if type(h).__name__ == "RotatingFileHandler")
    assert rotating.maxBytes == logging_setup.MAX_BYTES
    assert rotating.backupCount == logging_setup.BACKUP_COUNT


def test_setup_logging_is_idempotent(logging_env):
    first = logging_setup.setup_logging("INFO")
    count = len(logging.getLogger().handlers)
    second = logging_setup.setup_logging("DEBUG")

    assert first == second
    assert len(logging.getLogger().handlers) == count      # повторная настройка не дублирует обработчики


def test_setup_logging_survives_bad_directory(monkeypatch):
    """Если нет прав/невозможно создать каталог, приложение работает с консольным логом."""
    monkeypatch.setattr(logging_setup, "_configured", False)

    def boom(*args, **kwargs):
        raise OSError("нет прав на каталог логов")

    monkeypatch.setattr(logging_setup, "log_dir", boom)
    root = logging.getLogger()
    saved = root.handlers[:]
    for handler in list(root.handlers):
        root.removeHandler(handler)
    try:
        assert logging_setup.setup_logging("INFO") is None
        assert logging.getLogger().handlers        # консольный обработчик остался
    finally:
        for handler in list(root.handlers):
            root.removeHandler(handler)
            handler.close()
        for handler in saved:
            root.addHandler(handler)


# Диагностика

def test_diagnostics_summary_and_counters():
    diagnostics = Diagnostics()
    assert diagnostics.summary() == "Обработано файлов: 0"
    assert not diagnostics.has_issues

    diagnostics.read()
    diagnostics.skip_file("a.json", "повреждённый JSON")
    diagnostics.skip_item("b.json", "неожиданный тип записи")
    diagnostics.note("расхождение со схемой")

    assert diagnostics.has_issues
    summary = diagnostics.summary()
    assert "пропущено файлов: 1" in summary and "причины:" in summary


def test_diagnostics_merge_and_example_limit():
    parent = Diagnostics()
    child = Diagnostics()
    for index in range(MAX_EXAMPLES + 5):
        child.skip_file(f"file-{index}.json", "повреждённый JSON")

    parent.merge(child)

    assert parent.files_skipped == MAX_EXAMPLES + 5          # счётчики складываются полностью
    assert len(parent.examples) == MAX_EXAMPLES              # а примеры ограничены
    assert parent.examples[0][0] == "file-0.json"


def test_diagnostics_reasons_are_counted_once_per_kind():
    diagnostics = Diagnostics()
    for _ in range(3):
        diagnostics.skip_file("x.json", "повреждённый JSON")

    assert diagnostics.reasons["повреждённый JSON"] == 3
    assert "повреждённый JSON ×3" in diagnostics.summary()


# Справочники

@pytest.mark.parametrize("workplace", ["ТИР-017-1", "ПЛАНАР-5-1", "КОНВЕЙЕР-3-1", "КОНВЕЙЕР-7-2"])
def test_russian_names_for_production_workplaces(workplace):
    names = get_russian_names(workplace)
    assert names["flatness"] == "Неплоскостность"
    assert names["aborted_runtime_shutdown"] == "Неизвестный"   # новых типов нет в справочнике


def test_russian_names_for_other_workplaces():
    assert get_russian_names("КАТАМАРАН-1") == {"general_defect": "Брак"}


def test_defect_alias_function_exists_but_is_not_applied():
    """Функция остаётся как справочная, но в расчётах не вызывается."""
    assert normalize_defect_name(None) is None
    assert normalize_defect_name("неизвестный-тип") == "неизвестный-тип"


# Безопасность путей

def test_validate_segment_rejects_path_escapes(tmp_path):
    assert paths.validate_segment("ПЛАНАР-5-1") == "ПЛАНАР-5-1"

    for bad in ("..", "../..", "a/b", "a\\b", "", "   ", "a\x00b"):
        with pytest.raises(ValidationError):
            paths.validate_segment(bad)

    # Требований к данным не предъявляется: необычные, но безопасные имена
    # (длинные, с двоеточием) не запрещаются — путь всё равно остаётся внутри.
    assert paths.validate_segment("x" * 300) == "x" * 300
    assert paths.validate_segment("данные: 2026") == "данные: 2026"


def test_resolve_inside_blocks_escape_and_allows_normal(tmp_path):
    inside = paths.resolve_inside(tmp_path, "ПЛАНАР-5-1")
    assert inside == tmp_path / "ПЛАНАР-5-1"

    for bad in ("../../etc", "..", "a/../.."):
        with pytest.raises(ValidationError):
            paths.resolve_inside(tmp_path, bad)


def test_resolve_inside_blocks_escape_even_if_base_missing(tmp_path):
    """Выход за каталог блокируется и тогда, когда самого каталога ещё нет."""
    with pytest.raises(ValidationError):
        paths.resolve_inside(tmp_path / "нет-каталога", "..", "..", "etc")
    # без выхода наружу — путь строится
    assert paths.resolve_inside(tmp_path / "нет-каталога", "ПЛАНАР-5-1").name == "ПЛАНАР-5-1"


def test_iter_helpers_on_missing_directory(tmp_path):
    missing = tmp_path / "нет"
    assert paths.iter_child_dirs(missing) == []
    assert paths.iter_files(missing) == []
    assert paths.iter_files(tmp_path, suffix=".txt") == []


def test_data_root_default_and_override(tmp_path, monkeypatch):
    monkeypatch.setenv("ANALYTICS_DATA_DIR", str(tmp_path / "данные"))
    assert paths.data_root() == tmp_path / "данные"

    monkeypatch.delenv("ANALYTICS_DATA_DIR")
    assert paths.data_root().name == "json_protocols"


def test_iter_child_dirs_and_files_are_sorted(tmp_path):
    (tmp_path / "b").mkdir()
    (tmp_path / "a").mkdir()
    (tmp_path / "заметка.txt").write_text("x", encoding="utf-8")
    (tmp_path / "b.json").write_text("{}", encoding="utf-8")
    (tmp_path / "a.json").write_text("{}", encoding="utf-8")

    assert [path.name for path in paths.iter_child_dirs(tmp_path)] == ["a", "b"]
    assert [path.name for path in paths.iter_files(tmp_path)] == ["a.json", "b.json"]


def test_app_root_points_to_repository():
    root = paths.app_root()
    assert (root / "project").is_dir()
    assert isinstance(root, Path)
