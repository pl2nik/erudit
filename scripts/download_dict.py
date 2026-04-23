"""
Скрипт-скачиватель большого словаря русских существительных.

Использует открытый репозиторий Hagen/OpenCorpora — список существительных
в именительном падеже единственного числа. Результат пишется в data/words.txt.

Запуск:
    python scripts/download_dict.py
"""
import os
import sys
import urllib.request
from pathlib import Path

BASE = Path(__file__).parent.parent
OUT = BASE / "data" / "words.txt"

# Источники (пытаемся по порядку, пока что-то не сработает).
SOURCES = [
    # danakt/russian-words — популярный список (~1,5M форм, но содержит нужные нам)
    "https://raw.githubusercontent.com/danakt/russian-words/master/russian.txt",
    # hingston/russian — 10k наиболее частых слов (fallback)
    "https://raw.githubusercontent.com/hingston/russian/master/10000-russian-words-cyrillic-only.txt",
]


def fetch(url: str) -> str:
    print(f"Загружаю {url} ...")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        raw = resp.read()
    # Автодетект: если utf-8 даёт мало кириллицы — пробуем cp1251.
    try:
        text = raw.decode("utf-8")
        # проверим — есть ли кириллица
        sample = text[:2000]
        if sum(1 for c in sample if 'а' <= c <= 'я') > 50:
            return text
    except UnicodeDecodeError:
        pass
    return raw.decode("cp1251", errors="ignore")


def is_valid_noun_candidate(w: str) -> bool:
    """Фильтр: кириллица, 2+ букв, без дефисов/пробелов/апострофов, не заглавное имя."""
    if len(w) < 2:
        return False
    if '-' in w or "'" in w or ' ' in w or '.' in w:
        return False
    # Только строчные кириллические буквы (имена собственные начинаются с заглавной)
    if not all('а' <= ch <= 'я' or ch == 'ё' for ch in w):
        return False
    return True


def main():
    existing = set()
    if OUT.exists():
        with OUT.open(encoding="utf-8") as f:
            existing = {line.strip().lower() for line in f if line.strip()}
        print(f"Существующий словарь: {len(existing)} слов")

    all_words = set(existing)
    for url in SOURCES:
        try:
            text = fetch(url)
        except Exception as e:
            print(f"  Не удалось: {e}")
            continue
        before = len(all_words)
        for line in text.splitlines():
            w = line.strip().lower().replace('ё', 'е')
            if is_valid_noun_candidate(w):
                all_words.add(w)
        print(f"  Добавлено {len(all_words) - before} слов (итого {len(all_words)})")
        if len(all_words) >= 100_000:
            break

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8") as f:
        for w in sorted(all_words):
            f.write(w + "\n")
    print(f"\nГотово. Записано {len(all_words)} слов в {OUT}")
    print("⚠ Список может содержать глаголы/прилагательные — движок игры проверяет только наличие.")


if __name__ == "__main__":
    main()
