"""
Тесты кэша разбора, единственной итерации разбора, дебаунса сохранения и выборки схем.

Замеры, ради которых это делалось (3000 файлов по 200 записей, три прохода обновления экрана):
22,5 с -> 1,5 с при холодном кэше и ~0,2 с при тёплом.
Тесты ниже фиксируют свойства, а не время: тайминги в CI нестабильны.
"""

from __future__ import annotations

import json
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from project.alghorithms import data_parsing as dp
from project.configuration.debounce import DebouncedSaver
from project.core.cache import JsonFileCache, shared_cache
from project.core.validation import schemas


# Кэш чтения и разбора

def _write(folder: Path, name: str, payload) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_cache_returns_same_object_until_file_changes(tmp_path):
    path = _write(tmp_path, "a.json", {"x": 1})
    cache = JsonFileCache()

    first = cache.get_or_load(path, dp.read_json)
    second = cache.get_or_load(path, dp.read_json)
    assert first is second                     # из кэша, без повторного разбора

    # В случае изменения файла/содержимого читается заново.
    time.sleep(0.01)
    path.write_text('{"x": 2}', encoding="utf-8")
    assert cache.get_or_load(path, dp.read_json)["x"] == 2


def test_cache_does_not_store_failures(tmp_path):
    """Пустой/битый файл не кэшируется: исправленный файл читается сразу."""
    cache = JsonFileCache()
    path = tmp_path / "bad.json"
    path.write_text("", encoding="utf-8")

    with pytest.raises(dp.EmptyFile):
        cache.get_or_load(path, dp.read_json)

    path.write_text('{"x": 1}', encoding="utf-8")
    assert cache.get_or_load(path, dp.read_json) == {"x": 1}


def test_cache_is_bounded(tmp_path):
    """Память не растёт бесконтрольно: старые записи вытесняются."""
    cache = JsonFileCache(max_entries=5)
    calls = []
    original = dp.read_json

    def loader(path):
        calls.append(str(path))
        return original(path)

    for index in range(12):
        cache.get_or_load(_write(tmp_path, f"{index}.json", {"i": index}), loader)
    assert len(calls) == 12

    calls.clear()
    cache.get_or_load(tmp_path / "11.json", loader)   # живая запись — попадает в кэш
    assert calls == []
    cache.get_or_load(tmp_path / "0.json", loader)    # вытеснена — читается заново
    assert calls == [str(tmp_path / "0.json")]


def test_cache_can_be_disabled_by_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ANALYTICS_CACHE", "0")
    cache = JsonFileCache()
    path = _write(tmp_path, "a.json", {"x": 1})
    calls = []
    original = dp.read_json

    def loader(p):
        calls.append(p)
        return original(p)

    assert cache.get_or_load(path, loader) == {"x": 1}
    assert cache.get_or_load(path, loader) == {"x": 1}
    assert len(calls) == 2                       # кэш отключён — читаем каждый раз


def test_three_traversals_parse_each_file_once(data_dir, monkeypatch):
    """
    Единственная итерация разбора: три публичные функции обязаны
    разбирать каждый файл по одному разу, а не по разу на функцию.
    """
    folder = data_dir / "ПЛАНАР-5-1"
    start = datetime(2026, 8, 1, 10, 0, 0)
    for index in range(10):
        _write(folder, f"Протокол_{start + timedelta(hours=index):%Y-%m-%d_%H-%M-%S}.json",
               {"defects": [{"type": "good"}, {"type": "flatness"}]})

    calls = {"count": 0}
    original = dp.interpret_protocol_payload

    def counting(workplace, payload):
        calls["count"] += 1
        return original(workplace, payload)

    monkeypatch.setattr(dp, "interpret_protocol_payload", counting)

    dp.get_all_defect_counts(
        ["ПЛАНАР-5-1"], None, None)
    dp.get_statistics_for_period(
        ["ПЛАНАР-5-1"], None, None, ["flatness"])
    dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], None, None, ["flatness"], 40)

    assert calls["count"] == 10          # по одному разбору на файл, а не 30


def test_cached_parse_keeps_numbers_identical(data_dir):
    """Кэш не меняет цифры: значения те же при любом порядке вызовов."""
    folder = data_dir / "ПЛАНАР-5-1"
    _write(folder, "Протокол_2026-08-01_10-00-00.json",
           {"defects": [{"type": "good"}, {"type": "flatness"}, {"type": "glass"}]})

    first = dp.get_statistics_for_period(
        ["ПЛАНАР-5-1"], None, None, ["flatness"])
    dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], None, None, ["glass"], 40)
    dp.get_all_defect_counts(
        ["ПЛАНАР-5-1"], None, None)
    second = dp.get_statistics_for_period(
        ["ПЛАНАР-5-1"], None, None, ["flatness"])

    assert first == second
    assert first[:4] == (3, 2, 1, 0)


