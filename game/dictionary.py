"""Словарь русских слов (имена нарицательные в именительном падеже)."""
import os
from typing import Set


class Dictionary:
    def __init__(self, path: str = None):
        self.words: Set[str] = set()
        if path and os.path.exists(path):
            self.load(path)

    def load(self, path: str):
        with open(path, 'r', encoding='utf-8') as f:
            for line in f:
                w = line.strip().upper().replace('Ё', 'Е')
                if not w or '-' in w or "'" in w or ' ' in w:
                    continue
                # Только кириллица
                if all('А' <= ch <= 'Я' for ch in w):
                    self.words.add(w)

    def is_valid(self, word: str) -> bool:
        return word.upper().replace('Ё', 'Е') in self.words

    def add(self, word: str):
        self.words.add(word.upper().replace('Ё', 'Е'))

    def __len__(self):
        return len(self.words)
