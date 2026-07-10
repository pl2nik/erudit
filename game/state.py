"""Состояние игры и менеджер комнат."""
import random
import time
import uuid
from typing import Dict, List, Optional
from .board import Board
from .letters import create_bag, draw_tiles, LETTER_POINTS
from .rules import validate_and_score, MoveError


RACK_SIZE = 7

# Пул русских имён для ботов — чтобы они выглядели как живые игроки,
# а не безликие «Бот 2», «Бот 3».
BOT_NAMES = [
    "Анна", "Борис", "Вера", "Глеб", "Дарья", "Егор", "Жанна", "Захар",
    "Игорь", "Ксения", "Лев", "Марина", "Никита", "Ольга", "Пётр", "Римма",
    "Семён", "Тамара", "Устин", "Фёдор", "Юлия", "Яков", "Алиса", "Тимур",
    "Зоя", "Кирилл", "Полина", "Артём", "Софья", "Максим",
]


class Player:
    def __init__(self, pid: str, name: str, user_id: Optional[int] = None,
                 avatar_url: Optional[str] = None, is_bot: bool = False,
                 bot_difficulty: str = "medium"):
        self.id = pid
        self.name = name
        self.user_id = user_id  # БД-id, если авторизован
        self.avatar_url = avatar_url
        self.rack: List[str] = []
        self.score: int = 0
        # Боты считаются всегда "онлайн" — они не отключаются.
        self.connected: bool = True
        self.words_played: int = 0
        self.best_word: str = ""
        self.best_word_score: int = 0
        # Бот-флаг и сложность ИИ
        self.is_bot: bool = is_bot
        self.bot_difficulty: str = bot_difficulty  # 'easy' | 'medium' | 'hard'
        # Сколько раз ПОДРЯД игрок спасовал (или ход истёк по таймеру).
        # После 3 — игрок выбывает (eliminated=True) и выпадает из ротации.
        self.consecutive_passes: int = 0
        self.eliminated: bool = False
        # Лобби: готовность к старту. Боты всегда готовы.
        self.ready: bool = False

    def to_public(self):
        return {
            'id': self.id,
            'name': self.name,
            'user_id': self.user_id,
            'avatar_url': self.avatar_url,
            'score': self.score,
            'rack_size': len(self.rack),
            'connected': self.connected,
            'words_played': self.words_played,
            'best_word': self.best_word,
            'best_word_score': self.best_word_score,
            'is_bot': self.is_bot,
            'bot_difficulty': self.bot_difficulty if self.is_bot else None,
            'consecutive_passes': self.consecutive_passes,
            'eliminated': self.eliminated,
            'ready': True if self.is_bot else self.ready,
        }

    def to_private(self):
        d = self.to_public()
        d['rack'] = list(self.rack)
        return d


