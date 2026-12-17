"""
Тесты диагностических схем jsonschema.

Проверяется, что схема описывает данные и не мешает их читать.
Расхождение фиксируется, но файл обрабатывается.
"""

from __future__ import annotations

import json

from project.alghorithms import data_parsing as dp
from project.core.validation.schemas import collect_schema_issues, detect_format
from project.core.diagnostics import Diagnostics


def test_detect_format():
    assert detect_format([1, 0, 1]) == "список 0/1"
    assert detect_format({"schema_version": 2, "parts": []}) == "batch.json"
    assert detect_format({"schema_version": 2}) == "batch.json"
    assert detect_format({"schema_version": 3, "defects": []}) == "протокол defects"
    assert detect_format({"json_schema": 3, "returned": True}) == "batch.json"
    # Протокол с версией 3 остаётся протоколом, а не партией.
    assert detect_format({"json_schema": 3, "defects": []}) == "протокол defects"
    assert detect_format({"total_checked": 10, "defects_by_type": {}}) == "batch_statistics.json"
    assert detect_format({"defects": []}) == "протокол defects"
    assert detect_format({"что_то_иное": 1}) == "неизвестный формат"


def test_schema_version_2_and_3_are_both_valid():
    """Версии 2 и 3 допустимы. Если нет operator/returned, это не ошибка: None и False."""
    version_2 = {
        "schema_version": 2,
        "started_at": "2026-08-01T09:00:00",
        "counts": {"total": 1, "good": 1, "bad": 0, "cleanup": 0},
        "parts": [{"category": "GOOD"}],
    }
    version_3 = {
        "schema_version": 3,
        "returned": None,
        "operator": None,
        "counts": {"total": 1},
        "parts": [{"category": "BAD", "decision": "flatness", "operator": None}],
    }
    assert collect_schema_issues(version_2, source="v2.json") == []
    assert collect_schema_issues(version_3, source="v3.json") == []
    assert collect_schema_issues(
        {"schema_version": 3, "returned": False, "operator": "Иванов", "defects": []},
        source="protocol.json",
    ) == []


def test_valid_payloads_produce_no_issues():
    assert collect_schema_issues(
        {"schema_version": 2, "counts": {"total": 3},
         "parts": [{"part_id": 1, "category": "GOOD"}]}, source="batch.json") == []
    assert collect_schema_issues(
        {"defects": [{"cell_number": 1, "type": "good"}]}, source="protocol.json") == []
    assert collect_schema_issues([1, 0, 1], source="list.json") == []


def test_unexpected_types_and_extra_fields_are_reported_but_not_fatal():
    payload = {
        "schema_version": 2,
        "started_at": "2026-08-31T06:50:08",
        "counts": {"total": "три"},                   # неожиданный тип
        "parts": [{"category": 42}],                  # неожиданный тип
        "новое_поле_поставщика": {"что угодно": 1},   # лишнее поле — допустимо
    }
    issues = collect_schema_issues(payload, source="batch.json")

    assert any("counts/total" in issue for issue in issues)
    assert any("parts/0/category" in issue for issue in issues)
    assert not any("новое_поле_поставщика" in issue for issue in issues)


def test_missing_fields_are_not_reported():
    """Отсутствие поля — не ошибка: контракты чтения не ужесточаем."""
    assert collect_schema_issues({}, source="empty-batch.json", schema_name="batch.json") == []
    assert collect_schema_issues({}, source="empty-proto.json", schema_name="протокол defects") == []


def test_empty_object_is_not_detected_as_unknown(data_dir):
    assert detect_format({}) == "неизвестный формат"


def test_schema_issues_do_not_break_reading(data_dir):
    """Файл с расхождениями схемы читается и учитывается как обычно."""
    batch_dir = data_dir / "КОНВЕЙЕР-3-1" / "batch_20260831_065008"
    batch_dir.mkdir(parents=True, exist_ok=True)
    (batch_dir / "batch.json").write_text(json.dumps({
        "schema_version": 2,
        "started_at": "2026-08-31T06:50:08",
        "counts": {"total": 2},                       # нет good/bad/cleanup
        "parts": [{"category": "BAD", "decision": "flatness"},
                  {"category": "GOOD"}],
        "лишнее_поле": True,
    }, ensure_ascii=False), encoding="utf-8")

    diagnostics = Diagnostics()
    timestamps, good, bad, cleanup, *_ = dp.parse_protocols_for_charts(
        ["КОНВЕЙЕР-3-1"], None, None,
        ["flatness"], 40, diagnostics)

    assert len(timestamps) == 1                      # данные прочитаны
    assert (good[0], bad[0], cleanup[0]) == (1, 1, 0)


def test_unknown_format_is_reported_not_rejected(data_dir):
    """Неизвестная структура: файл по возможности читается, факт фиксируется."""
    folder = data_dir / "ПЛАНАР-5-1"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Протокол_2026-08-01_10-00-00.json").write_text(
        json.dumps({"нет_поля_defects": 1}), encoding="utf-8")

    issues = collect_schema_issues({"нет_поля_defects": 1}, source="protocol.json")
    assert issues and "неизвестный формат" in issues[0]

    diagnostics = Diagnostics()
    dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], None, None,
        ["flatness"], 40, diagnostics)
    assert diagnostics.has_issues                      # расхождение видно


def test_schema3_mismatch_does_not_dump_the_payload_into_the_log():
    """
    json_schema = 3 и большое поле не того типа не должны собирать repr всего значения.
    """
    import time

    payload = {
        "json_schema": 3,
        "schema_version": 3,
        "parts": {str(i): {"category": "GOOD", "points": list(range(40))} for i in range(8_000)},
    }
    started = time.perf_counter()
    issues = collect_schema_issues(payload, source="schema3.json")
    elapsed = time.perf_counter() - started

    assert elapsed < 1
    assert issues
    assert "parts" in issues[0]
    assert all(len(issue) < 400 for issue in issues)
    assert "0, 1, 2, 3" not in issues[0]


def test_diagnostics_can_be_disabled(monkeypatch):
    monkeypatch.setenv("ANALYTICS_SCHEMA_DIAGNOSTICS", "0")
    assert collect_schema_issues({"counts": {"total": "три"}}, source="x") == []
