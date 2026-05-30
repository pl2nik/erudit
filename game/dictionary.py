"""Словарь для игры Эрудит/Скрэбл (поддержка русского и английского).

По правилам Эрудита допустимы ТОЛЬКО существительные в именительном
падеже единственного числа (или pluralia tantum в им.п. для слов
вроде «ножницы»). Фильтрация делается через pymorphy3 при первой
загрузке и кэшируется на диск рядом с исходником.
"""
import os
import re
from typing import Set, Optional, List
from collections import deque


class TrieNode:
    """Узел триграммы."""

    def __init__(self):
        self.children: dict[str, 'TrieNode'] = {}
        self.is_end_of_word: bool = False
        self.value: Optional[str] = None  # для отладки


# Морфоанализатор инициализируется лениво — старт стоит ~1 сек,
# а на cache hit он вообще не нужен.
_MORPH = None


def _get_morph():
    global _MORPH
    if _MORPH is None:
        try:
            import pymorphy3
            _MORPH = pymorphy3.MorphAnalyzer()
        except Exception:
            _MORPH = False
    return _MORPH if _MORPH is not False else None


def is_valid_noun_nom(word: str) -> bool:
    """True, если слово — существительное в именительном падеже
    (единственном числе, либо pluralia tantum).

    Требуем, чтобы (1) самый вероятный разбор слова был NOUN и
    (2) среди разборов был NOUN+nomn+(sing|Pltm). Так отсеиваются
    прилагательные («красный»), глаголы («бежать») и косвенные
    падежи однокоренных существительных («хлеба»), но проходят
    лексемы типа «хлеб» (top=NOUN, есть nomn-разбор), «кошка»,
    «ножницы», «деньги».

    Если pymorphy3 недоступен — возвращает True (фолбэк-режим).
    """
    morph = _get_morph()
    if morph is None:
        return True
    if not word:
        return False
    parses = morph.parse(word.lower())
    if not parses:
        return False
    # (1) Топ-разбор должен быть NOUN.
    if 'NOUN' not in parses[0].tag:
        return False
    # (2) Среди разборов должен быть NOUN+nomn (sing или Pltm).
    for p in parses:
        t = p.tag
        if 'NOUN' in t and 'nomn' in t and ('sing' in t or 'Pltm' in t):
            return True
    return False


