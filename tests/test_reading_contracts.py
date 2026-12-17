"""
Характеризационные тесты контрактов чтения.

Фиксирует текущее поведение чтения на синтетическом наборе, повторяющем все поддерживаемые раскладки.
Любой последующий рефакторинг обязан менять цифры можно только по отдельному решению.

Данные графиков (`parse_protocols_for_charts`)
и сводные агрегаты (`get_statistics_for_period`) читают разные наборы файлов.
"""

from __future__ import annotations

import os
from datetime import date

import pytest

from project.alghorithms import data_parsing as dp


def _write_batch_json(batch_dir, *, started_at, total, bad, file_name="batch.json") -> None:
    """Создаёт `batch.json` с нужными датой и счётчиками."""
    import json as _json

    batch_dir.mkdir(parents=True, exist_ok=True)
    parts = [{"part_id": 1, "category": "GOOD"}]
    parts += [{"part_id": i + 2, "category": "BAD", "decision": "flatness"}
              for i in range(bad)]
    payload = {"schema_version": 2,
               "counts": {"total": total, "good": total - bad, "bad": bad, "cleanup": 0},
               "parts": parts}
    if started_at is not None:
        payload["started_at"] = started_at
    (batch_dir / file_name).write_text(
        _json.dumps(payload, ensure_ascii=False, indent=4), encoding="utf-8")


# Партии


def test_batch_new_format_is_split_into_categories(sample_data):
    """Новый формат: total из counts, bad/cleanup из parts."""
    info = dp.get_batch_info(sample_data / "КОНВЕЙЕР-3-1" / "batch_20260831_065008")

    assert info is not None
    assert info["total"] == 3
    assert info["bad_count"] == 1
    assert info["cleanup_count"] == 0
    assert info["defects_by_type"] == {"flatness": 1}
    assert info["timestamp"].strftime("%Y-%m-%d %H:%M:%S") == "2026-08-31 06:50:08"
    assert info["timestamp_source"] == "started_at"


def test_batch_old_format_uses_numeric_defect_ids(sample_data):
    """Старый формат: дата — из имени каталога, брак — сумма дефектов."""
    info = dp.get_batch_info(
        sample_data / "КОНВЕЙЕР-3-2" / "партия_17_2026-03-31_15-55-49",
        dp.parse_timestamp_from_folder_name("партия_17_2026-03-31_15-55-49"),
    )

    assert info is not None
    assert info["total"] == 10
    assert info["bad_count"] == 4
    assert info["cleanup_count"] == 0
    assert info["defects_by_type"] == {"2": 3, "3": 1}
    assert info["timestamp"].strftime("%Y-%m-%d %H:%M:%S") == "2026-03-31 15:55:49"


@pytest.mark.parametrize("folder,expected", [
    ("партия_17_2026-03-31_15-55-49", "2026-03-31 15:55:49"),
    ("batch_20260831_065008", "2026-08-31 06:50:08"),
    ("мусор", None),
])
def test_folder_name_timestamp_formats(
        folder,
        expected):
    result = dp.parse_timestamp_from_folder_name(folder)
    assert (result.strftime("%Y-%m-%d %H:%M:%S") if result else None) == expected


# Графики


def test_charts_read_file_based_and_batch_layouts(sample_data):
    """
    Раскладки графиков: КОНВЕЙЕР-7-1 читается как партия (приоритет партий), КАТАМАРАН-1 — как список 0/1 из корня.
    """
    timestamps, good, bad, cleanup, *_ = dp.parse_protocols_for_charts(
        ["КОНВЕЙЕР-7-1"], None, None, ["welding"])

    assert len(timestamps) == 1
    # bad_counts включает cleanup (см. parse_protocols_for_charts),
    # поэтому 1 BAD + 1 CLEANUP = 2, а cleanup приводится отдельным списком.
    assert (good[0], bad[0], cleanup[0]) == (2, 2, 1)

    timestamps, good, bad, cleanup, *_ = dp.parse_protocols_for_charts(
        ["КАТАМАРАН-1"], None, None, ["general_defect"])
    assert len(timestamps) == 1
    assert (good[0], bad[0], cleanup[0]) == (3, 2, 0)