def test_cache_is_invalidated_when_data_changes(data_dir):
    """Правка данных на диске видна сразу (ключ включает mtime и размер)."""
    folder = data_dir / "ПЛАНАР-5-1"
    path = _write(folder, "Протокол_2026-08-01_10-00-00.json",
                  {"defects": [{"type": "good"}]})
    assert dp.get_statistics_for_period(
        ["ПЛАНАР-5-1"], None, None, ["flatness"])[0] == 1

    time.sleep(0.01)
    path.write_text(json.dumps({"defects": [{"type": "good"}, {"type": "flatness"}]}),
                    encoding="utf-8")
    assert dp.get_statistics_for_period(
        ["ПЛАНАР-5-1"], None, None, ["flatness"])[:2] == (2, 1)


# Диагностика схем данных: выборка вместо проверки каждого файла

def test_schema_check_is_sampled_but_reports_unknown_format(data_dir, monkeypatch):
    """
    Дорогая проверка по схеме выполняется выборочно (профилирование показало 8,3 с из 9,1 с),
    но распознавание формата остаётся полным: неизвестная структура данных фиксируется.
    """
    folder = data_dir / "ПЛАНАР-5-1"
    start = datetime(2026, 8, 1, 10, 0, 0)
    for index in range(60):
        _write(folder, f"Протокол_{start + timedelta(hours=index):%Y-%m-%d_%H-%M-%S}.json",
               {"defects": [{"type": "good"}]})

    calls = {"count": 0}
    original = schemas.collect_schema_issues

    def counting(*args, **kwargs):
        calls["count"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(schemas, "collect_schema_issues", counting)
    monkeypatch.setattr(schemas, "EVERY_N_TH_IS_CHECKED", 25)

    shared_cache().clear()
    schemas._issues_cache.clear()
    diagnostics = dp.Diagnostics()
    dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], None, None, ["flatness"], 40, diagnostics)

    # 60 файлов — проверено не больше нескольких (выборка), и точно больше нуля
    assert 0 < calls["count"] <= 5
    assert not diagnostics.has_issues       # штатные данные замечаний не дают


def test_unknown_format_is_still_noticed_for_every_file(data_dir):
    """Неизвестная структура видна даже без дорогой проверки по схеме."""
    folder = data_dir / "ПЛАНАР-5-1"
    path = _write(folder, "Протокол_2026-08-01_10-00-00.json", {"что_то_иное": 1})

    # Текст замечания формируется всегда, независимо от выборки файлов
    issues = schemas.note_schema_issues({"что_то_иное": 1}, source=str(path))
    assert issues and "неизвестный формат" in issues[0]

    # И сам факт расхождения доходит до диагностики чтения
    diagnostics = dp.Diagnostics()
    dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], None, None, ["flatness"], 40, diagnostics)
    assert any("схем" in reason.lower() for reason in diagnostics.reasons)


# Дебаунс автосохранения

def test_debounced_saver_writes_once_for_a_burst():
    """Серия изменений (набор текста) -> одна запись, последнее значение."""
    written: list[tuple[str, str]] = []
    saver = DebouncedSaver(lambda key, value: written.append((key, value)), delay=0.05)

    for text in ("И", "Ив", "Ива", "Иванов"):
        saver.save("technologist_name", text)
    assert written == []                    # ничего не записано сразу

    saver.flush()
    assert written == [("technologist_name", "Иванов")]


def test_debounced_saver_writes_by_timer():
    written: list[tuple[str, str]] = []
    saver = DebouncedSaver(lambda key, value: written.append((key, value)), delay=0.05)
    saver.save("start_date", "2026-08-01")

    deadline = time.time() + 2
    while not written and time.time() < deadline:
        time.sleep(0.01)
    assert written == [("start_date", "2026-08-01")]


def test_debounced_saver_survives_write_errors():
    def boom(key, value):
        raise OSError("диск недоступен")

    saver = DebouncedSaver(boom, delay=0.01)
    saver.save("start_date", "2026-08-01")
    saver.flush()                            # не бросает исключение наружу
    saver.flush()                            # повторно тоже безопасно
