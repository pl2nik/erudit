"""Распределение фишек и стоимость букв в Эрудите."""
import random
from typing import List

# (количество, цена)
LETTER_DATA = {
    'А': (8, 1),  'Б': (2, 3),  'В': (4, 1),  'Г': (2, 3),  'Д': (4, 2),
    'Е': (9, 1),  'Ж': (1, 5),  'З': (2, 5),  'И': (6, 1),  'Й': (1, 4),
    'К': (4, 2),  'Л': (4, 2),  'М': (3, 2),  'Н': (5, 1),  'О': (10, 1),
    'П': (4, 2),  'Р': (5, 1),  'С': (5, 1),  'Т': (5, 1),  'У': (4, 2),
    'Ф': (1, 8),  'Х': (1, 5),  'Ц': (1, 5),  'Ч': (1, 5),  'Ш': (1, 8),
    'Щ': (1, 10), 'Ъ': (1, 15), 'Ы': (2, 4),  'Ь': (2, 3),  'Э': (1, 8),
    'Ю': (1, 8),  'Я': (2, 3),
    '*': (3, 0),  # Звёздочки (джокеры)
}

LETTER_POINTS = {ltr: pts for ltr, (_, pts) in LETTER_DATA.items()}
LETTER_COUNTS = {ltr: cnt for ltr, (cnt, _) in LETTER_DATA.items()}


def create_bag() -> List[str]:
    bag: List[str] = []
    for letter, (count, _) in LETTER_DATA.items():
        bag.extend([letter] * count)
    random.shuffle(bag)
    return bag


def draw_tiles(bag: List[str], n: int) -> List[str]:
    drawn = []
    for _ in range(min(n, len(bag))):
        drawn.append(bag.pop())
    return drawn
