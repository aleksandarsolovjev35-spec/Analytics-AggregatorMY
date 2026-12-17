"""
Применение справочника алиасов имён дефектов.

Справочник `DEFECT_ALIASES` и применяется в сводках, графиках, отчётах и списке чекбоксов.
Тесты фиксируют:
* варианты написания объединяются в одну категорию во всех раскладках
  (ПЛАНАР, ТИР, партии КОНВЕЙЕР);
* имена в состоянии, сохранённом прежней версией, продолжают отмечать нужные чекбоксы;
* у каждого канонического имени есть русская подпись (в интерфейсе не появляется английских слов);
* в сетке типов дефектов — по 5 чекбоксов в колонке и ни одного потерянного.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import install_com_stubs
from project.constants import DEFECT_ALIASES, get_russian_names

install_com_stubs()

from project.alghorithms import data_parsing as dp  # noqa: E402

# Варианты написания, встречающиеся в данных (берутся из DEFECT_ALIASES).
VARIANT_TO_CANONICAL = {
    "window_geometry": "flatness",
    "window_sinks": "sinks",
    "bottom_glass": "glass",
    "contacts_long": "contacts",
    "contacts_short": "contacts",
    "top_contacts": "contacts",
    "long_omission": "omission",
    "short_omission": "omission_short",
    "top_platform": "platform",
}


def _write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _planar_with_variants(data_dir: Path) -> None:
    """ПЛАНАР-файл, в котором каждый дефект записан "своим" вариантом написания."""
    _write(data_dir / "ПЛАНАР-5-1" / "Протокол_2026-08-01_10-00-00.json", {
        "defects": [
            {"cell_number": 1, "type": "good"},
            {"cell_number": 2, "type": "window_geometry"},
            {"cell_number": 3, "type": "window_geometry"},
            {"cell_number": 4, "type": "bottom_glass"},
            {"cell_number": 5, "type": "contacts_long"},
            {"cell_number": 6, "type": "short_omission"},
            {"cell_number": 7, "type": "top_platform"},
        ]
    })


# Сводка и графики: варианты написания объединяются

def test_planar_variant_names_are_merged(data_dir):
    """ПЛАНАР: варианты написания дают одну категорию с суммарным счётчиком."""
    _planar_with_variants(data_dir)

    total, good, defective, cleanup, counts = dp.get_statistics_for_period(
        ["ПЛАНАР-5-1"], None, None, []
    )

    assert counts == {
        "flatness": 2,        # window_geometry, window_geometry
        "glass": 1,           # bottom_glass
        "contacts": 1,        # contacts_long
        "omission_short": 1,  # short_omission
        "platform": 1,        # top_platform
    }
    assert (total, good, defective, cleanup) == (7, 1, 6, 0)
    assert set(counts).isdisjoint(VARIANT_TO_CANONICAL), "варианты не должны попадать в счётчики"


def test_all_defect_counts_returns_only_canonical_names(data_dir):
    """Список чекбоксов строится из канонических имён — "голых" вариантов нет."""
    _planar_with_variants(data_dir)

    counts = dp.get_all_defect_counts(["ПЛАНАР-5-1"], None, None)

    assert sorted(counts) == ["contacts", "flatness", "glass", "omission_short", "platform"]


def test_batch_variant_decisions_are_merged(data_dir):
    """Партии КОНВЕЙЕР: решения по деталям объединяются по справочнику."""
    _write(data_dir / "КОНВЕЙЕР-7-1" / "batch_20260830_120000.json", {
        "schema_version": 2,
        "started_at": "2026-08-30T12:00:00",
        "counts": {"total": 6, "good": 1, "bad": 5, "cleanup": 0},
        "parts": [
            {"part_id": 1, "category": "GOOD"},
            {"part_id": 2, "category": "BAD", "decision": "window_sinks"},
            {"part_id": 3, "category": "BAD", "decision": "window_geometry"},
            {"part_id": 4, "category": "BAD", "decision": "bottom_glass"},
            {"part_id": 5, "category": "BAD", "decision": "top_contacts"},
            {"part_id": 6, "category": "BAD", "decision": "top_platform"},
        ],
    })

    _total, _good, defective, _cleanup, counts = dp.get_statistics_for_period(
        ["КОНВЕЙЕР-7-1"], None, None, [])

    assert counts == {"sinks": 1, "flatness": 1, "glass": 1, "contacts": 1, "platform": 1}
    assert defective == 5


def test_old_batch_ids_are_mapped_and_canonical(data_dir):
    """Старый формат: числовой идентификатор -> имя -> канонический вид."""
    _write(data_dir / "КОНВЕЙЕР-3-2" / "партия_17_2026-03-31_15-55-49" / "batch_statistics.json", {
        "total_checked": 10,
        "defects_by_type": {"2": 3, "3": 1},
    })

    _total, _good, _defective, _cleanup, counts = dp.get_statistics_for_period(
        ["КОНВЕЙЕР-3-2"], None, None, [])

    assert counts == {"flatness": 3, "glass": 1}     # id 2 -> flatness, id 3 -> glass


def test_tir_variant_names_are_merged(data_dir):
    """ТИР: вариант написания в поле `type` тоже приводится к каноническому."""
    _write(data_dir / "ТИР-017-1" / "Протокол_2026-08-01_11-00-00.json", {
        "defects": [
            {"cell_number": 1, "type": "good"},
            {"cell_number": 2, "type": "bottom_glass"},
            {"cell_number": 3, "type": "bottom_glass"},
        ]
    })

    _total, _good, defective, _cleanup, counts = dp.get_statistics_for_period(
        ["ТИР-017-1"], None, None, [])

    assert counts == {"glass": 2}
    assert defective == 2                                 # обе ячейки под одним типом


def test_charts_use_the_same_canonical_names(data_dir):
    """Графики и сводка видят один и тот же тип дефекта: расхождения нет."""
    _planar_with_variants(data_dir)

    charts = dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], None, None, ["flatness"])
    _total, _good, defective, _cleanup, counts = dp.get_statistics_for_period(
        ["ПЛАНАР-5-1"], None, None, ["flatness"])

    assert counts == {"flatness": 2}
    assert defective == 2
    assert charts[2][-1] == 2                             # брак выбранного типа на графике


# Совместимость с состоянием, сохранённым прежней версией

@pytest.mark.parametrize("legacy_name", ["window_geometry", "bottom_glass", "top_contacts"])
def test_legacy_selection_names_still_select_canonical_types(data_dir, legacy_name):
    """В `state.json` могли остаться прежние варианты — выбор должен срабатывать."""
    _planar_with_variants(data_dir)

    _total, _good, defective, _cleanup, counts = dp.get_statistics_for_period(
        ["ПЛАНАР-5-1"], None, None, [legacy_name])

    assert defective == sum(counts.values()) > 0
    assert set(counts).isdisjoint(VARIANT_TO_CANONICAL)


# Подписи в интерфейсе

def test_every_alias_target_has_a_russian_label():
    """У каждой категории, в которую объединяет справочник, есть русская подпись."""
    for workplace in ("ПЛАНАР-5-1", "ТИР-017-1", "КОНВЕЙЕР-7-1"):
        names = get_russian_names(workplace)
        missing = sorted({canonical for canonical in DEFECT_ALIASES.values()
                          if canonical not in names})
        assert not missing, f"{workplace}: нет русских названий для {missing}"


def test_alias_directory_is_taken_from_main_unchanged():
    """Справочник объединений типов дефектов"""
    assert DEFECT_ALIASES["window_geometry"] == "flatness"
    assert DEFECT_ALIASES["window_sinks"] == "sinks"
    assert DEFECT_ALIASES["bottom_glass"] == "glass"
    assert DEFECT_ALIASES["contacts_long"] == DEFECT_ALIASES["contacts_short"] == "contacts"
    assert DEFECT_ALIASES["long_omission"] == "omission"
    assert DEFECT_ALIASES["short_omission"] == "omission_short"
    assert DEFECT_ALIASES["top_platform"] == "platform"


# Сетка чекбоксов: по 5 в колонке, без потерь

def test_split_columns_keeps_every_type():
    from project.application.layers.statistics import (
        DEFECT_TYPES_PER_COLUMN, split_columns)

    assert DEFECT_TYPES_PER_COLUMN == 5
    types = [f"тип-{i}" for i in range(12)]
    columns = split_columns(types)

    assert [len(column) for column in columns] == [5, 5, 2]
    assert [item for column in columns for item in column] == types


class _FakePage:
    """Замена ft.Page: задания выполняются сразу, отрисовка не нужна."""

    def __init__(self) -> None:
        self.overlay: list = []
        self.updates = 0

    def run_thread(self, func):
        func()

    def update(self) -> None:
        self.updates += 1

    def open(self, control) -> None:
        self.overlay.append(control)


def _walk(control):
    """Обходит дерево контролов flet."""
    yield control
    for child in getattr(control, "controls", None) or []:
        yield from _walk(child)
    content = getattr(control, "content", None)
    if content is not None:
        yield from _walk(content)


def _install_state(monkeypatch, state: dict) -> None:
    """Подменяет чтение `state.json` (файл при этом не меняется)."""
    from project.application.layers import statistics

    def fake_read(_path, key, default=None):
        return state.get(key, default)

    monkeypatch.setattr(statistics, "read_from_json", fake_read)


def test_ui_shows_russian_labels_five_per_column(data_dir, monkeypatch):
    """
    Слой статистики: чекбоксы собраны из канонических типов, подписи — русские,
    по 5 в колонке, ни один тип не потерян.
    """
    import flet as ft

    from project.application.layers import statistics

    # Данных больше пяти типов — колонки должны заполняться по пять.
    _write(data_dir / "ПЛАНАР-5-1" / "Протокол_2026-08-01_10-00-00.json", {
        "defects": [
            {"cell_number": 1, "type": "good"},
            *({"cell_number": number, "type": defect_type} for number, defect_type in
              enumerate(["window_geometry", "bottom_glass", "contacts_long", "short_omission",
                         "top_platform", "window_sinks", "long_omission"], start=2)),
        ]
    })
    _install_state(monkeypatch, {
        "product_type": "КЮЯЛ.431433.002",
        "selected_workplaces": ["ПЛАНАР-5-1"],
        "start_date": "2026-08-01",
        "end_date": "2026-08-02",
        "technologist_name": "",
        "selected_defect_types": [],
    })

    layer = statistics.create_statistics_layer(page=_FakePage())

    checkboxes = [control for control in _walk(layer)
                  if isinstance(control, ft.Checkbox) and control.data]
    labels = sorted(checkbox.label for checkbox in checkboxes)

    assert labels, "сетка типов дефектов не заполнилась"
    # Подписи — русские, "голых" английских имён нет.
    assert not [label for label in labels if label in DEFECT_ALIASES]
    assert labels == sorted(
        {"Неплоскостность", "Стекло", "Залив контактов",
         "Опущение по боковой стороне", "Залив монтажки", "Раковины", "Опущение"})

    # Сетка: колонки по 5 чекбоксов (последняя — остаток), все типы на месте.
    columns = [column for row in _walk(layer)
               if isinstance(row, ft.Row) and row.controls
               and all(isinstance(item, ft.Column) for item in row.controls)
               and any(isinstance(chk, ft.Checkbox) and chk.data
                       for column in row.controls for chk in column.controls)
               for column in row.controls]
    assert columns, "сетка типов дефектов не найдена"
    sizes = [len(column.controls) for column in columns]
    assert sizes == [5, 2], f"ожидались колонки по 5, получено {sizes}"
    assert sum(sizes) == len(labels)


def test_pie_legend_never_shows_bare_english_names():
    """
    Легенда круговой диаграммы: если локальная палитра рабочего места не
    описывает тип дефекта, подпись берётся из общего справочника.

    Иначе для КОНВЕЙЕР-3-1 (в его палитре нет залива контактов) в легенде появилось бы `contacts`.
    """
    import flet as ft

    from project.application.addition.chart_builder import update_pie_chart
    from project.application.addition.colors import color_mode

    column = ft.Column()
    update_pie_chart(
        column, ft.PieChart(), 5, {"contacts": 1, "flatness": 2},
        ["contacts", "flatness"], "КОНВЕЙЕР-3-1", color_mode(),
        ft.Container(), ft.Text(), ft.Text(), ft.Text(), cleanup=0)

    labels = [control.value for control in _walk(column)
              if isinstance(control, ft.Text) and control.value and "деф." in control.value]

    assert any(label.startswith("Залив контактов:") for label in labels)
    assert not [label for label in labels
                if any(label.startswith(variant) for variant in DEFECT_ALIASES)]


# Терпимость чтения

def test_unhashable_defect_type_does_not_break_reading(data_dir):
    """
    Непригодное значение в поле `type` больше не роняет разбор.

    Элемент со списочным типом дефекта пропускается, остальное читается как прежде.
    """
    _write(data_dir / "ПЛАНАР-5-1" / "Протокол_2026-08-01_10-00-00.json", {
        "defects": [
            {"cell_number": 1, "type": "good"},
            {"cell_number": 2, "type": ["непригодно"]},
            {"cell_number": 3, "type": "bottom_glass"},
        ]
    })

    _total, _good, _defective, _cleanup, counts = dp.get_statistics_for_period(
        ["ПЛАНАР-5-1"], None, None, [])

    assert counts == {"glass": 1}