def test_charts_land_planar_counts_only_selected_defects(sample_data):
    """ПЛАНАР: `total = len(defects)`, брак — только выбранные типы."""
    timestamps, good, bad, cleanup, *_ = dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], None, None, ["flatness"])
    assert len(timestamps) == 2
    # 4 детали, из них 2 flatness -> брак 2, годных 2
    assert (good[0], bad[0], cleanup[0]) == (2, 2, 0)
    # файл от 02.08: 2 детали, брака нет
    assert (good[1], bad[1], cleanup[1]) == (2, 0, 0)

    # Если выбран тип, которого нет в файле, брак не считается
    _, good, bad, _, *_ = dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], None, None, ["sinks"])
    assert bad[0] == 0 and good[0] == 4


def test_charts_tir_uses_max_cell_number_as_total(sample_data):
    """ТИР: `total = max(cell_number)`, `good = total - bad`"""
    timestamps, good, bad, cleanup, *_ = dp.parse_protocols_for_charts(
        ["ТИР-017-1"], None, None, ["Брак расстояний"])
    assert len(timestamps) == 1
    assert (good[0], bad[0]) == (2, 1)


def test_charts_respect_date_filter(sample_data):
    """Фильтр по датам отсекает протоколы вне диапазона."""
    timestamps, *_ = dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], date(2026, 8, 2), None, ["flatness"])
    assert len(timestamps) == 1
    assert timestamps[0].date() == date(2026, 8, 2)


def test_mixed_naive_and_aware_timestamps_do_not_crash(data_dir):
    """Смесь naive/aware больше не приводит к TypeError при сортировке."""
    import json

    batch = data_dir / "КОНВЕЙЕР-3-1" / "batch_20260831_065008"
    batch.mkdir(parents=True, exist_ok=True)
    (batch / "batch.json").write_text(json.dumps({
        "schema_version": 2,
        "started_at": "2026-08-31T06:50:08Z",           # tz-aware
        "counts": {"total": 1, "good": 1, "bad": 0, "cleanup": 0},
        "parts": [{"part_id": 1, "category": "GOOD"}],
    }), encoding="utf-8")

    (data_dir / "ПЛАНАР-5-1").mkdir(parents=True, exist_ok=True)
    (data_dir / "ПЛАНАР-5-1" / "Протокол_2026-08-30_10-00-00.json").write_text(
        json.dumps({"defects": [{"type": "good"}]}), encoding="utf-8")

    timestamps, *_ = dp.parse_protocols_for_charts(
        ["КОНВЕЙЕР-3-1", "ПЛАНАР-5-1"], None, None, ["general_defect"])
    assert len(timestamps) == 2


# Агрегаты (сводная статистика)


def test_statistics_planar(sample_data):
    total, good, defective, cleanup, counts = dp.get_statistics_for_period(
        ["ПЛАНАР-5-1"], None, None, ["flatness"])
    assert (total, good, defective, cleanup) == (6, 4, 2, 0)
    assert counts == {"flatness": 2}


def test_statistics_batch_new_and_old(sample_data):
    total, good, defective, cleanup, counts = dp.get_statistics_for_period(
        ["КОНВЕЙЕР-3-1", "КОНВЕЙЕР-3-2"], None, None, ["flatness"])
    # новая партия: 3 детали, 1 брак flatness; старая: 10 деталей, 3 flatness (id "2")
    assert total == 13
    assert defective == 4
    assert cleanup == 0
    assert good == 9
    assert counts == {"flatness": 4}


