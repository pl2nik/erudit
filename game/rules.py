"""Валидация хода и подсчёт очков.

Режим: «свободное размещение» — игрок может за один ход
выложить несколько слов одновременно (в любых строках/столбцах).
Требуется лишь, чтобы каждая новая фишка была частью
хотя бы одного валидного слова (≥2 букв) и весь новый набор
соприкасался с уже выложенными фишками (для первого хода —
одно из слов должно проходить через центр).
"""
from typing import List, Dict, Tuple, Set
from game.board import Board, BOARD_SIZE, CENTER
from game.letters import LETTER_POINTS


class MoveError(Exception):
    """Ошибка валидации хода (для пользователя)."""
    pass


Placement = Dict  # {'row': int, 'col': int, 'letter': str, 'blank': bool}


def _dedup_rack(rack: List[str], placements: List[Placement]) -> List[str]:
    """Проверяет, что у игрока есть все нужные буквы. Возвращает изменённую стойку."""
    rack_copy = list(rack)
    for p in placements:
        if p.get('blank'):
            if '*' not in rack_copy:
                raise MoveError("Нет звёздочки в наборе")
            rack_copy.remove('*')
        else:
            letter = p['letter'].upper()
            if letter in rack_copy:
                rack_copy.remove(letter)
            else:
                raise MoveError(f"Нет буквы «{letter}» на стойке")
    return rack_copy


def _collect_word(board: Board, r: int, c: int, dr: int, dc: int) -> List[Tuple[int, int]]:
    """Собрать непрерывную линию заполненных клеток через (r,c) в направлении (dr,dc)."""
    sr, sc = r, c
    while board.in_bounds(sr - dr, sc - dc) and board.get(sr - dr, sc - dc) is not None:
        sr -= dr
        sc -= dc
    cells = []
    cr, cc = sr, sc
    while board.in_bounds(cr, cc) and board.get(cr, cc) is not None:
        cells.append((cr, cc))
        cr += dr
        cc += dc
    return cells


def _word_string(board: Board, cells: List[Tuple[int, int]]) -> str:
    return ''.join(board.get(r, c)['letter'] for r, c in cells)


def _score_word(board: Board, cells: List[Tuple[int, int]], new_positions: Set[Tuple[int, int]]) -> int:
    word_sum = 0
    word_mult = 1
    for (r, c) in cells:
        cell = board.get(r, c)
        letter = cell['letter']
        # Звёздочка (blank) приносит очки выбранной буквы (как обычная фишка).
        letter_score = LETTER_POINTS.get(letter, 0)
        if (r, c) in new_positions:
            bonus = Board.bonus_at(r, c)
            if bonus == 'TL':
                letter_score *= 3
            elif bonus == 'DL':
                letter_score *= 2
            elif bonus == 'DW':
                word_mult *= 2
            elif bonus == 'TW':
                word_mult *= 3
        word_sum += letter_score
    return word_sum * word_mult


