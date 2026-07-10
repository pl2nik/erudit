"""Бот для игры Эрудит.

Алгоритм:
  1) Перечисляет все валидные слова, которые можно собрать из стойки (с учётом «*»).
  2) Перебирает позиции на доске:
       — Для первого хода: горизонтальные / вертикальные слова через центр (7,7).
       — Для последующих ходов: для каждой уже стоящей фишки пытается продлить
         её по горизонтали или вертикали, пользуясь буквой как «якорем».
  3) Прогоняет каждую гипотезу через validate_and_score → берёт ход
     с максимальным счётом (с учётом сложности).
  4) Если нет ни одного валидного хода — пытается обменять буквы; если
     мешок пуст — пасует.

Сложность бота управляется параметром difficulty:
  • easy   — берёт случайный ход в нижнем дециле найденных.
  • medium — берёт ход в верхней половине.
  • hard   — берёт лучший ход.
"""
from __future__ import annotations

import random
from collections import Counter
from typing import List, Optional, Tuple

from game.board import Board, BOARD_SIZE, CENTER
from game.rules import validate_and_score, MoveError


# Тип одного «варианта хода» — список placements.
Move = List[dict]


# ---- генерация слов из стойки ---------------------------------------------

def words_from_rack(rack: List[str], dictionary, min_len: int = 2, max_len: int = 7) -> List[str]:
    """Возвращает все валидные слова из словаря, которые можно собрать
    из букв стойки. «*» работает как джокер (любая буква).
    """
    if not getattr(dictionary, 'trie_root', None):
        return []

    counter: Counter = Counter(rack)
    blanks = counter.pop('*', 0)

    results: List[str] = []

    def walk(node, prefix: str, remaining_blanks: int):
        if node.is_end_of_word and len(prefix) >= min_len:
            results.append(prefix)
        if len(prefix) >= max_len:
            return
        for ch, child in node.children.items():
            if counter.get(ch, 0) > 0:
                counter[ch] -= 1
                walk(child, prefix + ch, remaining_blanks)
                counter[ch] += 1
            elif remaining_blanks > 0:
                walk(child, prefix + ch, remaining_blanks - 1)

    walk(dictionary.trie_root, '', blanks)
    return results


# ---- работа с доской -------------------------------------------------------

def _board_letters_for_word(board: Board, r: int, c: int, dr: int, dc: int, length: int) -> Optional[List[Optional[str]]]:
    """Что лежит на клетках линии длиной length, начиная с (r,c) и идя в (dr,dc).
    Возвращает список из length элементов: либо буква, либо None (пусто).
    Если линия выходит за поле — None.
    """
    out: List[Optional[str]] = []
    cr, cc = r, c
    for _ in range(length):
        if not board.in_bounds(cr, cc):
            return None
        cell = board.get(cr, cc)
        out.append(cell['letter'] if cell else None)
        cr += dr
        cc += dc
    return out


def _is_edge_free(board: Board, r: int, c: int, dr: int, dc: int) -> bool:
    """Свободна ли клетка перед/после слова (или вне поля)."""
    if not board.in_bounds(r, c):
        return True
    return board.get(r, c) is None


def _try_place_word(
    board: Board,
    word: str,
    r: int,
    c: int,
    dr: int,
    dc: int,
    rack: List[str],
) -> Optional[Move]:
    """Попытаться положить слово начиная с (r,c) в направлении (dr,dc).
    Возвращает placements (только новые буквы), либо None если позиция
    невозможна (выход за край, конфликт с буквой, недостаточно букв).
    """
    length = len(word)
    line = _board_letters_for_word(board, r, c, dr, dc, length)
    if line is None:
        return None

    # Проверка торцов: ни до, ни после слова не должно быть буквы
    # (иначе мы «обрежем» более длинное слово и оно станет невалидным).
    before_r = r - dr
    before_c = c - dc
    after_r = r + dr * length
    after_c = c + dc * length
    if not _is_edge_free(board, before_r, before_c, dr, dc):
        return None
    if not _is_edge_free(board, after_r, after_c, dr, dc):
        return None

    rack_copy = list(rack)
    placements: Move = []
    used_existing = False
    for i, ch in enumerate(word):
        cell_letter = line[i]
        if cell_letter is None:
            # Нужно положить новую фишку с буквой ch
            if ch in rack_copy:
                rack_copy.remove(ch)
                placements.append({
                    'row': r + dr * i,
                    'col': c + dc * i,
                    'letter': ch,
                    'blank': False,
                })
            elif '*' in rack_copy:
                rack_copy.remove('*')
                placements.append({
                    'row': r + dr * i,
                    'col': c + dc * i,
                    'letter': ch,
                    'blank': True,
                })
            else:
                return None
        else:
            # На доске уже стоит буква
            if cell_letter.upper() != ch.upper():
                return None
            used_existing = True

    if not placements:
        return None  # нечего класть
    # Для не-первого хода: должна быть хотя бы одна общая клетка с уже стоящими.
    # Это проверка корректности; validate_and_score сделает её и сама,
    # но мы быстро отсеиваем заведомо невалидные кандидаты.
    if not board.is_empty() and not used_existing:
        # Может быть, новая фишка касается соседних существующих —
        # в этом случае validate_and_score примет ход. Не отсеиваем.
        pass
    return placements


