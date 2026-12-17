import os
import threading
from datetime import datetime
import openpyxl
from openpyxl.utils import get_column_letter
from openpyxl.styles import Font
import pythoncom
import win32com.client as win32

from project.alghorithms.data_parsing import get_statistics_for_period, parse_protocols_for_charts
from project.constants import get_russian_names


def generate_excel_report(workplaces, start_date, end_date, selected_defect_types, product_type, technologist):
    """
    Генерирует объект openpyxl.Workbook с отчётом по результатам инспекции.

    Параметры:
        workplaces            — список выбранных рабочих мест;
        start_date, end_date  — диапазон дат (объекты date, могут быть None);
        selected_defect_types — множество/список выбранных типов дефектов;
        product_type          — наименование типа изделия (для шапки отчёта);
        technologist          — ФИО технолога (для шапки отчёта).

    Возвращает:
        openpyxl.Workbook — сформированную книгу Excel с диаграммами.
    """

    # Получает агрегированную статистику по выбранным рабочим местам за период:
    # total          — всего проверено,
    # good           — количество годных,
    # _              — количество бракованных (не используем, ниже считаем отдельно),
    # defect_counts  — разбивка по типам дефектов.
    total, good, _, defect_counts, _ = get_statistics_for_period(
        workplaces, start_date, end_date, selected_defect_types)

    # Количество бракованных по выбранным типам
    selected_defects_sum = sum(defect_counts.values())
    base = good + selected_defects_sum  # База для расчёта процентов
    if base == 0:  # Защита от деления на ноль
        base = 1

    # Основное рабочее место (используется для получения русских названий дефектов)
    primary_workplace = workplaces[0] if workplaces else "КОНВЕЙЕР-3-1"
    # Отображение технических имён дефектов в русские для данного рабочего места
    russian_names = get_russian_names(primary_workplace)

    # Создаёт новую книгу Excel и активирует первый лист
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Отчет"
    current_date = datetime.now().strftime("%d.%m.%Y %H:%M:%S")  # Текущая дата-время отчёта

    # Заголовок отчёта
    title = ws.cell(row=1, column=1, value="Отчёт по результатам инспекции изделий")
    title.font = Font(size=16, bold=True)
    # Объединяет ячейки A1:H1 для размещения заголовка на всю ширину
    ws.merge_cells('A1:H1')

    # Строка с периодом и датой формирования отчёта
    ws.cell(row=3, column=1, value="Период:")
    # Если границы не заданы — пишет "все"
    period_str = (f"с {start_date.strftime('%Y-%m-%d') if start_date else 'все'} "
                  f"по {end_date.strftime('%Y-%m-%d') if end_date else 'все'}")
    ws.cell(row=3, column=2, value=period_str)
    ws.cell(row=3, column=4, value="Дата формирования:")
    ws.cell(row=3, column=5, value=current_date)

    # Строка с технологом
    ws.cell(row=4, column=1, value="Технолог:")
    ws.cell(row=4, column=2, value=technologist)

    # Строка с типом изделия и списком рабочих мест
    ws.cell(row=5, column=1, value="Выбранный тип изделия:")
    ws.cell(row=5, column=2, value=product_type)
    ws.cell(row=5, column=4, value="Выбранные рабочие места:")
    ws.cell(row=5, column=5, value=", ".join(workplaces))

    # Сводные числовые показатели
    ws.cell(row=7, column=1, value="Количество проверенных изделий:")
    ws.cell(row=7, column=2, value=total)
    ws.cell(row=8, column=1, value="Количество годных изделий:")
    ws.cell(row=8, column=2, value=good)
    ws.cell(row=9, column=1, value="Количество бракованных изделий:")
    ws.cell(row=9, column=2, value=selected_defects_sum)
    ws.cell(row=10, column=1, value="Процент брака:")
    # Процент брака = бракованные / база * 100.
    bad_percent = selected_defects_sum / base * 100
    ws.cell(row=10, column=2, value=f"{bad_percent:.2f}%")

    # Таблица "годные + дефекты" для круговой диаграммы
    current_row = 12
    ws.cell(row=current_row, column=1,
            value="Анализ соотношения годных и бракованных изделий по категориям")
    ws.cell(row=current_row, column=1).font = Font(bold=True)
    current_row += 1

    # Процент годных
    good_percent = (good / base) * 100 if base > 0 else 0
    ws.cell(row=current_row, column=1, value="Годные")
    ws.cell(row=current_row, column=2, value=good)
    ws.cell(row=current_row, column=3, value=f"{good_percent:.2f}%")
    current_row += 1

    pie_start = current_row - 2  # Начало данных для диаграммы (строка с "Годные")

    # Сортировка дефектов по убыванию количества
    for dtype, count in sorted(defect_counts.items(), key=lambda x: x[1], reverse=True):
        if count > 0:
            percent = (count / base) * 100 if base > 0 else 0
            # Перевод технического имени дефекта в русское, если есть отображение
            display_name = russian_names.get(dtype, dtype)
            ws.cell(row=current_row, column=1, value=display_name)
            ws.cell(row=current_row, column=2, value=count)
            ws.cell(row=current_row, column=3, value=f"{percent:.2f}%")
            current_row += 1

    # Круговая диаграмма (годные + дефекты)
    if current_row > pie_start:
        from openpyxl.chart import PieChart, Reference
        pie = PieChart()
        pie.title = "Распределение годных и выбранных дефектов"
        # Источник данных — столбец 2 (количества), строки от начала до текущей
        data = Reference(ws, min_col=2, min_row=pie_start+1, max_row=current_row-1, max_col=2)
        # Подписи категорий — столбец 1 (названия дефектов и "Годные")
        labels = Reference(ws, min_col=1, min_row=pie_start+1, max_row=current_row-1)
        pie.add_data(data, titles_from_data=False)
        pie.set_categories(labels)
        # Подбор высоты диаграммы по числу строк
        row_count = current_row - pie_start - 1
        pie.height = row_count + 2
        ws.add_chart(pie, f"G{pie_start - row_count}")  # диаграмма справа от таблицы

    # Линейные графики по времени
    # timestamps — дни (метки точек); далее берутся первые три списка
    # (timestamps, good_counts, bad_counts): накопительных данных парсер
    # больше не возвращает. Исторически эти колонки писались как «проценты».
    timestamps, cum_rates, file_rates = parse_protocols_for_charts(
        workplaces, start_date, end_date, selected_defect_types
    )[:3]

    if timestamps:
        # Начало блока графиков: либо "текущая + 3", либо минимум 22,
        # чтобы не наложилось на круговую диаграмму
        current_row = max(current_row + 3, 22)
        ws.cell(row=current_row, column=1, value="Накопленная статистика брака")
        ws.cell(row=current_row, column=1).font = Font(bold=True)
        ws.cell(row=current_row, column=7, value="Статистика по протоколам")
        ws.cell(row=current_row, column=7).font = Font(bold=True)
        current_row += 1

        # Заголовки столбцов для обоих блоков
        ws.cell(row=current_row, column=1, value="Время")
        ws.cell(row=current_row, column=2, value="Уровень, %")
        ws.cell(row=current_row, column=7, value="Время")
        ws.cell(row=current_row, column=8, value="Брак, %")

        # Строка, с которой начнутся данные
        data_start = current_row + 1

        # Обе таблицы заполняются параллельно
        for ts, cr, fr in zip(timestamps, cum_rates, file_rates):
            ws.cell(row=data_start, column=1, value=ts.strftime("%Y-%m-%d %H:%M:%S"))
            ws.cell(row=data_start, column=2, value=cr)
            ws.cell(row=data_start, column=7, value=ts.strftime("%Y-%m-%d %H:%M:%S"))
            ws.cell(row=data_start, column=8, value=fr)
            data_start += 1

        # Построение линейных диаграмм
        from openpyxl.chart import LineChart, Reference
        # График 1: накопленная статистика
        chart1 = LineChart()
        chart1.title = "Накопленная статистика"
        data1 = Reference(ws, min_col=2, min_row=current_row+1, max_row=data_start-1, max_col=2)
        cats1 = Reference(ws, min_col=1, min_row=current_row+1, max_row=data_start-1)
        chart1.add_data(data1, titles_from_data=False)
        chart1.set_categories(cats1)
        ws.add_chart(chart1, f"A{data_start+1}")

        # График 2: статистика по протоколам
        chart2 = LineChart()
        chart2.title = "По протоколам"
        data2 = Reference(ws, min_col=8, min_row=current_row+1, max_row=data_start-1, max_col=8)
        cats2 = Reference(ws, min_col=7, min_row=current_row+1, max_row=data_start-1)
        chart2.add_data(data2, titles_from_data=False)
        chart2.set_categories(cats2)
        ws.add_chart(chart2, f"G{data_start+1}")

    # Автоматический подбор ширины колонок под содержимое
    auto_fit_columns(ws)

    return wb