def test_statistics_konveyer7_batch_files_are_counted(sample_data):
    """
    Протоколы КОНВЕЙЕР-7-x лежат файлами `batch_<дата>.json` в папке вида `КОНВЕЙЕР-7-X`.
    Сводка и графики читают их одинаково; подкаталог-раскладка продолжает работать.
    """
    total, good, defective, cleanup, counts = dp.get_statistics_for_period(
        ["КОНВЕЙЕР-7-1"], None, None, ["welding"])
    assert (total, good, defective, cleanup) == (4, 2, 1, 1)
    assert counts == {"welding": 1}

    # Графики по файлу партии: те же годные, а "брак" на графике исторически
    # включает отчистку (1 welding + 1 sinks = 2), отчистка показана отдельно.
    timestamps, chart_good, chart_bad, chart_cleanup, *_ = dp.parse_protocols_for_charts(
        ["КОНВЕЙЕР-7-1"], None, None, ["welding"])
    assert len(timestamps) == 1
    assert (chart_good[0], chart_bad[0], chart_cleanup[0]) == (2, 2, 1)

    # подкаталог с batch.json (КОНВЕЙЕР-7-2) читается так же
    assert dp.get_statistics_for_period(
        ["КОНВЕЙЕР-7-2"], None, None, ["welding"]
    )[:4] == (2, 1, 1, 0)
    assert len(dp.parse_protocols_for_charts(
        ["КОНВЕЙЕР-7-2"], None, None, ["welding"])[0]) == 1

    # счётчик типов дефектов видит обе партии
    assert dp.get_all_defect_counts(["КОНВЕЙЕР-7-1", "КОНВЕЙЕР-7-2"], None, None) == {
        "welding": 2, "sinks": 1,
    }


def test_statistics_tir_protocols_are_counted(sample_data):
    """
    ТИР-017-x читаются с префиксом `Протокол_` в папке вида
    `ТИР-017-X` — и графиками, и сводкой.
    """
    total, good, defective, cleanup, counts = dp.get_statistics_for_period(
        ["ТИР-017-1"], None, None, ["Брак расстояний"])
    assert (total, good, defective, cleanup) == (3, 2, 1, 0)
    assert counts == {"Брак расстояний": 1}

    timestamps, chart_good, chart_bad, *_ = dp.parse_protocols_for_charts(
        ["ТИР-017-1"], None, None, ["Брак расстояний"])
    assert len(timestamps) == 1
    assert (chart_good[0], chart_bad[0]) == (2, 1)

    diagnostics = dp.Diagnostics()
    dp.get_statistics_for_period(
        ["ТИР-017-1"], None, None, ["Брак расстояний"], diagnostics)
    assert not any("не учитываются" in reason for reason in diagnostics.reasons)


def test_statistics_flat_list_requires_general_defect(sample_data):
    """Списки 0/1 учитываются только при выбранном `general_defect`"""
    total, good, defective, _, counts = dp.get_statistics_for_period(
        ["КАТАМАРАН-1"], None, None, ["general_defect"])
    assert (total, defective) == (5, 2)
    assert counts == {"general_defect": 2}

    total, good, defective, _, counts = dp.get_statistics_for_period(
        ["КАТАМАРАН-1"], None, None, ["flatness"])
    assert (total, defective, counts) == (5, 0, {})


def test_all_defect_counts_collects_everything(sample_data):
    counts = dp.get_all_defect_counts(["ПЛАНАР-5-1", "КАТАМАРАН-1"], None, None)
    assert counts["flatness"] == 2
    assert counts["glass"] == 1
    assert counts["general_defect"] == 2


def test_statistics_respect_date_range(sample_data):
    """Регресс: фильтр периода обязан применяться и в агрегатах."""
    from datetime import date

    total_all, *_ = dp.get_statistics_for_period(
        ["ПЛАНАР-5-1"], None, None, ["flatness"])
    total_range, good, defective, cleanup, counts = dp.get_statistics_for_period(
        ["ПЛАНАР-5-1"], date(2026, 8, 1),
        date(2026, 8, 1), ["flatness"])

    assert total_all == 6                      # за весь набор (4 + 2)
    # за 2026-08-01: файл из 4 записей, из них 2 flatness и 1 glass
    assert (total_range, good, defective, cleanup) == (4, 2, 2, 0)
    assert counts == {"flatness": 2}
    # и то же самое при пустом пересечении периода
    assert dp.get_statistics_for_period(
        ["ПЛАНАР-5-1"], date(2027, 1, 1),
        date(2027, 1, 2), ["flatness"]
    )[:4] == (0, 0, 0, 0)

    # счётчик типов уважает тот же период
    # счётчик для чекбоксов собирает все типы и уважает тот же период
    assert dp.get_all_defect_counts(
        ["ПЛАНАР-5-1"], date(2026, 8, 1), date(2026, 8, 1)
    ) == {"flatness": 2, "glass": 1}


