"""Тесты валидации хода и подсчёта очков (rules.py).

Используем детерминированный «фейковый» словарь, чтобы тесты были
быстрыми и не зависели от морфологии большого реального словаря.
"""
import pytest

from game.board import Board, CENTER
from game.rules import validate_and_score, MoveError


class FakeDict:
    """Минимальный словарь: знает ровно те слова, что ему дали."""

    def __init__(self, words):
        self._w = {w.upper().replace('Ё', 'Е') for w in words}

    def is_valid(self, word):
        return word.upper().replace('Ё', 'Е') in self._w


@pytest.fixture
def dictionary():
    return FakeDict([
        'КОТ', 'КОД', 'ОТ', 'ОН', 'НО', 'ТОК', 'ДОК', 'ОКО',
        'ДОМ', 'МОТ', 'ТО', 'СТОРОНА',
    ])


def place(row, col, letter, blank=False):
    return {'row': row, 'col': col, 'letter': letter, 'blank': blank}


def commit(board, placements):
    """Зафиксировать фишки на доске (имитация принятого хода)."""
    for p in placements:
        board.set(p['row'], p['col'], p['letter'], p.get('blank', False))


# ---------------------------------------------------------------------------
# Базовые правила размещения
# ---------------------------------------------------------------------------

class TestPlacementRules:
    def test_first_move_must_cross_center(self):
        board = Board()
        d = FakeDict(['КОТ'])
        # КОТ не через центр (строка 0) → ошибка про центр
        placements = [place(0, 0, 'К'), place(0, 1, 'О'), place(0, 2, 'Т')]
        with pytest.raises(MoveError) as e:
            validate_and_score(board, placements, d, list('КОТ'))
        assert 'центр' in str(e.value).lower()

    def test_first_move_through_center_ok(self, dictionary):
        board = Board()
        placements = [place(7, 7, 'К'), place(7, 8, 'О'), place(7, 9, 'Т')]
        score, words, used = validate_and_score(board, placements, dictionary, list('КОТ'))
        assert words == ['КОТ']
        assert used == ['К', 'О', 'Т']
        # К(2) на центре (DW) → (2+1+1)*2 = 8
        assert score == 8

    def test_single_letter_is_dangling(self, dictionary):
        board = Board()
        with pytest.raises(MoveError):
            validate_and_score(board, [place(7, 7, 'К')], dictionary, list('К'))

    def test_unconnected_second_move_rejected(self, dictionary):
        board = Board()
        commit(board, [place(7, 7, 'К'), place(7, 8, 'О'), place(7, 9, 'Т')])
        # Новое слово в отрыве от существующего
        with pytest.raises(MoveError):
            validate_and_score(board, [place(0, 0, 'О'), place(0, 1, 'Т')],
                               dictionary, list('ОТ'))

    def test_missing_letter_on_rack(self, dictionary):
        board = Board()
        with pytest.raises(MoveError):
            validate_and_score(board, [place(7, 7, 'К'), place(7, 8, 'О'), place(7, 9, 'Т')],
                               dictionary, list('КО'))  # нет Т

    def test_word_not_in_dictionary(self):
        board = Board()
        d = FakeDict(['КОТ'])  # ДОК отсутствует
        with pytest.raises(MoveError):
            validate_and_score(board, [place(7, 7, 'Д'), place(7, 8, 'О'), place(7, 9, 'К')],
                               d, list('ДОК'))

    def test_occupied_cell_rejected(self, dictionary):
        board = Board()
        commit(board, [place(7, 7, 'К'), place(7, 8, 'О'), place(7, 9, 'Т')])
        with pytest.raises(MoveError):
            validate_and_score(board, [place(7, 7, 'К')], dictionary, list('К'))


# ---------------------------------------------------------------------------
# Подсчёт очков и бонусы
# ---------------------------------------------------------------------------

class TestScoring:
    def test_center_double_word(self, dictionary):
        board = Board()
        score, _w, _u = validate_and_score(
            board, [place(7, 7, 'К'), place(7, 8, 'О'), place(7, 9, 'Т')],
            dictionary, list('КОТ'))
        assert score == 8  # (2+1+1)*2

    def test_blank_tile_scores_chosen_letter(self, dictionary):
        """В этой реализации звёздочка приносит очки выбранной буквы."""
        board = Board()
        # Т поставлена через звёздочку (blank=True), но всё равно даёт 1 очко
        score, _w, used = validate_and_score(
            board, [place(7, 7, 'К'), place(7, 8, 'О'), place(7, 9, 'Т', blank=True)],
            dictionary, ['К', 'О', '*'])
        assert used == ['К', 'О', '*']
        assert score == 8  # blank Т всё ещё считается как 1 → (2+1+1)*2

    def test_cross_word_scored(self, dictionary):
        """Второй ход образует пересекающееся слово — считаются оба."""
        board = Board()
        commit(board, [place(7, 7, 'К'), place(7, 8, 'О'), place(7, 9, 'Т')])
        # Ставим Н под О(7,8) → вертикальное «ОН»
        score, words, _u = validate_and_score(
            board, [place(8, 8, 'Н')], dictionary, list('Н'))
        assert set(words) == {'ОН'}

    def test_erudit_bonus_seven_tiles(self):
        board = Board()
        d = FakeDict(['СТОРОНА'])
        # СТОРОНА через центр по горизонтали: С(7,4)...А(7,10), центр (7,7)=Р
        cols = range(4, 11)
        letters = 'СТОРОНА'
        placements = [place(7, c, letters[i]) for i, c in enumerate(cols)]
        score, words, used = validate_and_score(board, placements, d, list('СТОРОНА'))
        assert words == ['СТОРОНА']
        assert len(used) == 7
        # Базовая сумма букв: С1 Т1 О1 Р1 О1 Н1 А1 = 7, центр (7,7) DW удваивает
        # слово → 14, плюс бонус «Эрудит» +15 = 29.
        assert score == 14 + 15


# ---------------------------------------------------------------------------
# Переключатель двухбуквенных слов
# ---------------------------------------------------------------------------

class TestTwoLetterToggle:
    def test_two_letter_allowed_by_default(self, dictionary):
        board = Board()
        # ОТ через центр (7,7),(7,8) — 2 буквы, разрешено по умолчанию
        score, words, _u = validate_and_score(
            board, [place(7, 7, 'О'), place(7, 8, 'Т')], dictionary, list('ОТ'))
        assert words == ['ОТ']

    def test_two_letter_rejected_when_disabled(self, dictionary):
        board = Board()
        with pytest.raises(MoveError) as e:
            validate_and_score(
                board, [place(7, 7, 'О'), place(7, 8, 'Т')], dictionary,
                list('ОТ'), min_word_len=3)
        assert 'коротк' in str(e.value).lower()

    def test_three_letter_ok_when_two_disabled(self, dictionary):
        board = Board()
        score, words, _u = validate_and_score(
            board, [place(7, 7, 'К'), place(7, 8, 'О'), place(7, 9, 'Т')],
            dictionary, list('КОТ'), min_word_len=3)
        assert words == ['КОТ']

    def test_cross_two_letter_rejected_when_disabled(self, dictionary):
        """Даже побочное 2-буквенное слово запрещает ход при выключенном режиме."""
        board = Board()
        commit(board, [place(7, 7, 'К'), place(7, 8, 'О'), place(7, 9, 'Т')])
        with pytest.raises(MoveError):
            validate_and_score(board, [place(8, 8, 'Н')], dictionary,
                               list('Н'), min_word_len=3)
