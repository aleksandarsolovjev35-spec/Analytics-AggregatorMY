"""Generate editable SVG IDEF0 diagrams. Run: python diagrams/idef0/generate.py"""
from pathlib import Path
from html import escape

OUT = Path(__file__).resolve().parent
W, H = 1600, 1100
TITLE = 'Контроль и учёт результатов инспекции'


def text(x, y, lines, size=19, anchor='start', line=23, extra=''):
    if isinstance(lines, str):
        lines = [lines]
    spans = ''.join(f'<tspan x="{x}" dy="{0 if i == 0 else line}">{escape(s)}</tspan>' for i, s in enumerate(lines))
    return f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" {extra}>{spans}</text>'


def rect(x, y, w, h, **kw):
    attrs = ' '.join(f'{k.replace("_", "-")}="{v}"' for k, v in kw.items())
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" {attrs}/>'


def path(d, arrow=False, width=1.6):
    return f'<path d="{d}" fill="none" stroke="#000" stroke-width="{width}"' + (' marker-end="url(#arrow)"' if arrow else '') + '/>'


def frame(node, state, context):
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="Arial, DejaVu Sans, sans-serif" role="img" aria-label="IDEF0 {node}, {state}">',
         '<defs><marker id="arrow" markerWidth="9" markerHeight="8" refX="8" refY="4" orient="auto" markerUnits="userSpaceOnUse"><path d="M0 0 L9 4 L0 8 z"/></marker><pattern id="shadow" width="4" height="4" patternUnits="userSpaceOnUse"><path d="M0 4L4 0" stroke="#777" stroke-width="0.6"/></pattern></defs>',
         rect(1, 1, 1598, 1098, fill='#fcfaf7', stroke='#000', stroke_width='2'),
         path('M0 130 H1600 M0 1008 H1600 M140 0 V130 M800 0 V130 M1100 0 V130 M1365 0 V130 M300 1008 V1100 M1180 1008 V1100'),
         path('M800 32 H1365 M800 64 H1365 M800 96 H1365 M830 0 V130'),
         text(8, 23, 'USED AT:', 16), text(148, 23, 'AUTHOR:  Соловьёв А.С.', 16),
         text(148, 52, 'PROJECT:  Analytics Aggregator', 16), text(148, 116, 'NOTES:  1  2  3  4  5  6  7  8  9  10', 16),
         text(838, 23, 'WORKING', 16), text(838, 55, 'DRAFT', 16), text(838, 87, 'RECOMMENDED', 16), text(838, 119, 'PUBLICATION', 16),
         text(1108, 23, 'READER', 16), text(1270, 23, 'DATE', 16), text(1373, 23, 'CONTEXT:', 16),
         text(1480, 84, context, 24, 'middle'), text(8, 1031, 'NODE:', 16), text(150, 1079, node, 25, 'middle'),
         text(308, 1031, 'TITLE:', 16), text(740, 1047, TITLE, 25, 'middle'), text(740, 1080, state, 20, 'middle'), text(1188, 1031, 'NUMBER:', 16)]
    return s


def box(x, y, w, h, lines, num):
    # Hatched drop shadow follows the reference, but remains vector-editable.
    s = [rect(x + 12, y + 12, w, h, fill='url(#shadow)', stroke='none'), rect(x, y, w, h, fill='#fcfaf7', stroke='#000', stroke_width='2.3')]
    first = y + (h - (len(lines)-1)*24)/2 + 6
    s += [text(x + w/2, first, lines, 16 if w == 200 else 19, 'middle', 24), text(x+w-10, y+h-8, str(num), 16, 'end')]
    return s


def context(state, proposed):
    s = frame('A-0', state, 'TOP')
    x, y, w, h = 520, 380, 570, 260
    s += box(x, y, w, h, ['Контролировать корпуса и учитывать', 'результаты инспекции'], 0)
    input_label = ['Коробка корпусов', 'для контроля']
    control_label = ['Параметры анализа', '(период, изделие, рабочие места)'] if proposed else ['Порядок учёта', 'обработанных корпусов']
    s += [path('M30 500 H520', True), text(30, 452, input_label, 18),
          path('M700 155 V380', True), text(710, 220, ['Правила контроля', 'качества'], 18),
          path('M900 155 V380', True), text(910, 220, control_label, 18)]
    if proposed:
        outs = [(['Годные, бракованные', 'и требующие зачистки корпуса'], 430), (['Сводная статистика', 'и графики'], 505), (['Отчёт Excel / PDF'], 585)]
        mechs = [(['Оператор и', 'технолог'], 650), (['Конвейер', 'и его ПО'], 800), (['ИС «Analytics', 'Aggregator»', 'на ПК'], 950)]
    else:
        outs = [(['Годные, бракованные', 'и требующие зачистки корпуса'], 460), (['Запись количества', 'в бумажном журнале'], 565)]
        mechs = [(['Оператор'], 650), (['Конвейер', 'и его ПО'], 800), (['Бумажный', 'журнал'], 950)]
    for label, yy in outs:
        s += [path(f'M1090 {yy} H1560', True), text(1210, yy-22-23*(len(label)-1), label, 18)]
    for i, (label, xx) in enumerate(mechs):
        s += [path(f'M{xx} 970 V640', True), text(xx+10, 705 + 85*i, label, 16, line=20)]
    return s


