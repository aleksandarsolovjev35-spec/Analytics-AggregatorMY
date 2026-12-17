"""
Характеризационные тесты Excel-отчёта.

Фиксируют текущее поведение, чтобы будущие правки не меняли отчёт незаметно.

Модуль использует COM-заглушки (`conftest.install_com_stubs`), поэтому
проверяется и в Linux-CI; на Windows заглушки не подставляются.

В текущем коде `generate_excel_report` распаковывает из `get_statistics_for_period`
четыре значения, а функция возвращает пять (`total, good, defective, cleanup, defect_counts`).
Зона заморожена, поэтому код не меняется: дефект зафиксирован отдельным тестом
(`test_save_report_button_currently_fails_with_value_error`), а остальная часть
формирования отчёта проверяется с явной совместимой подстановкой.
"""

from __future__ import annotations

from datetime import date

import pytest

from conftest import install_com_stubs

install_com_stubs()

from project.alghorithms import report_generator as rg          # noqa: E402
from project.alghorithms import data_parsing as dp               # noqa: E402


def _cell_value(sheet, row: int, column: int):
    return sheet.cell(row=row, column=column).value


def _compatible_statistics(*args, **kwargs):
    """
    Подстановка на время тестов: возвращает 4 значения, как ожидает отчёт.

    Это не исправление дефекта, а способ проверить остальную (большую) часть
    формирования отчёта, пока решение по замороженной кнопке не принято.
    """
    total, good, defective, _cleanup, counts = dp.get_statistics_for_period(*args, **kwargs)
    return total, good, defective, counts


@pytest.fixture()
def workbook(sample_data, monkeypatch):
    monkeypatch.setattr(rg, "get_statistics_for_period", _compatible_statistics)
    return rg.generate_excel_report(
        ["ПЛАНАР-5-1"],
        date(2026, 8, 1),
        date(2026, 8, 2),
        ["flatness"],
        "Тестовое изделие",
        "Иванов И.И.",
    )


# Находка: кнопка «Сохранить отчёт» не работает

def test_save_report_button_currently_fails_with_value_error(sample_data):
    """
    Зафиксированный дефект замороженной зоны (есть и в `main`).

    Когда по кнопке будет принято решение и код исправят, этот тест упадёт —
    это ожидаемо: его нужно заменить проверками содержимого отчёта
    (они уже написаны ниже и запускаются с совместимой подстановкой).
    """
    with pytest.raises(ValueError):
        rg.generate_excel_report(
            ["ПЛАНАР-5-1"], date(2026, 8, 1), date(2026, 8, 2),
            ["flatness"], "Тестовое изделие", "Иванов И.И.",
        )


# Содержимое отчёта (заморожено решением п. 6.9)

def test_report_header_and_totals(workbook, sample_data):
    """Шапка и сводные цифры отчёта — как в текущей (замороженной) версии."""
    sheet = workbook.active

    assert sheet.title == "Отчет"
    assert _cell_value(sheet, 3, 1) == "Период:"
    # формат периода — как в текущей (замороженной) версии отчёта
    assert _cell_value(sheet, 3, 2) == "с 2026-08-01 по 2026-08-02"
    assert _cell_value(sheet, 4, 2) == "Иванов И.И."
    assert _cell_value(sheet, 5, 2) == "Тестовое изделие"
    assert _cell_value(sheet, 5, 5) == "ПЛАНАР-5-1"

    total, good, defective, _cleanup, counts = dp.get_statistics_for_period(
        ["ПЛАНАР-5-1"], date(2026, 8, 1), date(2026, 8, 2), ["flatness"]
    )
    assert _cell_value(sheet, 7, 2) == total == 6
    assert _cell_value(sheet, 8, 2) == good == 4
    assert _cell_value(sheet, 9, 2) == defective == 2
    assert _cell_value(sheet, 10, 2) == f"{defective / (good + defective) * 100:.2f}%"
    assert counts == {"flatness": 2}