@pytest.mark.parametrize("workplace,selection,expected", [
    # Пустой набор выбранных типов = «все типы»
    ("ПЛАНАР-5-1", [], (3, 3, 0, 2)),                     # все типы: 2 flatness + 1 glass
    ("ПЛАНАР-5-1", ["flatness"], (4, 2, 0, 2)),           # только flatness
    ("КАТАМАРАН-1", [], (3, 2, 0, 1)),                    # список 0/1: брак = нули
    ("КАТАМАРАН-1", ["general_defect"], (3, 2, 0, 1)),
    ("КАТАМАРАН-1", ["flatness"], (3, 0, 0, 1)),          # контракт: брак только по general_defect
    ("ТИР-017-1", [], (2, 1, 0, 1)),                      # total = max(cell_number) = 3
    ("ТИР-017-1", ["Брак расстояний"], (2, 1, 0, 1)),
])
def test_charts_selection_edge_cases(
        sample_data, workplace, selection,
        expected):
    """Выбор типов дефектов: границы (пусто / один тип) — контракты сохранены."""
    timestamps, good, bad, cleanup, *_ = dp.parse_protocols_for_charts(
        [workplace], None, None, selection)
    assert (sum(good), sum(bad), sum(cleanup), len(timestamps)) == expected


def test_aggregates_share_one_traversal(sample_data):
    """
    Единый обход: обе агрегатные функции обязаны считаться из одного
    и того же потока записей, иначе цифры снова разойдутся.
    """
    workplaces = ["ПЛАНАР-5-1", "КАТАМАРАН-1", "КОНВЕЙЕР-3-1"]
    entries = list(dp.iter_statistics_entries(workplaces, None, None))

    total = sum(entry.total for entry in entries)
    cleanup = sum(entry.cleanup for entry in entries)
    selected = {"flatness", "general_defect"}
    defective = sum(
        count for entry in entries for name, count in entry.counts.items() if name in selected)

    assert dp.get_statistics_for_period(
        workplaces, None, None, sorted(selected))[:4] == (
        total, total - defective - cleanup, defective, cleanup)

    all_counts: dict[str, int] = {}
    for entry in entries:
        for name, count in entry.counts.items():
            all_counts[name] = all_counts.get(name, 0) + count
    assert dp.get_all_defect_counts(workplaces, None, None) == all_counts


def test_broken_started_at_falls_back_to_folder_name(data_dir):
    """При битом `started_at` дата берётся из имени каталога партии."""
    batch_dir = data_dir / "КОНВЕЙЕР-3-1" / "batch_20260831_065008"
    _write_batch_json(batch_dir, started_at="вчера", total=2, bad=1)

    info = dp.get_batch_info(batch_dir, dp.parse_timestamp_from_folder_name(batch_dir.name))
    assert info["timestamp"].strftime("%Y-%m-%d %H:%M:%S") == "2026-08-31 06:50:08"
    assert info["timestamp_source"] == "folder_name"


def test_broken_started_at_falls_back_to_file_name(data_dir):
    """Если имя каталога не даёт даты — берёт её из имени файла партии."""
    batch_dir = data_dir / "КОНВЕЙЕР-3-1" / "неизвестная_партия"
    batch_dir.mkdir(parents=True, exist_ok=True)
    named_file = batch_dir / "batch_20260901_120000.json"
    named_file.write_text(
        '{"schema_version": 2, "started_at": "не дата", "counts": {"total": 1, "good": 1}, "parts": []}',
        encoding="utf-8")

    parsed = dp.parse_batch_json(named_file, dp.Diagnostics())
    assert parsed["timestamp"].strftime("%Y-%m-%d %H:%M:%S") == "2026-09-01 12:00:00"
    assert parsed["timestamp_source"] == "file_name"


