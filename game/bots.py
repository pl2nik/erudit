"""Боты для игры Эрудит."""
import random
from typing import Optional
from game.board import Board
from game.rules import validate_and_score, MoveError
from game.dictionary import Dictionary


class Bot:
    """Простой бот для игры."""

    def __init__(self, name: str, dictionary: Dictionary):
        self.name = name
        self.dictionary = dictionary
        self.rack: list[str] = []
        self.score: int = 0

    def play_move(self, board: Board, my_letter: Optional[str] = None) -> Optional[dict]:
        """Сыграть ход бота."""
        if not my_letter or not self.rack:
            return None

        # Ищем валидные клетки
        valid_moves = self._find_valid_moves(board, my_letter)
        if not valid_moves:
            return None

        # Выбираем лучшую клетку (по буквам и бонусам)
        best_move = self._choose_best_move(valid_moves, my_letter, board)
        if not best_move:
            return None

        # Проверяем валидность хода
        try:
            total, words, tiles = validate_and_score(board, [best_move], self.dictionary, self.rack)
        except MoveError:
            return None

        # Ставим ход
        board.set(best_move['row'], best_move['col'], my_letter, best_move.get('blank', False))
        self.rack.remove(my_letter)

        return {'row': best_move['row'], 'col': best_move['col'], 'letter': my_letter}

    def _find_valid_moves(self, board: Board, letter: str) -> list:
        """Найти валидные клетки для буквы."""
        valid = []
        center = (7, 7)

        # Для первой буквы — только через центр
        if not board.get(7, 7):
            valid.append({'row': 7, 'col': 7})
        else:
            # Ищем клетки рядом с уже выложенными фишками
            for r in range(15):
                for c in range(15):
                    if board.get(r, c) is None:
                        # Проверка соседей
                        if self._has_neighbor(r, c, board):
                            valid.append({'row': r, 'col': c})
        return valid

    def _has_neighbor(self, r: int, c: int, board: Board) -> bool:
        """Есть ли сосед с фишкой."""
        for dr, dc in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
            nr, nc = r + dr, c + dc
            if board.in_bounds(nr, nc) and board.get(nr, nc) is not None:
                return True
        return False

    def _choose_best_move(self, valid_moves: list, letter: str, board: Board) -> Optional[dict]:
        """Выбрать лучшую клетку."""
        # По умолчанию — первая валидная клетка
        if not valid_moves:
            return None
        # Ищем клетку с бонусом или через центр
        for r, c in [(7, 7), (2, 2), (12, 12), (13, 13)]:
            if {'row': r, 'col': c} in valid_moves:
                return {'row': r, 'col': c}
        # Иначе — первая
        return valid_moves[0]

    def pass_turn(self) -> dict:
        """Сделать пас."""
        return {'type': 'pass'}

    def draw_letters(self, count: int = 7):
        """Забрать новые буквы."""
        for _ in range(count):
            self.rack.append(random.choice(list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")))