def validate_and_score(
    board: Board,
    placements: List[Placement],
    dictionary,
    player_rack: List[str],
    min_word_len: int = 2,
) -> Tuple[int, List[str], List[str]]:
    """Проверить ход и посчитать очки. Доска НЕ изменяется (возвращается в исходное состояние).

    Правила (режим «свободное размещение»):
      • Все новые позиции уникальны и не перекрываются со старыми.
      • У игрока есть нужные фишки.
      • Первый ход: хотя бы одно слово проходит через центр.
      • Последующие ходы: каждая новая фишка должна соприкасаться
        (по ортогонали) с любой другой фишкой — новой или старой —
        так, чтобы образовался единый связный компонент с уже
        стоящими фишками на доске.
      • Каждая новая фишка обязана быть частью хотя бы одного
        образованного слова длиной ≥ 2 (иначе «висящая буква»).
      • Все образованные слова (основные + пересекающиеся) должны быть в словаре.
    """
    if not placements:
        raise MoveError("Нужно выложить хотя бы одну букву")
    if len(placements) > 7:
        raise MoveError("Нельзя выложить больше 7 букв за ход")

    # Границы + отсутствие перекрытий
    new_positions: Set[Tuple[int, int]] = set()
    for p in placements:
        r, c = p['row'], p['col']
        if not board.in_bounds(r, c):
            raise MoveError(f"Позиция ({r},{c}) вне доски")
        if board.get(r, c) is not None:
            raise MoveError(f"Клетка ({r+1},{c+1}) уже занята")
        if (r, c) in new_positions:
            raise MoveError("Две буквы на одной клетке")
        new_positions.add((r, c))

    # Нужные буквы на стойке
    _dedup_rack(player_rack, placements)

    # Определяем — первый ход это или нет
    board_was_empty = all(
        board.get(r, c) is None
        for r in range(BOARD_SIZE)
        for c in range(BOARD_SIZE)
    )

    # Временно ставим фишки — затем либо коммит делает caller, либо finally откатит
    for p in placements:
        board.set(p['row'], p['col'], p['letter'], p.get('blank', False))

    try:
        # Связность: каждая новая фишка должна иметь ортогонального соседа,
        # причём новые фишки в совокупности должны быть «привязаны» к старым
        # (кроме первого хода).
        def _neighbors(r, c):
            for dr, dc in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
                nr, nc = r + dr, c + dc
                if board.in_bounds(nr, nc) and board.get(nr, nc) is not None:
                    yield (nr, nc)

        for (r, c) in new_positions:
            if not any(True for _ in _neighbors(r, c)):
                raise MoveError(
                    f"Буква на ({r+1},{c+1}) не образует слова — рядом нет других фишек"
                )

        if board_was_empty:
            if CENTER not in new_positions:
                raise MoveError("Первое слово должно проходить через центр")
        else:
            # Хотя бы одна новая фишка соприкасается со старой
            touches_existing = False
            for (r, c) in new_positions:
                for nr, nc in _neighbors(r, c):
                    if (nr, nc) not in new_positions:
                        touches_existing = True
                        break
                if touches_existing:
                    break
            if not touches_existing:
                raise MoveError("Новые буквы должны соприкасаться с уже выложенными")

        # Сбор всех образованных слов: через каждую новую позицию ищем
        # горизонтальное и вертикальное слово ≥ 2.
        formed: List[Tuple[str, List[Tuple[int, int]]]] = []
        seen: Set[Tuple[int, int, int, int]] = set()
        # Для проверки «каждая новая фишка — часть слова» считаем покрытие.
        covered: Set[Tuple[int, int]] = set()

        def add_word(cells: List[Tuple[int, int]]):
            if len(cells) < 2:
                return
            key = (cells[0][0], cells[0][1], cells[-1][0], cells[-1][1])
            if key in seen:
                return
            seen.add(key)
            formed.append((_word_string(board, cells), cells))
            # Отмечаем все новые позиции, которые попали в это слово
            for cell in cells:
                if cell in new_positions:
                    covered.add(cell)

        for (r, c) in new_positions:
            add_word(_collect_word(board, r, c, 0, 1))  # горизонталь
            add_word(_collect_word(board, r, c, 1, 0))  # вертикаль

        if not formed:
            raise MoveError("Ход должен образовать хотя бы одно слово (≥2 букв)")

        # Каждая новая фишка должна входить хотя бы в одно слово
        dangling = new_positions - covered
        if dangling:
            r, c = next(iter(dangling))
            raise MoveError(
                f"Буква на ({r+1},{c+1}) не входит ни в одно слово"
            )

        # Минимальная длина слова (для режима «без двухбуквенных слов»).
        if min_word_len > 2:
            for word, _ in formed:
                if len(word) < min_word_len:
                    raise MoveError(
                        f"Слово «{word}» слишком короткое: "
                        f"в этой партии запрещены слова короче {min_word_len} букв"
                    )

        # Валидация каждого слова через словарь
        for word, _ in formed:
            if not dictionary.is_valid(word):
                raise MoveError(f"Слова «{word}» нет в словаре")

        # Подсчёт очков: суммируем по всем образованным словам
        total = 0
        words_list: List[str] = []
        for word, cells in formed:
            total += _score_word(board, cells, new_positions)
            words_list.append(word)

        # Бонус «Эрудит» за использование всех 7 фишек за ход
        if len(placements) == 7:
            total += 15

        tiles_used = ['*' if p.get('blank') else p['letter'].upper() for p in placements]
        return total, words_list, tiles_used

    finally:
        # Всегда откатываем — коммит делает caller
        for p in placements:
            board.clear(p['row'], p['col'])