class Dictionary:
    """Словарь с оптимизацией через Trie для быстрого поиска."""

    def __init__(self, path: str = None, path_en: Optional[str] = None):
        """
        Инициализация словаря.

        Args:
            path: Путь к файлу русского словаря
            path_en: Путь к файлу английского словаря (если указан)
        """
        self.words: Set[str] = set()
        self.trie_root: TrieNode = TrieNode()
        self.is_ru: bool = True  # Режим: русский (True) или английский (False)

        # Загружаем русский словарь по умолчанию
        if path and os.path.exists(path):
            self.load(path, is_ru=True)

        # Загружаем английский словарь если указан
        if path_en and os.path.exists(path_en):
            self.load(path_en, is_ru=False)

    def load(self, path: str, is_ru: bool = True):
        """Загрузить слова из файла.

        Для русского словаря применяется фильтр «только существительные
        в им.п. ед.ч.» через pymorphy3. Результат кэшируется в файле
        вида <path>.nouns_nom_sg.cache рядом с исходником, чтобы не
        прогонять морфологию на каждом запуске сервера.
        """
        # Англ. словарь — без фильтра (правила Эрудита тут не применяем).
        if not is_ru:
            with open(path, 'r', encoding='utf-8') as f:
                for line in f:
                    w = line.strip()
                    w = self._normalize(w, is_ru)
                    if w:
                        self._insert(w)
                        self.words.add(w)
            return

        cache_path = path + '.nouns_nom_sg.cache'
        # Кэш валиден, если он новее исходника.
        try:
            need_rebuild = (
                not os.path.exists(cache_path)
                or os.path.getmtime(cache_path) < os.path.getmtime(path)
            )
        except OSError:
            need_rebuild = True

        if need_rebuild:
            self._build_noun_cache(path, cache_path)

        with open(cache_path, 'r', encoding='utf-8') as f:
            for line in f:
                w = line.strip()
                if not w:
                    continue
                w = self._normalize(w, True)
                if w:
                    self._insert(w)
                    self.words.add(w)

    def _build_noun_cache(self, src_path: str, cache_path: str):
        """Прогоняет весь исходный словарь через pymorphy3 и сохраняет
        только существительные в им.п. ед.ч. (или pluralia tantum)."""
        morph = _get_morph()
        # Если pymorphy3 не установлен — копируем исходник «как есть».
        if morph is None:
            print(f"[Dictionary] pymorphy3 не доступен, фильтр отключён.")
            with open(src_path, 'r', encoding='utf-8') as src, \
                 open(cache_path, 'w', encoding='utf-8') as dst:
                for line in src:
                    dst.write(line)
            return

        print(f"[Dictionary] Строю кэш существительных (это разово, минута-две)...")
        seen: Set[str] = set()
        kept = 0
        total = 0
        # Запись идёт во временный файл, переименование в конце — чтобы
        # частично записанный кэш не использовался при следующем запуске.
        tmp_path = cache_path + '.tmp'
        with open(src_path, 'r', encoding='utf-8') as src, \
             open(tmp_path, 'w', encoding='utf-8') as dst:
            for line in src:
                total += 1
                w = line.strip()
                if not w:
                    continue
                wl = w.lower().replace('ё', 'е')
                if wl in seen:
                    continue
                # Только кириллические буквы а-я, минимум 2 символа
                if len(wl) < 2 or not all('а' <= ch <= 'я' for ch in wl):
                    continue
                seen.add(wl)
                parses = morph.parse(wl)
                if not parses or 'NOUN' not in parses[0].tag:
                    continue
                for p in parses:
                    t = p.tag
                    if 'NOUN' in t and 'nomn' in t and ('sing' in t or 'Pltm' in t):
                        dst.write(wl + '\n')
                        kept += 1
                        break
        os.replace(tmp_path, cache_path)
        print(f"[Dictionary] Кэш собран: {kept} существительных из {total} строк → {cache_path}")

    def _normalize(self, word: str, is_ru: bool = True) -> Optional[str]:
        """Нормализовать слово для хранения."""
        if not word:
            return None

        # Очистка некорректных символов
        if '-' in word or "'" in word or ' ' in word:
            return None

        # Для русского: Е вместо Ё
        if is_ru:
            # Проверяем: только кириллица или звездочки
            if not word.isascii():  # Не ASCII = кириллица
                word = word.replace('Ё', 'Е')
                # Преобразуем в верхний регистр для согласованности
                return word.upper()
            elif not word.isalpha():  # ASCII не буквы = пропускаем
                return None
            # Для кириллицы — возвращаем как есть (нижний регистр)
            return word
        else:
            # Для английского: только ASCII A-Z
            word = word.upper()
            if all('A' <= ch <= 'Z' for ch in word):
                return word

        return None

    def _insert(self, word: str):
        """Вставить слово в Trie."""
        node = self.trie_root
        for ch in word:
            if ch not in node.children:
                node.children[ch] = TrieNode()
            node = node.children[ch]
        node.is_end_of_word = True
        node.value = word

    def _find_by_prefix(self, prefix: str) -> Optional[TrieNode]:
        """Найти узел по префиксу."""
        node = self.trie_root
        for ch in prefix:
            if ch not in node.children:
                return None
            node = node.children[ch]
        return node

    def is_valid(self, word: str) -> bool:
        """Проверить валидность слова через Trie (быстрее для длинных строк)."""
        if not word:
            return False

        # Нормализуем слово для проверки (Ё -> Е, приводим к верхнему регистру)
        w = word.upper().replace('Ё', 'Е')

        # Быстрая проверка: первый символ должен быть в корне
        first_ch = w[0] if w else None
        if first_ch and first_ch not in self.trie_root.children:
            return False

        # Проверка через Trie
        if first_ch:
            node = self._find_by_prefix(w)
            return node is not None and node.is_end_of_word
        return w in self.words

    def add(self, word: str):
        """Добавить слово в словарь."""
        w = self._normalize(word)
        if w:
            self.words.add(w)
            self._insert(w)

    def find_words_by_prefix(self, prefix: str) -> List[str]:
        """Найти все слова, начинающиеся с префикса."""
        prefix = self._normalize(prefix)
        if not prefix:
            return []

        node = self._find_by_prefix(prefix)
        if not node:
            return []

        result = []
        self._collect_words(node, prefix, result)
        return result

    def _collect_words(self, node: TrieNode, current: str, result: List[str]):
        """Собрать слова из дерева."""
        if node.is_end_of_word:
            result.append(current)
        for ch, child in node.children.items():
            self._collect_words(child, current + ch, result)

    def get_language(self) -> bool:
        """Возвращает True если русский, False если английский."""
        return self.is_ru

    def set_language(self, is_ru: bool):
        """Переключить язык (не перезагружает словарь)."""
        self.is_ru = is_ru

    def __len__(self):
        return len(self.words)

    def reset(self):
        """Сбросить словарь."""
        self.words.clear()
        self.trie_root = TrieNode()

    def __str__(self) -> str:
        return f"Dictionary(ru={self.is_ru}, size={len(self.words)})"