def test_report_defect_table_lists_selected_types(workbook):
    """Таблица «годные + дефекты» заполняется по выбранным типам."""
    sheet = workbook.active
    values = [sheet.cell(row=row, column=1).value for row in range(12, 20)]
    assert values[0] == "Анализ соотношения годных и бракованных изделий по категориям"
    assert "Годные" in values
    assert "Неплоскостность" in values            # русское имя дефекта

    rows = {_cell_value(sheet, row, 1): row for row in range(12, 20)}
    assert _cell_value(sheet, rows["Годные"], 2) == 4
    assert _cell_value(sheet, rows["Неплоскостность"], 2) == 2


def test_report_contains_charts(workbook):
    """Диаграммы (круговая и линейная) присутствуют — как в текущей версии."""
    sheet = workbook.active
    chart_kinds = [type(chart).__name__ for chart in getattr(sheet, "_charts", [])]
    assert "PieChart" in chart_kinds
    assert "LineChart" in chart_kinds


def test_report_is_saved_as_xlsx(tmp_path, workbook):
    target = tmp_path / "Отчет_тест.xlsx"
    workbook.save(target)
    assert target.exists() and target.stat().st_size > 0


def test_auto_fit_columns_sets_widths(workbook):
    sheet = workbook.active
    sheet.cell(row=1, column=1, value="Длинный заголовок для проверки ширины")
    rg.auto_fit_columns(sheet)
    width = sheet.column_dimensions["A"].width
    assert width is not None and width > 10


# Сохранение XLSX и конвертация в PDF (COM)

def test_save_report_starts_pdf_conversion(tmp_path, workbook, monkeypatch):
    """
    `save_report` сохраняет XLSX и запускает конвертацию в PDF в отдельном потоке.
    Сама конвертация (COM) подменяется — проверяется сценарий сохранения.
    """
    converted: list[str] = []
    monkeypatch.setattr(rg, "open_excel_and_save_pdf", lambda path: converted.append(str(path)))

    target = tmp_path / "Отчет_тест.xlsx"
    rg.save_report(workbook, target)

    assert target.exists()
    assert converted == [str(target)]


def test_open_excel_and_save_pdf_configures_pages_and_exports(tmp_path, monkeypatch):
    """
    Экспорт в PDF (замороженная зона): параметры страницы и вызов
    `ExportAsFixedFormat` выполняются, COM-ресурсы освобождаются.

    Excel подменяется записывающей заглушкой — проверяется последовательность
    действий, а не работа самого Excel.
    """
    calls: dict[str, object] = {}

    class _PageSetup:
        def __setattr__(self, name, value):
            calls.setdefault("page_setup", {})[name] = value      # type: ignore[index]

    class _Sheet:
        PageSetup = _PageSetup()

    class _Workbook:
        Sheets = [_Sheet()]

        def ExportAsFixedFormat(self, kind, path):
            calls["export"] = (kind, path)

        def Close(self, SaveChanges=False):
            calls["close"] = SaveChanges

    class _Workbooks:
        def Open(self, path):
            calls["opened"] = path
            return _Workbook()

    class _Excel:
        DisplayAlerts = True
        Workbooks = _Workbooks()

        def Quit(self):
            calls["quit"] = True

    fake_win32 = type("win32", (), {"Dispatch": staticmethod(lambda name: _Excel())})
    monkeypatch.setattr(rg, "win32", fake_win32)
    monkeypatch.setattr(rg.os.path, "abspath", lambda path: str(path))

    source = tmp_path / "Отчет.xlsx"
    source.write_text("x", encoding="utf-8")
    rg.open_excel_and_save_pdf(source)

    assert calls["opened"] == str(source)
    assert calls["page_setup"]["Orientation"] == 2
    assert calls["page_setup"]["Zoom"] is False
    assert calls["page_setup"]["FitToPagesWide"] == 1
    assert calls["page_setup"]["FitToPagesTall"] == 1
    assert calls["export"] == (0, str(tmp_path / "Отчет.pdf"))   # 0 = xlTypePDF
    assert calls["close"] is False and calls["quit"] is True