def auto_fit_columns(worksheet):
    """
    Автоматически подбирает ширину всех колонок листа по максимальной длине текста в ячейках.

    Ширина рассчитывается, как len(текст) * 1.1 — небольшой запас для "воздуха" в ячейке.
    """
    # worksheet.columns — итератор по колонкам (каждая колонка — кортеж ячеек)
    for cl in worksheet.columns:
        max_length = 0
        # Буквенное обозначение колонки (A, B, ...)
        column_letter = get_column_letter(cl[0].column)
        # Поиск максимальной длины значения в колонке
        for cell in cl:
            try:
                # None обрабатывается, как пустая строка
                cell_value = str(cell.value) if cell.value is not None else ""
                max_length = max(max_length, len(cell_value))
            except Exception as e:
                print(f"Ошибка автоматического подбора размера ячейки: {e}")

        adjusted_width = max_length * 1.1
        worksheet.column_dimensions[column_letter].width = adjusted_width


def open_excel_and_save_pdf(file_path):
    """
    Открывает указанный Excel-файл в приложении Excel (через COM),
    настраивает параметры страницы для каждого листа и экспортирует книгу
    в PDF рядом с исходным файлом. После завершения — закрывает Excel.

    Работает через win32com, поэтому обязательно требует Windows
    и установленного Microsoft Excel.
    """
    # Инициализирует COM в текущем потоке, иначе win32com.Dispatch не сработает в фоновых потоках.
    pythoncom.CoInitialize()
    excel = None
    wb = None

    try:
        excel = win32.Dispatch("Excel.Application")  # COM-объект Excel
        excel.DisplayAlerts = False

        # Открывает файл по абсолютному пути
        wb = excel.Workbooks.Open(os.path.abspath(file_path))

        # Настраивает параметры страницы для каждого листа книги
        for sheet in wb.Sheets:
            # Ориентация: 2 = альбомная (xlLandscape)
            sheet.PageSetup.Orientation = 2
            # Отключает масштабирование "по размеру окна"
            sheet.PageSetup.Zoom = False
            # Вписать по ширине в 1 страницу
            sheet.PageSetup.FitToPagesWide = 1
            # Вписать по высоте в 1 страницу
            sheet.PageSetup.FitToPagesTall = 1
            # Настройка полей
            sheet.PageSetup.LeftMargin = 10
            sheet.PageSetup.RightMargin = 10
            sheet.PageSetup.TopMargin = 10
            sheet.PageSetup.BottomMargin = 10

        # Формирует путь к будущему PDF
        pdf_path = os.path.splitext(file_path)[0] + ".pdf"
        wb.ExportAsFixedFormat(0, pdf_path)  # 0 = xlTypePDF
        wb.Close(SaveChanges=False)  # без сохранения изменений в XLSX
        excel.Quit()
    except Exception as e:
        print(f"Ошибка при сохранении PDF: {e}")
    finally:
        # Очищает ресурсы даже при исключении
        if wb is not None:
            try:
                wb.Close(SaveChanges=False)
            except Exception as e:
                print(f"Ошибка закрытия книги Excel: {e}")
        if excel is not None:
            try:
                excel.Quit()
            except Exception as e:
                print(f"Ошибка выхода из Excel, аварийный выход: {e}")
        # Снятие COM-инициализации
        pythoncom.CoUninitialize()


def save_report(wb, file_path):
    """
    Сохраняет Workbook в XLSX-файл и асинхронно запускает конвертацию в PDF.

    Конвертация вынесена в отдельный поток-демон, чтобы не блокировать
    интерфейс: сам файл XLSX уже готов, а PDF появится чуть позже.
    """
    # Синхронно сохраняет книгу в XLSX
    wb.save(file_path)
    # Конвертация в PDF в отдельном потоке.
    # За счёт daemon=True поток не будет удерживать приложение при выходе.
    threading.Thread(target=open_excel_and_save_pdf, args=(file_path,), daemon=True).start()
