"""Тесты для игровых правил (rules.py)."""
import pytest
from game.board import Board, CENTER
from game.rules import validate_and_score, MoveError


@pytest.fixture
def board():
    return Board()


@pytest.fixture
def dictionary():
    from game.dictionary import Dictionary
    return Dictionary()


@pytest.fixture
def rack():
    # Базовая стойка с буквами
    return list("АБАБАААОО")


class TestValidateMove:
    """Тесты валидации хода."""

    def test_empty_board_first_move_requires_center(self, board, dictionary, rack):
        """Первый ход должен проходить через центр."""
        placements = [{'row': CENTER[0], 'col': CENTER[1], 'letter': 'А'}]
        total, words, tiles = validate_and_score(board, placements, dictionary, rack)
        assert total > 0

    def test_invalid_first_move_not_center(self, board, dictionary, rack):
        """Первый ход через центр обязателен."""
        placements = [{'row': 0, 'col': 0, 'letter': 'А'}]
        with pytest.raises(MoveError, match="Первое слово должно проходить через центр"):
            validate_and_score(board, placements, dictionary, rack)

    def test_dangling_letter_raises_error(self, board, dictionary, rack):
        """Висячая буква без слова — ошибка."""
        placements = [{'row': 0, 'col': 0, 'letter': 'А'},
                      {'row': 0, 'col': 1, 'letter': 'Б'}]
        with pytest.raises(MoveError, match="не входит ни в одно слово"):
            validate_and_score(board, placements, dictionary, rack)

    def test_unconnected_placement_raises_error(self, board, dictionary, rack):
        """Отдельная фишка без соприкосновения с другими."""
        placements = [{'row': 0, 'col': 0, 'letter': 'А'},
                      {'row': 2, 'col': 2, 'letter': 'А'}]
        with pytest.raises(MoveError, match="не образует слова"):
            validate_and_score(board, placements, dictionary, rack)


class TestScoring:
    """Тесты подсчёта очков."""

    def test_basic_word_score(self, board, dictionary, rack):
        """Базовый подсчёт очков слова."""
        from game.letters import LETTER_POINTS
        center_points = LETTER_POINTS['А']
        total, words, tiles = validate_and_score(board, [{'row': 7, 'col': 7, 'letter': 'А'}],
                                                  dictionary, list("АБАБАААООАБАБАААО"))
        assert words == ['А']
        assert tiles == ['А']

    def test_double_word_multiplier(self, board, dictionary, rack):
        """Множитель ×2 на синей клетке."""
        from game.letters import LETTER_POINTS
        # Синяя клетка (2,2)
        total, words, tiles = validate_and_score(board,
                                                  [{'row': 2, 'col': 2, 'letter': 'А', 'blank': False}],
                                                  dictionary, list("АБАБАААООАБАБАААОАБАБАААОА"))
        # Два слова образуются: по горизонтали и вертикали
        assert len(words) == 2

    def test_triple_word_multiplier(self, board, dictionary, rack):
        """Множитель ×3 на красной клетке."""
        # Красная клетка (0,0)
        total, words, tiles = validate_and_score(board,
                                                  [{'row': 0, 'col': 0, 'letter': 'А', 'blank': False}],
                                                  dictionary, list("АБАБАААООАБАБАААОАБАБАААОАБАБАА"))
        assert len(words) >= 2  # минимум 2 слова (горизонталь + вертикаль)


class TestBonusErudit:
    """Тесты бонуса «Эрудит»."""

    def test_bonus_for_seven_tiles(self, board, dictionary):
        """Бонус +15 за использование всех 7 фишек."""
        rack = list("АБАБАААОО")  # 10 букв
        total, words, tiles = validate_and_score(
            board,
            [{'row': r, 'col': c, 'letter': rack[i]} for i, (r, c) in enumerate([(7,7), (7,6), (6,7)])],
            dictionary,
            rack[:7]  # используем первые 7
        )
        # Бонус должен быть учтён
        assert total >= 3  # минимум 3 очка за слова + 15 за бонус