class GameRoom:
    def __init__(self, room_id: str, name: str, max_score: int = 200,
                 max_players: int = 4, min_players: int = 2,
                 turn_seconds: int = 120, private: bool = False,
                 password: Optional[str] = None,
                 owner_id: Optional[int] = None,
                 allow_two_letter_words: bool = True):
        self.id = room_id
        self.name = name
        self.max_score = max_score
        self.max_players = max(2, min(4, max_players))
        self.min_players = max(2, min(self.max_players, min_players))
        self.turn_seconds = max(0, turn_seconds)  # 0 = без таймера
        # Разрешены ли двухбуквенные слова. Если False — минимальная
        # длина любого образованного слова = 3 буквы.
        self.allow_two_letter_words = bool(allow_two_letter_words)
        self.private = private
        # Пароль — строго если private. Без пароля приватная комната
        # не заблокирована; показывается со значком замка по-любому.
        self.password: Optional[str] = (password or None) if private else None
        self.owner_id = owner_id  # user_id создателя (если авторизован)
        self.owner_player_id: Optional[str] = None  # player.id текущего владельца (для короны)

        self.players: List[Player] = []
        self.board = Board()
        self.bag: List[str] = create_bag()
        self.current_idx: int = 0
        self.started: bool = False
        self.finished: bool = False
        self.winner_id: Optional[str] = None
        self.history: List[Dict] = []
        self.consecutive_skips: int = 0
        self.chat: List[Dict] = []
        self.created_at = time.time()
        # Слова, уже сыгранные в этой партии. Одно и то же слово
        # нельзя выложить дважды — даже если его выкладывают разные игроки.
        self.used_words: set = set()

        # Таймер хода
        self.turn_deadline: Optional[float] = None  # unix ts, когда истекает ход
        # ID текущего игрока (если игра началась)
        self.current_player_id: Optional[str] = None

        # Лобби: отсчёт до автостарта (unix ts) когда все готовы. None = нет отсчёта.
        self.countdown_deadline: Optional[float] = None

    # ---- игроки ----

    def add_player(self, pid: str, name: str, user_id: Optional[int] = None,
                   avatar_url: Optional[str] = None) -> Player:
        if self.started:
            raise ValueError("Игра уже началась")
        if len(self.players) >= self.max_players:
            raise ValueError("Комната заполнена")
        if any(p.id == pid for p in self.players):
            raise ValueError("Игрок уже в комнате")
        # Запретить дубли по user_id
        if user_id is not None and any(p.user_id == user_id for p in self.players):
            raise ValueError("Вы уже в этой комнате")
        p = Player(pid, name, user_id=user_id, avatar_url=avatar_url)
        self.players.append(p)
        # Владельцем может быть только человек: ботов корона не достигает.
        if self.owner_player_id is None:
            self.owner_player_id = p.id
        return p

    def remove_player(self, pid: str):
        self.players = [p for p in self.players if p.id != pid]
        if self.current_idx >= len(self.players) and self.players:
            self.current_idx = 0
        # Если ушёл владелец — передать корону первому оставшемуся ЧЕЛОВЕКУ
        if self.owner_player_id == pid:
            humans = [p for p in self.players if not p.is_bot]
            self.owner_player_id = humans[0].id if humans else None

    def transfer_ownership(self, from_pid: str, to_pid: str) -> bool:
        """Передать корону от from_pid к to_pid. Возвращает True при успехе.
        Корону нельзя передать боту."""
        if self.owner_player_id != from_pid:
            return False
        target = self.get_player(to_pid)
        if not target or target.is_bot:
            return False
        self.owner_player_id = to_pid
        return True

    def get_player(self, pid: str) -> Optional[Player]:
        for p in self.players:
            if p.id == pid:
                return p
        return None

    # ---- ход игры ----

    def start(self):
        if self.started:
            raise ValueError("Игра уже началась")
        if len(self.players) < self.min_players:
            raise ValueError(f"Нужно минимум {self.min_players} игрока(-ов)")
        for p in self.players:
            p.rack = draw_tiles(self.bag, RACK_SIZE)
        self.started = True
        self.countdown_deadline = None
        self.current_idx = 0
        self.current_player_id = self.players[0].id if self.players else None
        self._set_deadline()

    # ---- лобби: готовность ----

    def _human_players(self) -> List[Player]:
        return [p for p in self.players if not p.is_bot]

    def set_ready(self, pid: str, value: bool) -> bool:
        p = self.get_player(pid)
        if not p or p.is_bot:
            return False
        p.ready = bool(value)
        return True

    def all_humans_ready(self) -> bool:
        """Готовы ли все люди в комнате (и хватает ли игроков для старта)."""
        humans = self._human_players()
        if not humans:
            return False
        if len(self.players) < self.min_players:
            return False
        return all(p.ready for p in humans)

    def reset_ready(self):
        for p in self.players:
            p.ready = False
        self.countdown_deadline = None

    def reset_for_rematch(self):
        """Сбросить комнату в состояние лобби для новой партии.
        Игроки и боты остаются, счёт/доска/мешок — обнуляются."""
        self.board = Board()
        self.bag = create_bag()
        self.current_idx = 0
        self.started = False
        self.finished = False
        self.winner_id = None
        self.history = []
        self.consecutive_skips = 0
        self.used_words = set()
        self.turn_deadline = None
        self.current_player_id = None
        self.countdown_deadline = None
        for p in self.players:
            p.rack = []
            p.score = 0
            p.words_played = 0
            p.best_word = ""
            p.best_word_score = 0
            p.consecutive_passes = 0
            p.eliminated = False
            p.ready = False

    def _set_deadline(self):
        if self.turn_seconds > 0 and self.started and not self.finished:
            self.turn_deadline = time.time() + self.turn_seconds
        else:
            self.turn_deadline = None

    @property
    def current_player(self) -> Optional[Player]:
        if not self.players:
            return None
        return self.players[self.current_idx % len(self.players)]

    def time_left(self) -> Optional[float]:
        if self.turn_deadline is None:
            return None
        return max(0.0, self.turn_deadline - time.time())

    def _active_players(self) -> List[Player]:
        return [p for p in self.players if not p.eliminated]

    def _advance_turn(self):
        if not self.players:
            return
        # Прокручиваем индекс, пропуская выбывших. Если активных нет —
        # ничего не делаем; _check_end должен зафиксировать конец игры.
        n = len(self.players)
        for _ in range(n):
            self.current_idx = (self.current_idx + 1) % n
            if not self.players[self.current_idx].eliminated:
                break
        self.current_player_id = self.players[self.current_idx].id
        self._set_deadline()

    def _check_end(self):
        for p in self.players:
            if p.score >= self.max_score:
                self._finish()
                return
        if not self.bag and any(not p.rack for p in self.players):
            self._finish()
            return
        if self.consecutive_skips >= 2 * len(self.players):
            self._finish()
            return
        # Если активных игроков (не выбывших) осталось ≤ 1 — заканчиваем игру.
        active = self._active_players()
        if len(active) <= 1:
            self._finish()
            return

    def _finish(self):
        self.finished = True
        self.turn_deadline = None
        # Финал без штрафов: каждый игрок остаётся с тем счётом, который
        # реально набрал за игру. Победитель — тот, у кого больше очков
        # (при равенстве — первый по порядку добавления).
        # Игроки, выбывшие за 3 подряд паса (см. _check_end), уже
        # помечены как eliminated и в выборе победителя не участвуют.
        candidates = [p for p in self.players if not getattr(p, 'eliminated', False)]
        if not candidates:
            candidates = list(self.players)
        if candidates:
            winner = max(candidates, key=lambda p: p.score)
            self.winner_id = winner.id
        else:
            self.winner_id = None

    # ---- действия ----

    def make_move(self, pid: str, placements: List[Dict], dictionary) -> Dict:
        if self.finished:
            raise MoveError("Игра уже закончена")
        if not self.started:
            raise MoveError("Игра ещё не началась")
        if self.current_player.id != pid:
            raise MoveError("Сейчас не ваш ход")

        player = self.get_player(pid)

        score, words, used = validate_and_score(
            self.board, placements, dictionary, player.rack,
            min_word_len=2 if self.allow_two_letter_words else 3,
        )

        # Одно и то же слово нельзя выложить дважды за партию
        # (даже если его выкладывают разные игроки).
        for w in words:
            if w.upper() in self.used_words:
                raise MoveError(f"Слово «{w}» уже выкладывалось в этой партии")

        for p in placements:
            self.board.set(p['row'], p['col'], p['letter'], p.get('blank', False))

        for t in used:
            player.rack.remove(t)

        # ВНИМАНИЕ: добор с мешка откладывается до _check_end().
        # Если игрок набирает победное количество очков — его стойка
        # не должна добираться из мешка до проверки на завершение игры,
        # иначе случайные новые фишки попадут под штраф в _finish().

        player.score += score
        player.words_played += len(words)
        # Игрок успешно сходил — сбрасываем счётчик подряд-пасов.
        player.consecutive_passes = 0
        # Статистика лучшего слова (приближённо: средняя доля очков слова от хода)
        for w in words:
            if len(w) >= 3 and score / max(len(words), 1) > player.best_word_score:
                # простая эвристика
                if score > player.best_word_score:
                    player.best_word = w
                    player.best_word_score = score // max(len(words), 1)
        self.consecutive_skips = 0

        # Запомнить сыгранные слова, чтобы их нельзя было повторить
        for w in words:
            self.used_words.add(w.upper())

        entry = {
            'type': 'move',
            'player_id': pid,
            'player_name': player.name,
            'words': words,
            'score': score,
            'placements': placements,
            'ts': time.time(),
        }
        self.history.append(entry)

        self._check_end()
        if not self.finished:
            # Добор до 7 фишек происходит ТОЛЬКО если игра продолжается.
            draw = draw_tiles(self.bag, RACK_SIZE - len(player.rack))
            player.rack.extend(draw)
            self._advance_turn()
        return entry

    def check_move(self, pid: str, placements: List[Dict], dictionary) -> Dict:
        """Проверить ход БЕЗ фиксации: валиден ли и сколько именно очков даст.
        Возвращает {'ok': True, 'score': int, 'words': [str]} или
        {'ok': False, 'error': str}. Доска и стойка не меняются.
        """
        if self.finished:
            return {'ok': False, 'error': 'Игра уже закончена'}
        if not self.started:
            return {'ok': False, 'error': 'Игра ещё не началась'}
        if self.current_player is None or self.current_player.id != pid:
            return {'ok': False, 'error': 'Сейчас не ваш ход'}
        player = self.get_player(pid)
        if player is None:
            return {'ok': False, 'error': 'Игрок не найден'}
        try:
            score, words, _used = validate_and_score(
                self.board, placements, dictionary, player.rack,
                min_word_len=2 if self.allow_two_letter_words else 3,
            )
        except MoveError as e:
            return {'ok': False, 'error': str(e)}
        # Повторы запрещены
        for w in words:
            if w.upper() in self.used_words:
                return {'ok': False,
                        'error': f'Слово «{w}» уже выкладывалось в этой партии',
                        'words': words, 'score': score}
        # Бонус «Эрудит» на 7 фишек уже учтён внутри validate_and_score.
        return {'ok': True, 'score': score, 'words': words}

    def exchange(self, pid: str, letters: List[str]) -> Dict:
        if self.finished:
            raise MoveError("Игра уже закончена")
        if not self.started:
            raise MoveError("Игра ещё не началась")
        if self.current_player.id != pid:
            raise MoveError("Сейчас не ваш ход")
        if len(self.bag) < len(letters):
            raise MoveError("В мешке не осталось фишек для обмена")
        if not letters:
            raise MoveError("Выберите хотя бы одну фишку")
        player = self.get_player(pid)
        rack_copy = list(player.rack)
        for l in letters:
            if l in rack_copy:
                rack_copy.remove(l)
            else:
                raise MoveError(f"Нет буквы «{l}» на стойке")
        for l in letters:
            player.rack.remove(l)
        drawn = draw_tiles(self.bag, len(letters))
        player.rack.extend(drawn)
        self.bag.extend(letters)
        import random
        random.shuffle(self.bag)

        self.consecutive_skips += 1
        # Обмен — не пас: счётчик персональных пасов не растим.
        player.consecutive_passes = 0
        entry = {
            'type': 'exchange',
            'player_id': pid,
            'player_name': player.name,
            'count': len(letters),
            'ts': time.time(),
        }
        self.history.append(entry)
        self._check_end()
        if not self.finished:
            self._advance_turn()
        return entry

    def pass_turn(self, pid: str, auto: bool = False) -> Dict:
        if self.finished:
            raise MoveError("Игра уже закончена")
        if not self.started:
            raise MoveError("Игра ещё не началась")
        if self.current_player.id != pid:
            raise MoveError("Сейчас не ваш ход")
        player = self.get_player(pid)
        self.consecutive_skips += 1
        player.consecutive_passes += 1
        entry = {
            'type': 'timeout' if auto else 'pass',
            'player_id': pid,
            'player_name': player.name,
            'ts': time.time(),
        }
        self.history.append(entry)

        # Правило Эрудита: 3 паса подряд — игрок выбывает из партии.
        eliminated_now = False
        if player.consecutive_passes >= 3 and not player.eliminated:
            player.eliminated = True
            eliminated_now = True
            self.history.append({
                'type': 'eliminated',
                'player_id': pid,
                'player_name': player.name,
                'reason': '3 пропуска подряд',
                'ts': time.time(),
            })

        self._check_end()
        if not self.finished:
            self._advance_turn()
        if eliminated_now:
            entry['eliminated'] = True
        return entry

    def blank_swap(self, pid: str, row: int, col: int, letter: str) -> Dict:
        """Заменить уже стоящую на доске «звёздочку» (blank=True) реальной
        фишкой того же значения из стойки текущего игрока.

        Правила:
          • Только в свой ход и только до выкладки новых фишек этого хода
            (т.е. когда self.placements у клиента пуст — клиент это
            гарантирует, но мы не проверяем доску на «новые» фишки
            здесь, так как новые ещё не зафиксированы).
          • Целевая клетка должна содержать фишку, поставленную через
            blank, с тем же буквенным значением.
          • У игрока на стойке должна быть реальная буква letter
            (не «*»).
          • Действие свободно: ход НЕ переходит, таймер НЕ перезапускается,
            счётчики passes не растут. Игрок получает обратно «*» в стойку.
        """
        if self.finished:
            raise MoveError("Игра уже закончена")
        if not self.started:
            raise MoveError("Игра ещё не началась")
        if self.current_player is None or self.current_player.id != pid:
            raise MoveError("Сейчас не ваш ход")
        if not self.board.in_bounds(row, col):
            raise MoveError("Клетка вне поля")
        cell = self.board.get(row, col)
        if not cell:
            raise MoveError("В этой клетке нет фишки")
        if not cell.get('blank'):
            raise MoveError("В этой клетке стоит обычная фишка, а не «*»")
        L = (letter or '').strip().upper()
        if not L or len(L) != 1:
            raise MoveError("Укажите ровно одну букву")
        if cell.get('letter', '').upper() != L:
            raise MoveError(
                f"Звёздочка обозначает «{cell.get('letter')}», а не «{L}»"
            )
        player = self.get_player(pid)
        if player is None:
            raise MoveError("Игрок не найден")
        if L not in player.rack:
            raise MoveError(f"На стойке нет буквы «{L}»")
        # Меняем местами: реальная буква — на доску, «*» — на стойку.
        player.rack.remove(L)
        player.rack.append('*')
        self.board.set(row, col, L, blank=False)
        entry = {
            'type': 'blank_swap',
            'player_id': pid,
            'player_name': player.name,
            'row': row,
            'col': col,
            'letter': L,
            'ts': time.time(),
        }
        self.history.append(entry)
        return entry

    def timeout_current(self) -> Optional[Dict]:
        """Автоматический пас по таймауту. Возвращает запись или None."""
        if not self.started or self.finished or self.turn_deadline is None:
            return None
        if time.time() < self.turn_deadline:
            return None
        cur = self.current_player
        if not cur:
            return None
        return self.pass_turn(cur.id, auto=True)

    def add_chat(self, pid: str, text: str):
        player = self.get_player(pid)
        name = player.name if player else 'Аноним'
        msg = {'player_id': pid, 'name': name, 'text': text[:500], 'ts': time.time()}
        self.chat.append(msg)
        if len(self.chat) > 200:
            self.chat = self.chat[-200:]
        return msg

    # ---- боты ----

    def add_bot(self, name: str = "Бот", difficulty: str = "medium") -> "Player":
        """Добавить бота как обычного игрока (is_bot=True)."""
        if self.started:
            raise ValueError("Нельзя добавить бота: игра уже идёт")
        if len(self.players) >= self.max_players:
            raise ValueError("Комната заполнена")
        if difficulty not in ("easy", "medium", "hard"):
            difficulty = "medium"
        existing_names = {p.name for p in self.players}
        # Если имя не задано (дефолтный «Бот») — выбираем случайное русское имя
        # из пула, чтобы бот выглядел как живой игрок.
        raw = (name or "").strip()
        if not raw or raw == "Бот":
            free = [n for n in BOT_NAMES if n not in existing_names]
            base = random.choice(free) if free else "Бот"
        else:
            base = raw[:18]
        # Уникальное имя — добавим суффикс, если коллизия
        unique = base
        idx = 2
        while unique in existing_names:
            unique = f"{base} {idx}"
            idx += 1
        bot_pid = "bot-" + uuid.uuid4().hex[:8]
        bot = Player(bot_pid, unique, is_bot=True, bot_difficulty=difficulty)
        self.players.append(bot)
        # Первый «вошедший» становится владельцем — но владельцем может быть
        # только человек. Если кроме бота никого нет — не делаем его владельцем.
        return bot

    def remove_bot(self, bot_pid: str) -> bool:
        """Удалить бота по player_id. Возвращает True при успехе."""
        if self.started:
            return False
        for i, p in enumerate(self.players):
            if p.id == bot_pid and p.is_bot:
                self.players.pop(i)
                if self.current_idx >= len(self.players) and self.players:
                    self.current_idx = 0
                return True
        return False

    def has_human_players(self) -> bool:
        """Есть ли в комнате хотя бы один человек (не бот)."""
        return any(not p.is_bot for p in self.players)

    def has_connected_human(self) -> bool:
        """Есть ли в комнате хотя бы один человек ONLINE."""
        return any((not p.is_bot) and p.connected for p in self.players)

    # ---- сериализация ----

    def public_state(self) -> Dict:
        return {
            'room_id': self.id,
            'name': self.name,
            'max_score': self.max_score,
            'max_players': self.max_players,
            'min_players': self.min_players,
            'turn_seconds': self.turn_seconds,
            'allow_two_letter_words': self.allow_two_letter_words,
            'started': self.started,
            'finished': self.finished,
            'winner_id': self.winner_id,
            'board': self.board.to_list(),
            'bag_size': len(self.bag),
            'players': [p.to_public() for p in self.players],
            'current_player_id': self.current_player.id if (self.current_player and self.started) else None,
            'turn_deadline': self.turn_deadline,
            'time_left': self.time_left(),
            'countdown_deadline': self.countdown_deadline,
            'countdown_left': (max(0.0, self.countdown_deadline - time.time())
                               if self.countdown_deadline else None),
            'all_ready': self.all_humans_ready(),
            'history': self.history[-50:],
            'chat': self.chat[-50:],
            'owner_id': self.owner_id,
            'owner_player_id': self.owner_player_id,
        }

    def private_state_for(self, pid: str) -> Dict:
        s = self.public_state()
        p = self.get_player(pid)
        s['you'] = p.to_private() if p else None
        return s


