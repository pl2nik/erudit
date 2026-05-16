"""Словарь русских слов (имена нарицательные в именительном падеже)."""
import os
from typing import Set, Optional
from collections import deque


class TrieNode:
    """Узел триграммы."""

    def __init__(self):
        self.children: dict[str, 'TrieNode'] = {}
        self.is_end_of_word: bool = False
        self.value: Optional[str] = None  # для отладки


class Dictionary:
    """Словарь с оптимизацией через Trie для быстрого поиска."""

    def __init__(self, path: str = None):
        self.words: Set[str] = set()
        self.trie_root: TrieNode = TrieNode()
        if path and os.path.exists(path):
            self.load(path)

    def load(self, path: str):
        """Загрузить слова из файла."""
        with open(path, 'r', encoding='utf-8') as f:
            for line in f:
                w = line.strip().upper().replace('Ё', 'Е')
                if not w or '-' in w or "'" in w or ' ' in w:
                    continue
                self._insert(w)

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
        w = word.upper().replace('Ё', 'Е')
        self.words.add(w)
        self._insert(w)

    def find_words_by_prefix(self, prefix: str) -> list[str]:
        """Найти все слова, начинающиеся с префикса."""
        prefix = prefix.upper().replace('Ё', 'Е')
        node = self._find_by_prefix(prefix)
        if not node:
            return []

        result = []
        self._collect_words(node, prefix, result)
        return result

    def _collect_words(self, node: TrieNode, current: str, result: list):
        """Собрать слова из дерева."""
        if node.is_end_of_word:
            result.append(current)
        for ch, child in node.children.items():
            self._collect_words(child, current + ch, result)

    def __len__(self):
        return len(self.words)

    def reset(self):
        """Сбросить словарь."""
        self.words.clear()
        self.trie_root = TrieNode()
