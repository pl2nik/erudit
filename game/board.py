"""Игровое поле 15x15 с бонусными клетками."""
from typing import List, Optional, Dict

BOARD_SIZE = 15
CENTER = (7, 7)

# Типы бонусов:
#   'TW' — красная (×3 слово)
#   'DW' — синяя  (×2 слово)
#   'TL' — жёлтая (×3 буква)
#   'DL' — зелёная (×2 буква)
BONUSES: Dict[tuple, str] = {
    # ×3 слово (красный)
    (0, 0): 'TW',  (0, 7): 'TW',  (0, 14): 'TW',
    (7, 0): 'TW',                  (7, 14): 'TW',
    (14, 0): 'TW', (14, 7): 'TW', (14, 14): 'TW',
    # ×2 слово (синий) — диагонали + центр
    (1, 1): 'DW',  (2, 2): 'DW',  (3, 3): 'DW',  (4, 4): 'DW',
    (10, 10): 'DW',(11, 11): 'DW',(12, 12): 'DW',(13, 13): 'DW',
    (1, 13): 'DW', (2, 12): 'DW', (3, 11): 'DW', (4, 10): 'DW',
    (10, 4): 'DW', (11, 3): 'DW', (12, 2): 'DW', (13, 1): 'DW',
    (7, 7): 'DW',
    # ×3 буква (жёлтый)
    (1, 5): 'TL',  (1, 9): 'TL',
    (5, 1): 'TL',  (5, 5): 'TL',  (5, 9): 'TL',  (5, 13): 'TL',
    (9, 1): 'TL',  (9, 5): 'TL',  (9, 9): 'TL',  (9, 13): 'TL',
    (13, 5): 'TL', (13, 9): 'TL',
    # ×2 буква (зелёный)
    (0, 3): 'DL',  (0, 11): 'DL',
    (2, 6): 'DL',  (2, 8): 'DL',
    (3, 0): 'DL',  (3, 7): 'DL',  (3, 14): 'DL',
    (6, 2): 'DL',  (6, 6): 'DL',  (6, 8): 'DL',  (6, 12): 'DL',
    (7, 3): 'DL',  (7, 11): 'DL',
    (8, 2): 'DL',  (8, 6): 'DL',  (8, 8): 'DL',  (8, 12): 'DL',
    (11, 0): 'DL', (11, 7): 'DL', (11, 14): 'DL',
    (12, 6): 'DL', (12, 8): 'DL',
    (14, 3): 'DL', (14, 11): 'DL',
}


class Board:
    """Клетка: None | {'letter': str, 'blank': bool}. blank=True, если поставлена через звёздочку."""

    def __init__(self):
        self.grid: List[List[Optional[dict]]] = [
            [None] * BOARD_SIZE for _ in range(BOARD_SIZE)
        ]

    def is_empty(self) -> bool:
        return all(c is None for row in self.grid for c in row)

    def in_bounds(self, r: int, c: int) -> bool:
        return 0 <= r < BOARD_SIZE and 0 <= c < BOARD_SIZE

    def get(self, r: int, c: int) -> Optional[dict]:
        if self.in_bounds(r, c):
            return self.grid[r][c]
        return None

    def set(self, r: int, c: int, letter: str, blank: bool = False):
        self.grid[r][c] = {'letter': letter.upper(), 'blank': blank}

    def clear(self, r: int, c: int):
        self.grid[r][c] = None

    def to_list(self):
        return self.grid

    @staticmethod
    def bonus_at(r: int, c: int) -> Optional[str]:
        return BONUSES.get((r, c))