class RoomManager:
    def __init__(self):
        self.rooms: Dict[str, GameRoom] = {}

    def create_room(self, name: str, max_score: int = 200, max_players: int = 4,
                    min_players: int = 2, turn_seconds: int = 120,
                    private: bool = False, password: Optional[str] = None,
                    owner_id: Optional[int] = None,
                    allow_two_letter_words: bool = True) -> GameRoom:
        rid = uuid.uuid4().hex[:8]
        room = GameRoom(
            rid, name,
            max_score=max_score,
            max_players=max_players,
            min_players=min_players,
            turn_seconds=turn_seconds,
            private=private,
            password=password,
            owner_id=owner_id,
            allow_two_letter_words=allow_two_letter_words,
        )
        self.rooms[rid] = room
        return room

    def get_room(self, rid: str) -> Optional[GameRoom]:
        return self.rooms.get(rid)

    def delete_room(self, rid: str):
        self.rooms.pop(rid, None)

    def list_rooms(self, include_private: bool = True) -> List[Dict]:
        """Список комнат. По умолчанию приватные тоже включаются —
        клиент сам решает, показывать их или нет (по фильтру).
        Пароль наружу не отдаём, только флаг has_password."""
        return [
            {
                'id': r.id,
                'name': r.name,
                'players': len(r.players),
                'max_players': r.max_players,
                'min_players': r.min_players,
                'started': r.started,
                'finished': r.finished,
                'max_score': r.max_score,
                'turn_seconds': r.turn_seconds,
                'private': r.private,
                'has_password': bool(r.password),
                'player_names': [p.name for p in r.players],
            }
            for r in self.rooms.values()
            if not r.finished and (include_private or not r.private)
        ]

    def cleanup_old(self, max_age: float = 6 * 3600):
        now = time.time()
        stale = [r.id for r in self.rooms.values()
                 if now - r.created_at > max_age
                 or (r.finished and now - r.created_at > 300)]
        for rid in stale:
            del self.rooms[rid]