def test_no_timestamp_anywhere_is_visible(data_dir):
    """Если дата не найдена нигде, выдаёт предупреждение в диагностике, но запись не теряется."""
    batch_dir = data_dir / "КОНВЕЙЕР-3-1" / "без_даты"
    _write_batch_json(batch_dir, started_at=None, total=1, bad=0)

    diagnostics = dp.Diagnostics()
    timestamps, *_ = dp.parse_protocols_for_charts(
        ["КОНВЕЙЕР-3-1"], None, None,
        ["flatness"], 40, diagnostics)
    assert len(timestamps) == 1
    info = dp.get_batch_info(batch_dir, dp.parse_timestamp_from_folder_name(batch_dir.name), diagnostics)
    assert info["timestamp_source"] == "fallback_now"
    assert any("дата" in reason for reason in diagnostics.reasons)


# Терпимость к "нестандартным" файлам


def test_cp1251_file_is_read(data_dir):
    """Файл в cp1251 не роняет чтение (раньше — UnicodeDecodeError)."""
    path = data_dir / "ПЛАНАР-5-1" / "Протокол_2026-08-01_10-00-00.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        '{"defects": [{"type": "good"}, {"type": "Стекло"}]}'.encode("cp1251"))

    timestamps, good, bad, *_ = dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], None, None, ["Стекло"])
    assert len(timestamps) == 1
    assert (good[0], bad[0]) == (1, 1)


def test_broken_and_empty_files_are_skipped_and_counted(data_dir):
    """Битый и пустой файлы пропускаются с диагностикой, остальные читаются."""
    folder = data_dir / "ПЛАНАР-5-1"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Протокол_2026-08-01_10-00-00.json").write_text("{битый", encoding="utf-8")
    (folder / "Протокол_2026-08-02_10-00-00.json").write_text("", encoding="utf-8")
    (folder / "Протокол_2026-08-03_10-00-00.json").write_text(
        '{"defects": [{"type": "good"}]}', encoding="utf-8")

    diagnostics = dp.Diagnostics()
    timestamps, *_ = dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], None, None,
        ["flatness"], 40, diagnostics)
    assert len(timestamps) == 1
    assert diagnostics.files_skipped == 2


def test_deeply_nested_json_is_skipped_not_crashing(data_dir):
    """Глубокая вложенность файла не роняет приложение (раньше — RecursionError)."""
    folder = data_dir / "ПЛАНАР-5-1"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Протокол_2026-08-01_10-00-00.json").write_text(
        "[" * 200_000 + "]" * 200_000, encoding="utf-8")

    diagnostics = dp.Diagnostics()
    timestamps, *_ = dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], None, None,
        ["flatness"], 40, diagnostics)
    assert timestamps == []
    assert diagnostics.files_skipped == 1


def test_workplace_name_cannot_escape_data_dir(data_dir, tmp_path):
    """Значение из state.json не может вывести чтение за пределы каталога данных."""
    outside = tmp_path / "секрет.json"
    outside.write_text('{"defects": [{"type": "good"}]}', encoding="utf-8")

    diagnostics = dp.Diagnostics()
    timestamps, *_ = dp.parse_protocols_for_charts(
        ["../../../.."], None, None,
        ["flatness"], 40, diagnostics)
    assert timestamps == []
    assert diagnostics.has_issues


def test_protocol_payload_type_mismatch_is_tolerated(data_dir):
    """Если ожидался словарь, а пришёл список — файл пропускается с диагностикой."""
    folder = data_dir / "ПЛАНАР-5-1"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Протокол_2026-08-01_10-00-00.json").write_text("[1, 0, 1]", encoding="utf-8")

    diagnostics = dp.Diagnostics()
    timestamps, *_ = dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], None, None,
        ["flatness"], 40, diagnostics)
    assert timestamps == []


def test_missing_data_dir_is_graceful(tmp_path, monkeypatch):
    """Отсутствующий каталог данных ведёт не к падению, а к пустому результату."""
    monkeypatch.setenv("ANALYTICS_DATA_DIR", str(tmp_path / "нет_такого"))
    diagnostics = dp.Diagnostics()
    timestamps, *_ = dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], None, None,
        ["flatness"], 40, diagnostics)
    assert timestamps == []
    assert diagnostics.has_issues