def _enumerate_candidates(
    board: Board,
    rack: List[str],
    dictionary,
    limit: int = 600,
) -> List[Move]:
    """Сгенерировать список плейсментов-кандидатов (без валидации очков)."""
    words = words_from_rack(rack, dictionary)
    if not words:
        return []
    # Сортируем слова по длине убывая — длинные обычно интереснее по очкам.
    words.sort(key=lambda w: -len(w))

    candidates: List[Move] = []
    board_empty = board.is_empty()

    if board_empty:
        # Первый ход: слово проходит через центр (7,7).
        # Перебираем горизонтальные и вертикальные позиции.
        for word in words:
            L = len(word)
            for off in range(L):  # off — позиция центра внутри слова
                # Горизонтально
                r = CENTER[0]
                c = CENTER[1] - off
                if 0 <= c and c + L <= BOARD_SIZE:
                    m = _try_place_word(board, word, r, c, 0, 1, rack)
                    if m:
                        candidates.append(m)
                        if len(candidates) >= limit:
                            return candidates
                # Вертикально
                r = CENTER[0] - off
                c = CENTER[1]
                if 0 <= r and r + L <= BOARD_SIZE:
                    m = _try_place_word(board, word, r, c, 1, 0, rack)
                    if m:
                        candidates.append(m)
                        if len(candidates) >= limit:
                            return candidates
        return candidates

    # Не первый ход: для каждой существующей клетки пробуем, что слово
    # «накрывает» эту клетку буквой, совпадающей с уже стоящей.
    anchors: List[Tuple[int, int, str]] = []
    for r in range(BOARD_SIZE):
        for c in range(BOARD_SIZE):
            cell = board.get(r, c)
            if cell is not None:
                anchors.append((r, c, cell['letter'].upper()))

    for word in words:
        L = len(word)
        for (ar, ac, aletter) in anchors:
            for idx, ch in enumerate(word):
                if ch != aletter:
                    continue
                # Горизонтально: якорь — позиция (ar, ac), слово начинается на (ar, ac-idx)
                r = ar
                c = ac - idx
                if 0 <= c and c + L <= BOARD_SIZE:
                    m = _try_place_word(board, word, r, c, 0, 1, rack)
                    if m:
                        candidates.append(m)
                        if len(candidates) >= limit:
                            return candidates
                # Вертикально
                r = ar - idx
                c = ac
                if 0 <= r and r + L <= BOARD_SIZE:
                    m = _try_place_word(board, word, r, c, 1, 0, rack)
                    if m:
                        candidates.append(m)
                        if len(candidates) >= limit:
                            return candidates
    return candidates


# ---- публичный API ---------------------------------------------------------

def _word_rarity_penalty(word: str) -> int:
    """Эвристика «редкости» слова. Чем больше дорогих/редких букв
    (Ф, Х, Ц, Ч, Ш, Щ, Ъ, Э, Ю, Я, Ё, Ы, Ь, Ж, З), тем выше штраф.
    Используется, чтобы боты не выкладывали экзотику.
    """
    from game.letters import LETTER_POINTS
    if not word:
        return 0
    penalty = 0
    for ch in word.upper():
        pts = LETTER_POINTS.get(ch, 0)
        # Буквы стоимостью ≥ 4 — это редкие/тяжёлые
        if pts >= 8:
            penalty += 4
        elif pts >= 5:
            penalty += 2
        elif pts >= 4:
            penalty += 1
    # Дополнительный штраф за очень короткие или очень длинные «странные» слова
    if len(word) >= 8:
        penalty += 2
    return penalty


# Лимит длины слова по сложности — чтобы боты не складывали 7-буквенные шедевры
# каждый ход и не «уносили» партию на первом же ходу.
_MAX_WORD_LEN_BY_DIFFICULTY = {
    "easy": 4,
    "medium": 5,
    "hard": 7,
}


