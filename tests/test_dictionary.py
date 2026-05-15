"""Тесты для словаря (dictionary.py)."""
import pytest
from pathlib import Path
from game.dictionary import Dictionary


@pytest.fixture
def dictionary_path():
    """Путь к словарю."""
    return Path("data/words.txt")


class TestDictionary:
    """Тесты загрузки словаря."""

    def test_dictionary_loads(self, dictionary_path):
        """Словарь загружается корректно."""
        dict_obj = Dictionary(str(dictionary_path))
        assert len(dict_obj) > 100000  # Меньше 100к слов — ошибка

    def test_dictionary_is_uppercase(self, dictionary_path):
        """Все слова в словаре заглавными."""
        dict_obj = Dictionary(str(dictionary_path))
        for word in list(dict_obj.words)[:100]:  # Проверка первых 100 слов
            assert word.isupper() or word == "A"

    def test_dictionary_replaces_eo(self, dictionary_path):
        """Ё заменяется на Е."""
        dict_obj = Dictionary(str(dictionary_path))
        # Проверяем, что есть слова с Е
        assert "ЕЛЬ" in dict_obj.words

    def test_dictionary_valid_word(self, dictionary_path):
        """Валидное слово возвращает True."""
        dict_obj = Dictionary(str(dictionary_path))
        assert dict_obj.is_valid("ЕЛЬ")
        assert dict_obj.is_valid("СЛОН")

    def test_dictionary_invalid_word(self, dictionary_path):
        """Невалидное слово возвращает False."""
        dict_obj = Dictionary(str(dictionary_path))
        assert not dict_obj.is_valid("XYZ")
        assert not dict_obj.is_valid("АААААААА")

    def test_dictionary_word_case_insensitive(self, dictionary_path):
        """Проверка нечувствительна к регистру."""
        dict_obj = Dictionary(str(dictionary_path))
        assert dict_obj.is_valid("ель")
        assert dict_obj.is_valid("Ель")
        assert dict_obj.is_valid("ЕЛЬ")
