"""Распределение фишек и стоимость букв в Эрудите."""
import random
from typing import List, Dict
from enum import Enum, auto


class Language(Enum):
    RUSSIAN = auto()
    ENGLISH = auto()


# Русские данные
LETTER_DATA_RU = {
    'А': (8, 1),  'Б': (2, 3),  'В': (4, 1),  'Г': (2, 3),  'Д': (4, 2),
    'Е': (9, 1),  'Ж': (1, 5),  'З': (2, 5),  'И': (6, 1),  'Й': (1, 4),
    'К': (4, 2),  'Л': (4, 2),  'М': (3, 2),  'Н': (5, 1),  'О': (10, 1),
    'П': (4, 2),  'Р': (5, 1),  'С': (5, 1),  'Т': (5, 1),  'У': (4, 2),
    'Ф': (1, 8),  'Х': (1, 5),  'Ц': (1, 5),  'Ч': (1, 5),  'Ш': (1, 8),
    'Щ': (1, 10), 'Ъ': (1, 15), 'Ы': (2, 4),  'Ь': (2, 3),  'Э': (1, 8),
    'Ю': (1, 8),  'Я': (2, 3),
    '*': (3, 0),  # Звёздочки (джокеры)
}

LETTER_POINTS_RU = {ltr: pts for ltr, (_, pts) in LETTER_DATA_RU.items()}
LETTER_COUNTS_RU = {ltr: cnt for ltr, (cnt, _) in LETTER_DATA_RU.items()}

# Английские данные (стандартный Scrabble мешок)
LETTER_DATA_EN = {
    'A': (9, 1), 'B': (2, 3),  'C': (2, 3),  'D': (4, 2),  'E': (12, 1),
    'F': (2, 4),  'G': (3, 3), 'H': (2, 4), 'I': (9, 1),   'J': (1, 10),
    'K': (1, 5),  'L': (4, 1), 'M': (2, 4),  'N': (6, 1),  'O': (8, 1),
    'P': (2, 4),  'Q': (1, 10), 'R': (6, 1), 'S': (4, 1),  'T': (6, 1),
    'U': (4, 2),  'V': (2, 4), 'W': (2, 4),  'X': (1, 10), 'Y': (2, 4),
    'Z': (1, 10), '#': (2, 0),  # Blank tiles
}

LETTER_POINTS_EN = {ltr: pts for ltr, (_, pts) in LETTER_DATA_EN.items()}
LETTER_COUNTS_EN = {ltr: cnt for ltr, (cnt, _) in LETTER_DATA_EN.items()}

# Current language settings
CURRENT_LANGUAGE: Language = Language.RUSSIAN
LETTER_DATA: Dict[str, tuple] = LETTER_DATA_RU
LETTER_POINTS: Dict[str, int] = LETTER_POINTS_RU
LETTER_COUNTS: Dict[str, int] = LETTER_COUNTS_RU


def create_bag() -> List[str]:
    """Создать мешок с фишками."""
    bag: List[str] = []
    for letter, (count, _) in LETTER_DATA.items():
        bag.extend([letter] * count)
    random.shuffle(bag)
    return bag


def draw_tiles(bag: List[str], n: int) -> List[str]:
    """Взять фишки из мешка."""
    drawn = []
    for _ in range(min(n, len(bag))):
        drawn.append(bag.pop())
    return drawn


def set_language(lang: Language):
    """Установить язык игры."""
    global CURRENT_LANGUAGE, LETTER_DATA, LETTER_POINTS, LETTER_COUNTS
    if lang == Language.RUSSIAN:
        CURRENT_LANGUAGE = Language.RUSSIAN
        LETTER_DATA = LETTER_DATA_RU.copy()
        LETTER_POINTS = LETTER_POINTS_RU.copy()
        LETTER_COUNTS = LETTER_COUNTS_RU.copy()
    else:
        CURRENT_LANGUAGE = Language.ENGLISH
        LETTER_DATA = LETTER_DATA_EN.copy()
        LETTER_POINTS = LETTER_POINTS_EN.copy()
        LETTER_COUNTS = LETTER_COUNTS_EN.copy()


def get_language() -> Language:
    """Вернуть текущий язык."""
    return CURRENT_LANGUAGE


def get_bag_size() -> int:
    """Размер мешка."""
    return sum(LETTER_COUNTS.values())