def detail(state, proposed):
    s = frame('A0', state, 'A-0')
    xs = [125, 390, 655, 920, 1185]
    ys = [230, 335, 440, 545, 650]
    if proposed:
        blocks = [['Подать корпуса', 'на конвейер'], ['Проверить корпуса', 'машинным зрением', 'и найти дефекты'], ['Распределить', 'корпуса'], ['Собрать данные', 'и рассчитать', 'статистику'], ['Построить графики', 'и создать отчёт']]
        links = [['Корпуса'], ['Вердикт', 'и дефекты'], ['Протоколы', 'с дефектами'], ['Сводные', 'данные']]
        controls = ['Правила контроля качества', 'Параметры анализа']
        mechanisms = ['Оператор и технолог', 'Конвейер и его ПО', 'ИС «Analytics Aggregator»']
        outputs = [(['Годные, брак и', 'на зачистку'], 3), (['Сводка и графики'], 5), (['Отчёт Excel / PDF'], 5)]
    else:
        blocks = [['Подать корпуса', 'на конвейер'], ['Проверить корпуса', 'машинным зрением', 'и найти дефекты'], ['Распределить', 'корпуса'], ['Отобразить итоги', 'и виды дефектов'], ['Записать количество', 'в журнал']]
        links = [['Корпуса'], ['Вердикт', 'и дефекты'], ['Итоги и', 'виды дефектов'], ['Общее', 'количество']]
        controls = ['Правила контроля качества', 'Порядок учёта']
        mechanisms = ['Оператор', 'Конвейер и его ПО', 'Бумажный журнал']
        outputs = [(['Годные, брак и', 'на зачистку'], 3), (['Запись в журнале'], 5)]
    # Shared control buses enter each activity at the top.
    for yy, offset, label in [(157, 66, controls[0]), (195, 112, controls[1])]:
        s += [path(f'M{xs[0]+offset} {yy} H{xs[-1]+offset}'), text(240, yy-6, label, 14)]
        for i, (x, y) in enumerate(zip(xs, ys)):
            if (offset == 66 and i in (1, 2)) or (offset == 112 and i in ((3, 4) if proposed else (4,))):
                s += [path(f'M{x+offset} {yy} V{y}', True)]
    # Shared mechanisms enter from below; three separate buses and arrow branches.
    for yy, offset, label in [(884, 50, mechanisms[0]), (925, 95, mechanisms[1]), (966, 145, mechanisms[2])]:
        label_lines = {'Проводник, скрипты и Excel': ['Проводник, скрипты', 'и Excel'], 'ИС «Analytics Aggregator»': ['ИС «Analytics', 'Aggregator»']}.get(label, [label])
        s += [path(f'M{xs[0]+offset} {yy} H1355'), text(1370, yy+5-9*(len(label_lines)-1), label_lines, 14, line=18)]
        for i, (x, y) in enumerate(zip(xs, ys)):
            if (offset == 50 and i in (0, 3, 4)) or (offset == 95 and i in (1, 2)) or (offset == 145 and i in ((3, 4) if proposed else (4,))):
                s += [path(f'M{x+offset} {yy} V{y+100}', True)]
    # Connect blocks through data flows, routed orthogonally.
    s += [path(f'M15 {ys[0]+50} H{xs[0]}', True), text(15, 225, ['Коробка', 'корпусов'], 14, line=18)]
    for i in range(4):
        x1, y1, x2, y2 = xs[i]+200, ys[i]+50, xs[i+1], ys[i+1]+50
        mid = x1+31
        s += [path(f'M{x1} {y1} H{mid} V{y2} H{x2}', True), text(mid+5, y1+20, links[i], 13, line=17)]
    # Sorted items exit activity 3; information outputs leave activity 5.
    s += [path('M855 465 H1545', True), text(1360, 420, outputs[0][0], 14, 'start', 18)]
    if proposed:
        s += [path('M1385 680 H1545', True), text(1395, 668, outputs[1][0], 13),
              path('M1385 725 H1545', True), text(1395, 713, outputs[2][0], 13)]
    else:
        s += [path('M1385 700 H1545', True), text(1395, 678, outputs[1][0], 14, 'start', 18)]
    for i, (x, y) in enumerate(zip(xs, ys)):
        s += box(x, y, 200, 100, blocks[i], i+1)
    return s


def write(name, parts):
    (OUT / name).write_text('\n'.join(parts + ['</svg>']), encoding='utf-8')


write('01-as-is-a-minus-0.svg', context('КАК ЕСТЬ', False))
write('02-as-is-a0.svg', detail('КАК ЕСТЬ', False))
write('03-to-be-a-minus-0.svg', context('КАК ДОЛЖНО БЫТЬ', True))
write('04-to-be-a0.svg', detail('КАК ДОЛЖНО БЫТЬ', True))
