"""Определения слов через MediaWiki API Викисловаря (с кэшем)."""
import re
from typing import Optional
import httpx

_cache: dict[str, Optional[str]] = {}


async def fetch_definition(word: str) -> Optional[str]:
    """Получить определение слова из русского Викисловаря.
    Извлекает секцию «Значение» или первые связные предложения.
    """
    word = word.strip().lower()
    if not word:
        return None
    if word in _cache:
        return _cache[word]

    try:
        async with httpx.AsyncClient(timeout=6) as client:
            r = await client.get(
                "https://ru.wiktionary.org/w/api.php",
                params={
                    "action": "query",
                    "titles": word,
                    "prop": "extracts",
                    "explaintext": "1",
                    "format": "json",
                    "redirects": "1",
                },
                headers={"User-Agent": "Erudit-Game/1.0 (https://github.com/)"},
            )
            if r.status_code != 200:
                _cache[word] = None
                return None
            data = r.json()
            pages = data.get("query", {}).get("pages", {})
            if not pages:
                _cache[word] = None
                return None
            page = next(iter(pages.values()))
            extract = page.get("extract", "") or ""
            text = _parse_meaning(extract)
            _cache[word] = text
            return text
    except Exception:
        _cache[word] = None
        return None


def _parse_meaning(extract: str) -> Optional[str]:
    """Извлечь «Значение» из викитекста — или любую первую связную часть."""
    if not extract:
        return None
    # Секция «Значение»
    m = re.search(r"===\s*Значение\s*===\s*(.+?)(?:\n===|\Z)", extract, re.S)
    if m:
        chunk = m.group(1)
    else:
        # иначе первый непустой абзац после заголовка «Русский»
        m2 = re.search(r"=\s*Русский\s*=\s*(.+?)(?:\n=|\Z)", extract, re.S)
        chunk = m2.group(1) if m2 else extract

    # Чистим: удаляем ссылки на примеры «◆», лишние пробелы
    lines = [l.strip() for l in chunk.splitlines() if l.strip()]
    meaning_lines = []
    for ln in lines:
        if ln.startswith(('===', '==')):
            continue
        # Отрезать примеры после «◆»
        ln = ln.split('◆')[0].strip(' .;,–—')
        if ln and len(ln) > 2:
            meaning_lines.append(ln)
        if len(meaning_lines) >= 5:
            break
    if not meaning_lines:
        return None
    text = "; ".join(meaning_lines)
    text = re.sub(r"\s+", " ", text)[:600]
    return text or None
