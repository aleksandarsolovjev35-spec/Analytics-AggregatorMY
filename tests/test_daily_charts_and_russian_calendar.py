"""
Тесты требований по графикам и календарю:
* графики группируются по календарным дням, а не по файлам/партиям;
  дни без партий не отображаются; при >40 выбранных дней — укрупнение раз в k дней;
* календарь в российской нотации "Пн Вт Ср Чт Пт Сб Вс" (неделя с понедельника);
* левый график — "После возврата" (`returned: true`),
  правый — "Первичная проверка" (поля нет или `returned: false`); на обоих три линии.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import flet as ft
import pytest

from conftest import install_com_stubs

install_com_stubs()

from project.alghorithms import data_parsing as dp  # noqa: E402
from project.application.addition.chart_builder import (  # noqa: E402
    PRIMARY_CHART_TITLE,
    RETURN_CHART_TITLE,
    create_defect_rate_charts,
)
from project.application.addition.russian_calendar import (  # noqa: E402
    CALENDAR_DIALOG_BG,
    CALENDAR_SELECTED_TEXT,
    MONTH_NAMES_RU,
    WEEKDAY_NAMES_RU,
    RussianCalendarPicker,
    month_grid,
    shift_month,
)
from project.constants import CATEGORY_COLORS, CATEGORY_NAMES  # noqa: E402


def _write_planar(folder, moment: datetime, defects: list[str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    payload = {"defects": [{"type": name} for name in defects]}
    (folder / f"Протокол_{moment:%Y-%m-%d_%H-%M-%S}.json").write_text(
        json.dumps(payload), encoding="utf-8")


# Группировка по дням


def test_several_batches_in_one_day_are_summed_into_one_point(data_dir):
    """Несколько партий за один день объединяются в одну точка с суммой показателей."""
    folder = data_dir / "ПЛАНАР-5-1"
    _write_planar(
        folder, datetime(2026, 8, 1, 10, 0, 0), ["good", "flatness"])
    _write_planar(
        folder, datetime(2026, 8, 1, 15, 0, 0), ["good", "good", "flatness"])
    _write_planar(
        folder, datetime(2026, 8, 2, 10, 0, 0), ["good"])

    timestamps, good, bad, cleanup = dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], None, None, ["flatness"])

    assert [ts.date() for ts in timestamps] == [date(2026, 8, 1), date(2026, 8, 2)]
    assert good == [3, 1]          # (1+2) годных за 01.08, 1 за 02.08
    assert bad == [2, 0]           # 2 flatness за 01.08
    assert cleanup == [0, 0]


def test_day_without_batches_is_not_displayed(data_dir):
    """Дни без партий не дают точек на графике (не нулевых, а отсутствующих)."""
    folder = data_dir / "ПЛАНАР-5-1"
    _write_planar(
        folder, datetime(2026, 8, 1, 10, 0, 0), ["good"])
    _write_planar(
        folder, datetime(2026, 8, 5, 10, 0, 0), ["flatness"])

    timestamps, good, bad, *_ = dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], date(2026, 8, 1),
        date(2026, 8, 10), ["flatness"])

    assert [ts.date() for ts in timestamps] == [date(2026, 8, 1), date(2026, 8, 5)]
    assert good == [1, 0] and bad == [0, 1]


def test_batch_and_file_layouts_group_together_by_day(data_dir):
    """Партия и файл одного дня (разные рабочие места) складываются в одну точку."""
    _write_planar(
        data_dir / "ПЛАНАР-5-1", datetime(2026, 8, 1, 10, 0, 0),
        ["good", "flatness"])
    batch_dir = data_dir / "КОНВЕЙЕР-3-1" / "batch_20260801_120000"
    batch_dir.mkdir(parents=True, exist_ok=True)
    (batch_dir / "batch.json").write_text(json.dumps({
        "schema_version": 2, "started_at": "2026-08-01T12:00:00",
        "counts": {"total": 2, "good": 1, "bad": 1, "cleanup": 0},
        "parts": [{"part_id": 1, "category": "GOOD"},
                  {"part_id": 2, "category": "BAD", "decision": "flatness"}],
    }), encoding="utf-8")

    timestamps, good, bad, *_ = dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1", "КОНВЕЙЕР-3-1"], None, None, ["flatness"])

    assert len(timestamps) == 1
    assert (good[0], bad[0]) == (2, 2)


# Укрупнение при >40 днях


@pytest.mark.parametrize("selected_days,expected_step", [
    (1, 1), (40, 1),
    (41, 2), (80, 2), (81, 3),
    (120, 3), (121, 4),
])
def test_chart_bucket_step(selected_days, expected_step):
    """k = ceil(selected_days / 40): во сколько раз дней больше 40."""
    assert dp.chart_bucket_step(selected_days, 40) == expected_step


def test_more_than_40_selected_days_are_bucketed_by_k(data_dir):
    """90 выбранных дней -> k=3: точки раз в 3 дня, суммы сохранены."""
    folder = data_dir / "ПЛАНАР-5-1"
    start = datetime(2026, 8, 1, 10, 0, 0)
    for index in range(90):
        _write_planar(folder, start + timedelta(days=index), ["good", "flatness"])

    timestamps, good, bad, *_ = dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], date(2026, 8, 1),
        date(2026, 10, 29), ["flatness"], 40)

    assert len(timestamps) == 30                      # 90 / 3
    assert [ts.date() for ts in timestamps[:3]] == [
        date(2026, 8, 1), date(2026, 8, 4), date(2026, 8, 7)]
    assert good == [3] * 30 and bad == [3] * 30       # по 3 дня в корзине


def test_bucket_step_uses_selected_range_not_only_data_days(data_dir):
    """
    Шаг зависит от числа выбранных через календари дней, а не от числа дней с данными:
    широкий диапазон с редкими данными всё равно укрупняется.
    """
    folder = data_dir / "ПЛАНАР-5-1"
    _write_planar(
        folder, datetime(2026, 8, 1, 10, 0, 0), ["good", "flatness"])
    _write_planar(
        folder, datetime(2026, 8, 2, 10, 0, 0), ["good"])

    # 90 дней в диапазоне -> k=3, оба дня попадают в первую корзину
    timestamps, good, bad, *_ = dp.parse_protocols_for_charts(
        ["ПЛАНАР-5-1"], date(2026, 8, 1), date(2026, 10, 29), ["flatness"], 40)

    assert len(timestamps) == 1
    assert (good[0], bad[0]) == (2, 1)


def test_group_records_by_day_and_selected_days_helpers():
    records = [
        {"timestamp": datetime(2026, 8, 1, 10, 0),
         "total": 2, "good": 1, "bad": 1, "cleanup": 0},
        {"timestamp": datetime(2026, 8, 1, 18, 0),
         "total": 3, "good": 2, "bad": 0, "cleanup": 1},
        {"timestamp": None, "total": 9, "good": 9, "bad": 0, "cleanup": 0},
    ]
    daily = dp.group_records_by_day(records)
    assert daily == {date(2026, 8, 1): {"total": 5, "good": 3, "bad": 1, "cleanup": 1}}
    assert dp.selected_days_count(daily, date(2026, 8, 1), date(2026, 8, 10)) == 10
    assert dp.selected_days_count(daily, None, None) == 1


# Русский календарь ZOV


def test_weekday_names_are_russian_monday_first():
    assert WEEKDAY_NAMES_RU == ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    assert MONTH_NAMES_RU[7] == "Август"


def test_month_grid_starts_on_monday():
    # 01.08.2026 — суббота: в первой неделе Пн–Пт пустые, Сб=1, Вс=2
    grid = month_grid(2026, 8)
    assert grid[0] == [None, None, None, None, None, date(2026, 8, 1), date(2026, 8, 2)]
    assert all(len(week) == 7 for week in grid)
    days = [day for week in grid for day in week if day is not None]
    assert days == [date(2026, 8, day) for day in range(1, 32)]


def test_shift_month_crosses_year_boundary():
    assert shift_month(2026, 12, 1) == (2027, 1)
    assert shift_month(2026, 1, -1) == (2025, 12)
    assert shift_month(2026, 8, 1) == (2026, 9)


def _walk(control):
    yield control
    for child in getattr(control, "controls", None) or []:
        yield from _walk(child)
    content = getattr(control, "content", None)
    if content is not None:
        yield from _walk(content)


def test_calendar_dialog_shows_russian_weekdays_and_month():
    picker = RussianCalendarPicker(
        None, first_date=date(2026, 1, 1), last_date=date(2026, 12, 31),
        initial_date=date(2026, 8, 15))

    texts = [c.value for c in _walk(picker.dialog) if isinstance(c, ft.Text)]
    assert WEEKDAY_NAMES_RU == [t for t in texts if t in WEEKDAY_NAMES_RU]
    assert "Август 2026" in texts


def _month_label_text(picker) -> str:
    """Текст заголовка месяца ("Август 2026") из диалога календаря."""
    for c in _walk(picker.dialog):
        if (isinstance(c, ft.Text) and c.value and len(c.value.split()) == 2
                and c.value.split()[-1].isdigit()):
            return c.value
    raise AssertionError("Заголовок месяца не найден")


def test_calendar_selection_calls_back_and_respects_bounds():
    selected = []
    picker = RussianCalendarPicker(
        None, first_date=date(2026, 8, 10), last_date=date(2026, 8, 20),
        initial_date=date(2026, 8, 15), on_select=selected.append)

    picker._on_day_selected(date(2026, 8, 12))
    assert selected == [date(2026, 8, 12)]
    assert picker.selected_date == date(2026, 8, 12)

    # вне границ — выбор не принимается
    picker._on_day_selected(date(2026, 8, 9))
    picker._on_day_selected(date(2026, 8, 21))
    assert selected == [date(2026, 8, 12)]

    # листание за границы диапазона запрещено
    picker._shift(-1)
    assert _month_label_text(picker) == "Август 2026"
    picker._shift(1)
    assert _month_label_text(picker) == "Август 2026"


def test_calendar_accepts_saved_string_date():
    picker = RussianCalendarPicker(
        None, first_date=date(2026, 1, 1), last_date=date(2026, 12, 31),
        initial_date="2026-03-05")
    assert picker.selected_date == date(2026, 3, 5)
    assert _month_label_text(picker) == "Март 2026"


# Графики: первичная проверка и после возврата


def _texts(container) -> list[str]:
    return [c.value for c in _walk(container) if isinstance(c, ft.Text) and c.value]


def _line_charts(container) -> list:
    return [c for c in _walk(container) if isinstance(c, ft.LineChart)]


def _legend_colors(container) -> list:
    chart = _line_charts(container)[0]
    return [series.color for series in chart.data_series]


def test_y_axis_step_stays_bounded_for_huge_totals():
    """Большое число записей не раздувает ось до сотен тысяч подписей."""
    from project.application.addition.chart_builder import MAX_Y_LABELS, y_axis_step

    assert y_axis_step(8) == 1
    assert y_axis_step(40) == 5
    step = y_axis_step(50_000_000)
    assert step >= 1
    assert 50_000_000 // step + 1 <= MAX_Y_LABELS


def test_charts_without_returned_flag_go_to_primary(sample_data):
    """В случае отсутствия поля returned все точки на правом графике, левый пуст."""
    charts = create_defect_rate_charts(["ПЛАНАР-5-1"], None, None, ["flatness"])
    left, right = charts

    assert any(RETURN_CHART_TITLE in text for text in _texts(left))
    assert any(PRIMARY_CHART_TITLE in text for text in _texts(right))
    assert any("отсутствуют" in text for text in _texts(left))
    assert _line_charts(left) == []

    assert _legend_colors(right) == [
        CATEGORY_COLORS["good"], CATEGORY_COLORS["bad"], CATEGORY_COLORS["cleanup"]]
    right_texts = _texts(right)
    assert any(CATEGORY_NAMES["good"] in text for text in right_texts)
    assert any(CATEGORY_NAMES["bad"] in text for text in right_texts)
    assert any(CATEGORY_NAMES["cleanup"] in text for text in right_texts)
    assert not any("Возврат (нет данных)" in text for text in right_texts + _texts(left))


def test_returned_flag_splits_primary_and_return_charts(data_dir):
    """В случае returned true — левый график, false и отсутствие поля — правый."""
    batch = data_dir / "КОНВЕЙЕР-3-1" / "batch_return"
    batch.mkdir(parents=True)
    (batch / "batch.json").write_text(json.dumps({
        "schema_version": 3,
        "started_at": "2026-08-01T09:00:00",
        "returned": True,
        "operator": "Иванов Иван Иванович",
        "counts": {"total": 3, "good": 1, "bad": 1, "cleanup": 1},
        "parts": [
            {"category": "GOOD", "operator": "Иванов Иван Иванович"},
            {"category": "BAD", "decision": "flatness", "operator": "Петров Пётр Петрович"},
            {"category": "CLEANUP", "decision": "sinks"},
        ],
    }), encoding="utf-8")

    primary_only = data_dir / "КОНВЕЙЕР-3-1" / "batch_primary"
    primary_only.mkdir()
    (primary_only / "batch.json").write_text(json.dumps({
        "schema_version": 3,
        "started_at": "2026-08-01T12:00:00",
        "returned": False,
        "counts": {"total": 2, "good": 2, "bad": 0, "cleanup": 0},
        "parts": [{"category": "GOOD"}, {"category": "GOOD"}],
    }), encoding="utf-8")

    # Поля returned нет — тоже первичная проверка, другой день.
    missing = data_dir / "КОНВЕЙЕР-3-1" / "batch_legacy"
    missing.mkdir()
    (missing / "batch.json").write_text(json.dumps({
        "schema_version": 2,
        "started_at": "2026-08-02T08:00:00",
        "counts": {"total": 1, "good": 1, "bad": 0, "cleanup": 0},
        "parts": [{"category": "GOOD"}],
    }), encoding="utf-8")

    primary_ts, primary_good, primary_bad, primary_cleanup = dp.parse_protocols_for_charts(
        ["КОНВЕЙЕР-3-1"], None, None, ["flatness"], returned=False)
    return_ts, return_good, return_bad, return_cleanup = dp.parse_protocols_for_charts(
        ["КОНВЕЙЕР-3-1"], None, None, ["flatness"], returned=True)

    assert [ts.date() for ts in return_ts] == [date(2026, 8, 1)]
    # 1 годное, 1 flatness (брак включает cleanup: 1+1), cleanup 1
    assert (return_good, return_bad, return_cleanup) == ([1], [2], [1])

    assert [ts.date() for ts in primary_ts] == [date(2026, 8, 1), date(2026, 8, 2)]
    assert primary_good == [2, 1]
    assert primary_bad == [0, 0]
    assert primary_cleanup == [0, 0]

    charts = create_defect_rate_charts(["КОНВЕЙЕР-3-1"], None, None, ["flatness"])
    left, right = charts
    assert _line_charts(left) and _line_charts(right)
    assert any(RETURN_CHART_TITLE in text for text in _texts(left))
    assert any(PRIMARY_CHART_TITLE in text for text in _texts(right))
    assert _legend_colors(left) == _legend_colors(right) == [
        CATEGORY_COLORS["good"], CATEGORY_COLORS["bad"], CATEGORY_COLORS["cleanup"]]


def test_json_returned_flag_treats_missing_and_false_string_as_primary():
    assert dp.json_returned_flag({"returned": True}) is True
    assert dp.json_returned_flag({"returned": False}) is False
    assert dp.json_returned_flag({}) is False
    assert dp.json_returned_flag({"returned": None}) is False
    assert dp.json_returned_flag({"returned": "false"}) is False
    assert dp.json_returned_flag([1, 0, 1]) is False


def test_schema_version_2_defaults_operator_none_and_returned_false():
    """Версия 2 без полей и версия 3 с null дают одни и те же умолчания."""
    assert dp.json_operator({}) is None
    assert dp.json_operator({"operator": None}) is None
    assert dp.json_operator({"operator": "  "}) is None
    assert dp.json_operator({"schema_version": 3, "operator": " Иванов "}) == "Иванов"
    assert dp.json_returned_flag({"schema_version": 2}) is False
    assert dp.json_returned_flag({"schema_version": 3, "returned": None}) is False


def test_operator_names_ignore_symlink_cycles(data_dir):
    """Цикл ссылок в каталоге данных не должен зацикливать сбор имён."""
    folder = data_dir / "КОНВЕЙЕР-3-1"
    folder.mkdir(parents=True)
    (folder / "batch.json").write_text(
        json.dumps({"operator": "Иванов Иван Иванович"}), encoding="utf-8")
    (folder / "loop").symlink_to(folder, target_is_directory=True)

    assert dp.collect_operator_names(data_dir) == ["Иванов Иван Иванович"]


def test_operator_names_do_not_walk_measurement_arrays(data_dir):
    """Тысячи файлов с массивами измерений не должны обходиться ради имени."""
    folder = data_dir / "КОНВЕЙЕР-3-1"
    folder.mkdir(parents=True)
    (folder / "batch.json").write_text(json.dumps({
        "schema_version": 2,
        "operator": None,
        "measurements": list(range(20_000)),
        "parts": [{"operator": "Петров Пётр", "points": list(range(20_000))}],
    }), encoding="utf-8")

    assert dp.collect_operator_names(data_dir) == ["Петров Пётр"]


def test_operator_names_come_from_operator_field_only(data_dir):
    """Список технологов берётся из поля operator, включая каждую деталь; массив operators не читается."""
    folder = data_dir / "КОНВЕЙЕР-3-1" / "batch_ops"
    folder.mkdir(parents=True)
    (folder / "batch.json").write_text(json.dumps({
        "operator": " Иванов Иван Иванович ",
        "operators": ["Только В Массиве"],
        "parts": [{"operator": "Петров Пётр Петрович"}, {"operator": ""}],
    }), encoding="utf-8")
    (data_dir / "пусто.json").write_text("{", encoding="utf-8")

    assert dp.collect_operator_names(data_dir) == [
        "Иванов Иван Иванович", "Петров Пётр Петрович"]


def test_technologist_filter_keeps_only_json_where_name_is_present(data_dir):
    """"Все" — все файлы; конкретное имя — только JSON, где он указан."""
    shared = data_dir / "КОНВЕЙЕР-3-1" / "batch_shared"
    shared.mkdir(parents=True)
    (shared / "batch.json").write_text(json.dumps({
        "schema_version": 3,
        "started_at": "2026-08-01T09:00:00",
        "returned": True,
        "operator": "Иванов Иван Иванович",
        "operators": ["Петров Пётр Петрович"],
        "counts": {"total": 3, "good": 1, "bad": 1, "cleanup": 1},
        "parts": [
            {"category": "GOOD", "decision": "none", "operator": "Иванов Иван Иванович"},
            {
                "category": "BAD", "decision": "contacts_long",
                "operator": "Петров Пётр Петрович",
                "defects": ["contacts_long", "glass"],
            },
            {"category": "CLEANUP", "decision": "sinks", "operator": "Иванов Иван Иванович"},
        ],
    }), encoding="utf-8")

    other = data_dir / "КОНВЕЙЕР-3-1" / "batch_other"
    other.mkdir()
    (other / "batch.json").write_text(json.dumps({
        "schema_version": 3,
        "started_at": "2026-08-02T09:00:00",
        "returned": False,
        "operator": "Сидоров Сидор",
        "counts": {"total": 1, "good": 0, "bad": 1, "cleanup": 0},
        "parts": [{"category": "BAD", "decision": "flatness", "operator": "Сидоров Сидор"}],
    }), encoding="utf-8")

    workplaces = ["КОНВЕЙЕР-3-1"]
    # contacts_long в справочнике канонизируется в contacts.
    all_total, all_good, all_bad, all_cleanup, all_counts = dp.get_statistics_for_period(
        workplaces, None, None, ["contacts", "flatness", "sinks"])
    # Зачистка считается отдельно и не входит в брак: 4 / 0 годных / 2 брака / 1 зачистка,
    # плюс flatness из второго файла.
    assert (all_total, all_good, all_bad, all_cleanup) == (4, 0, 3, 1)
    assert all_counts["contacts"] == 1
    assert all_counts["sinks"] == 1
    assert all_counts["flatness"] == 1

    ivanov = dp.get_statistics_for_period(
        workplaces, None, None, ["contacts", "flatness", "sinks"],
        operator="Иванов Иван Иванович")
    # Файл целиком: имя есть на корне и в parts, чужие части того же JSON остаются.
    assert ivanov[:4] == (3, 0, 2, 1)
    assert ivanov[4]["contacts"] == 1
    assert "flatness" not in ivanov[4]

    petrov = dp.get_statistics_for_period(
        workplaces, None, None, ["contacts"], operator="Петров Пётр Петрович")
    assert petrov[:4] == (3, 1, 1, 1)

    assert dp.get_statistics_for_period(
        workplaces, None, None, ["flatness"], operator="Нет такого")[:4] == (0, 0, 0, 0)
    # "Все" — пустой фильтр, как отсутствие аргумента.
    assert dp.get_statistics_for_period(
        workplaces, None, None, ["flatness"], operator=None)[0] == 4
    assert dp.get_statistics_for_period(
        workplaces, None, None, ["flatness"], operator="")[0] == 4

    # Массив operators сам по себе файл не включает.
    assert dp.payload_has_operator(
        {"operators": ["Только В Массиве"], "parts": []}, "Только В Массиве") is False
    assert dp.payload_has_operator(
        {"operator": "Иванов Иван Иванович"}, "Иванов Иван Иванович") is True

    primary, after_return = dp.chart_series_by_return(
        workplaces, None, None, ["contacts", "sinks"],
        operator="Иванов Иван Иванович")
    assert primary[0] == []
    assert [ts.date() for ts in after_return[0]] == [date(2026, 8, 1)]
    # На графике bad включает cleanup: contacts 1 + sinks 1 + cleanup 1.
    assert after_return[1:] == ([0], [3], [1])

    charts = create_defect_rate_charts(
        workplaces, None, None, ["contacts"], operator="Сидоров Сидор")
    left, right = charts
    assert _line_charts(left) == []
    assert _line_charts(right)


def test_inverted_period_is_not_applied():
    """Начало позже окончания не даёт нового значения поля."""
    from project.application.layers.statistics import apply_selected_date

    new_value, error = apply_selected_date(
        date(2026, 10, 10), is_start=True,
        start_value="2026-08-01", end_value="2026-10-08")
    assert new_value is None
    assert error == "Дата начала периода (10.10.2026) позже даты окончания (08.10.2026)."

    new_value, error = apply_selected_date(
        date(2026, 10, 7), is_start=False, start_value="2026-10-10", end_value="2026-10-12")
    assert new_value is None
    assert "07.10.2026" in error and "10.10.2026" in error

    new_value, error = apply_selected_date(
        date(2026, 10, 8), is_start=True, start_value="2026-08-01", end_value="2026-10-08")
    assert error is None and new_value == "2026-10-08"


def test_period_error_dialog_is_not_opened_in_the_same_call():
    """
    Окно ошибки не открывается синхронно, иначе оно накладывается
    на только что закрытый календарь и окно приложения зависает.
    """
    import asyncio

    from project.application.addition.error_message import show_error

    class _Page:
        def __init__(self) -> None:
            self.opened: list = []
            self.scheduled: list = []

        def run_task(self, handler):
            self.scheduled.append(handler)

        def open(self, control) -> None:
            control.open = True
            self.opened.append(control)

    page = _Page()
    show_error("Некорректный период", "Дата начала периода позже даты окончания.", page)
    assert page.opened == []
    assert len(page.scheduled) == 1

    asyncio.run(page.scheduled[0]())
    assert len(page.opened) == 1
    assert page.opened[0].modal is True
    assert page.opened[0].open is True


def test_technologist_dropdown_defaults_to_all_and_lists_operators(data_dir, monkeypatch):
    """Поле "ФИО технолога" заменено списком: "Все" и имена из operator."""
    from project.application.layers import statistics

    folder = data_dir / "КОНВЕЙЕР-3-1" / "batch_ops"
    folder.mkdir(parents=True)
    (folder / "batch.json").write_text(json.dumps({
        "started_at": "2026-08-01T10:00:00",
        "operator": "Сидоров Сидор Сидорович",
        "counts": {"total": 1, "good": 1, "bad": 0, "cleanup": 0},
        "parts": [{"category": "GOOD", "operator": "Кузнецова Анна"}],
    }), encoding="utf-8")

    state = {
        "product_type": "КЮЯЛ.431433.002",
        "selected_workplaces": ["КОНВЕЙЕР-3-1"],
        "start_date": "2026-08-01",
        "end_date": "2026-08-02",
        "technologist_name": "",
        "selected_defect_types": ["general_defect"],
    }
    monkeypatch.setattr(
        statistics, "read_from_json", lambda _path, key, default=None: state.get(key, default))
    monkeypatch.setattr(statistics, "write_to_json", lambda *_args, **_kwargs: None)

    class _Page:
        def __init__(self) -> None:
            self.overlay: list = []
            self.updates_before_mount = 0

        def run_thread(self, func):
            # Как flet: поток стартует сразу, но page.add ещё не вернулся.
            # Обновление страницы до монтирования слоя окно не рисует.
            func()

        def update(self) -> None:
            if not getattr(self, "_statistics_layer_mounted", False):
                self.updates_before_mount += 1

        def open(self, control) -> None:
            self.overlay.append(control)

    page = _Page()
    layer = statistics.create_statistics_layer(page=page)
    assert page.updates_before_mount == 0
    dropdowns = [control for control in _walk(layer)
                 if isinstance(control, ft.Dropdown) and control.label == "Технолог"]
    assert len(dropdowns) == 1
    keys = [option.key for option in dropdowns[0].options]
    assert keys[0] == "Все"
    assert "Сидоров Сидор Сидорович" in keys
    assert "Кузнецова Анна" in keys
    assert dropdowns[0].value == "Все"
    assert not any(getattr(control, "label", None) == "ФИО технолога" for control in _walk(layer))


def test_calendar_restore_selection_reverts_rejected_day():
    picker = RussianCalendarPicker(
        None, first_date=date(2026, 1, 1), last_date=date(2026, 12, 31),
        initial_date=date(2026, 10, 8))
    picker.selected_date = date(2026, 10, 10)
    picker._year, picker._month = 2026, 10
    picker.restore_selection("2026-10-08")
    assert picker.selected_date == date(2026, 10, 8)
    assert _month_label_text(picker) == "Октябрь 2026"


def test_charts_have_no_cumulative_series(sample_data):
    """Накопительных процентов на экране больше нет (ни в легенде, ни в данных)."""
    charts = create_defect_rate_charts(["ПЛАНАР-5-1"], None, None, ["flatness"])
    for chart_container in charts:
        texts = _texts(chart_container)
        assert not any("%" in text for text in texts)
        assert not any("Накоплен" in text for text in texts)


def test_calendar_is_always_light_themed():
    """Календарь всегда светлый, даже если основное окно — в тёмной теме."""
    picker = RussianCalendarPicker(
        None, first_date=date(2026, 1, 1), last_date=date(2026, 12, 31),
        initial_date=date(2026, 8, 15))

    assert picker.dialog.bgcolor == CALENDAR_DIALOG_BG == "#ffffff"
    assert picker.app_colors["background"] != "#434e54"      # это тёмная тема
    assert picker.app_colors["text"] == "#343e43"            # светлый текст — тёмный
    # текст на выбранной ячейке — светлый на синем
    selected = next(c for c in _walk(picker.dialog)
                    if getattr(c, "data", None) == date(2026, 8, 15))
    assert selected.content.color == CALENDAR_SELECTED_TEXT