def choose_bot_action(
    board: Board,
    rack: List[str],
    dictionary,
    bag_size: int,
    used_words: Optional[set] = None,
    difficulty: str = "medium",
    min_word_len: int = 2,
) -> Tuple[str, object]:
    """Вернуть решение бота: ('move', placements) | ('exchange', letters) | ('pass', None).

    Сложность:
      • easy   — короткие слова (≤4 букв), низкие очки, избегаем редкие буквы;
                 иногда «лениво» пасует / меняет, как живой новичок.
      • medium — слова до 5 букв, средние очки.
      • hard   — лучший ход без ограничений по длине; стремится собрать «эрудита»
                 (бинго на 7 фишек, +15), а в эндшпиле — выложить всю стойку.

    Дополнительно:
      • В эндшпиле (мешок пуст) увеличиваем приоритет ходов, которые
        опустошают стойку — это закрывает партию выгоднее (и хард-бот
        старается выйти первым в ноль).
      • Жёстко избегаем повторов слов (used_words).
    """
    used_words = used_words or set()
    max_len = _MAX_WORD_LEN_BY_DIFFICULTY.get(difficulty, 5)
    endgame = (bag_size == 0)
    rack_size = len(rack)

    candidates = _enumerate_candidates(board, rack, dictionary)
    # (score, placements, words, rarity, tiles_used)
    scored: List[Tuple[int, Move, List[str], int, int]] = []

    for placements in candidates:
        try:
            score, words, _used = validate_and_score(
                board, placements, dictionary, rack, min_word_len=min_word_len
            )
        except MoveError:
            continue
        if any(w.upper() in used_words for w in words):
            continue
        # Лимит длины — отсекаем «слишком умные» слова.
        if any(len(w) > max_len for w in words):
            continue
        rarity = sum(_word_rarity_penalty(w) for w in words)
        scored.append((score, placements, words, rarity, len(placements)))

    if scored:
        if difficulty == "hard":
            # Hard: основной критерий — очки. Бонусы:
            #   +20 если ход «выкладывает 7 фишек» — стремимся к бинго.
            #   В эндшпиле +5 за каждую выложенную фишку (быстрее закрыть).
            def hard_key(item):
                score, _pl, _ws, _rar, used = item
                bonus = 20 if used == 7 else 0
                if endgame:
                    bonus += 5 * used
                return -(score + bonus)
            scored.sort(key=hard_key)
            pick = scored[0]
        elif difficulty == "easy":
            # Easy: предпочитаем низкие очки и низкую редкость. Берём из 30%
            # самых «слабых». С 15% вероятностью «лениво» делаем неоптимально:
            # пасуем или обмениваем — как живой неопытный игрок.
            if random.random() < 0.15 and bag_size >= 2:
                # Прикинемся, что ничего не нашли — провалимся в ветку обмена.
                pass
            else:
                scored.sort(key=lambda x: (x[0] + 2 * x[3]))
                cutoff = max(1, len(scored) // 3)
                pool = scored[:cutoff]
                pick = random.choice(pool)
                return ('move', pick[1])
        else:  # medium
            # Medium: штрафуем редкость, ходим случайно из верхней трети.
            # В эндшпиле приоритезируем «вынос стойки».
            def med_key(item):
                score, _pl, _ws, rar, used = item
                bonus = 3 * used if endgame else 0
                return -((score - rar) + bonus)
            scored.sort(key=med_key)
            cutoff = max(1, len(scored) // 3)
            pool = scored[:cutoff]
            pick = random.choice(pool)
            return ('move', pick[1])
        # Для hard и для easy (non-skip ветви) уже return-нули.
        if difficulty == "hard":
            return ('move', pick[1])

    # Нет ходов (или easy «полентяйничал»): пробуем обмен.
    if bag_size >= 1 and rack:
        # Меняем «тяжёлые»/редкие буквы (Щ, Ъ, Ф и т.п.)
        from game.letters import LETTER_POINTS
        order = sorted(rack, key=lambda l: -LETTER_POINTS.get(l, 0))
        # Easy меняет до 4 «плохих» фишек; medium — до 3; hard — только реально
        # лишние (≥5 очков) и не больше 3.
        if difficulty == "hard":
            heavy = [l for l in order if LETTER_POINTS.get(l, 0) >= 5]
            n = min(len(heavy), bag_size, 3)
            letters_to_swap = heavy[:n]
        elif difficulty == "easy":
            n = min(len(rack), bag_size, 4)
            letters_to_swap = order[:n]
        else:
            n = min(len(rack), bag_size, 3)
            letters_to_swap = order[:n]
        if letters_to_swap:
            return ('exchange', letters_to_swap)

    return ('pass', None)
