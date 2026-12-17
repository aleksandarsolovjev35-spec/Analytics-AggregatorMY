"""Generate the organization chart from the user's description."""
from pathlib import Path
from html import escape

OUT = Path(__file__).resolve().parent / '00-org-structure.svg'
parts = ['''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1500 820" role="img" aria-label="Организационная структура предприятия" font-family="Arial, DejaVu Sans, sans-serif">
<rect width="1500" height="820" fill="white"/>
<defs><marker id="arrow" markerWidth="9" markerHeight="8" refX="8" refY="4" orient="auto" markerUnits="userSpaceOnUse"><path d="M0 0 L9 4 L0 8 z" fill="#555"/></marker></defs>
''']


def text(x, y, lines, size=22, color='#20252b', step=29):
    spans = ''.join(f'<tspan x="{x}" dy="{0 if i == 0 else step}">{escape(line)}</tspan>' for i, line in enumerate(lines))
    parts.append(f'<text x="{x}" y="{y}" text-anchor="middle" font-size="{size}" fill="{color}">{spans}</text>')


def block(x, y, w, h, title, description=None, highlight=False):
    fill = '#e3edfc' if highlight else '#fff'
    stroke = '#81a5d6' if highlight else '#666'
    parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
    if description:
        text(x+w/2, y+36, title, 20, step=25)
        text(x+w/2, y+h-16-(len(description)-1)*20, description, 15, '#555f6b', 20)
    else:
        text(x+w/2, y+h/2+8-(len(title)-1)*14, title, 22, step=28)


# Solid lines show the confirmed department hierarchy; dashed lines indicate functional interactions.
parts.append('<path d="M750 130 V185 M290 185 H1210 M290 185 V240 M750 185 V240 M1210 185 V240 M1210 360 V425" stroke="#555" stroke-width="2" fill="none"/>')
parts.append('<path d="M1210 545 V610" stroke="#555" stroke-width="2" stroke-dasharray="9 6" fill="none"/>')
parts.append('<path d="M1040 490 H750 V360" stroke="#555" stroke-width="2" stroke-dasharray="9 6" fill="none" marker-end="url(#arrow)"/>')
text(895, 478, ['Обращение при неисправностях'], 14, '#555f6b')
block(580, 40, 340, 90, ['Директор завода'])
block(120, 240, 340, 120, ['Отдел технического', 'контроля (ОТК)'], ['Независимый выборочный', 'контроль качества'])
block(580, 240, 340, 120, ['Отдел технической', 'поддержки'], ['Неисправности ПО', 'и оборудования'])
block(1040, 240, 340, 120, ['Производственный цех'])
block(1040, 425, 340, 120, ['Технолог цеха'], ['Контролирует работу конвейеров'], True)
block(1040, 610, 340, 120, ['Операторы конвейеров'], ['Подают детали на конвейеры'], True)
parts.append('<path d="M420 773 H465" stroke="#555" stroke-width="2" stroke-dasharray="9 6"/>')
parts.append('<text x="480" y="779" font-size="16" fill="#555f6b">Функциональная связь, не обязательно административное подчинение</text>')
parts.append('<text x="1480" y="808" text-anchor="end" font-size="15" fill="#555f6b">Автор: Соловьёв А.С.</text>')
parts.append('</svg>')
OUT.write_text('\n'.join(parts), encoding='utf-8')
