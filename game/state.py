"""Состояние игры и менеджер комнат."""
import time
import uuid
from typing import Dict, List, Optional
from .board import Board
from .letters import create_bag, draw_tiles, LETTER_POINTS
from .rules import validate_and_score, MoveError


RACK_SIZE = 7


class Player:
    def __init__(self, pid: str, name: str, user_id: Optional[int] = None,
                 avatar_url: Optional[str] = None):
        self.id = pid
        self.name = name
        self.user_id = user_id  # БД-id, если авторизован
        self.avatar_url = avatar_url
        self.rack: List[str] = []
        self.score: int = 0
        self.connected: bool = True
        self.words_played: int = 0
        self.best_word: str = ""
        self.best_word_score: int = 0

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
                 owner_id: Optional[int] = None):
        self.id = room_id
        self.name = name
        self.max_score = max_score
        self.max_players = max(2, min(4, max_players))
        self.min_players = max(2, min(self.max_players, min_players))
        self.turn_seconds = max(0, turn_seconds)  # 0 = без таймера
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

        # Боты
        self.bots: List[dict] = []  # [{"id": i, "name": str, "rack": list, "score": int, "draw_count": int}]

        # Таймер хода
        self.turn_deadline: Optional[float] = None  # unix ts, когда истекает ход
        # ID текущего игрока (если игра началась)
        self.current_player_id: Optional[str] = None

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
        # Первый вошедший становится владельцем (если ещё никого нет)
        if self.owner_player_id is None:
            self.owner_player_id = p.id
        return p

    def remove_player(self, pid: str):
        self.players = [p for p in self.players if p.id != pid]
        if self.current_idx >= len(self.players) and self.players:
            self.current_idx = 0
        # Если ушёл владелец — передать корону первому оставшемуся
        if self.owner_player_id == pid:
            self.owner_player_id = self.players[0].id if self.players else None

    def transfer_ownership(self, from_pid: str, to_pid: str) -> bool:
        """Передать корону от from_pid к to_pid. Возвращает True при успехе."""
        if self.owner_player_id != from_pid:
            return False
        target = self.get_player(to_pid)
        if not target:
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
        self.current_idx = 0
        self.current_player_id = self.players[0].id if self.players else None
        self._set_deadline()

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

    def _advance_turn(self):
        if self.players:
            self.current_idx = (self.current_idx + 1) % len(self.players)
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

    def _finish(self):
        self.finished = True
        self.turn_deadline = None
        # Если кто-то набрал победное количество очков — это «выход»:
        # победитель фиксирует свой счёт (без штрафа за фишки на стойке),
        # проигравшие — теряют стоимость своих оставшихся фишек.
        # Если игра закончилась иначе (мешок пуст, подряд пасы) — штраф для всех.
        reached_max = [p for p in self.players if p.score >= self.max_score]
        if reached_max:
            winner = max(reached_max, key=lambda p: p.score)
            for p in self.players:
                if p is winner:
                    continue
                penalty = sum(LETTER_POINTS.get(l, 0) for l in p.rack)
                p.score -= penalty
            self.winner_id = winner.id
        else:
            for p in self.players:
                penalty = sum(LETTER_POINTS.get(l, 0) for l in p.rack)
                p.score -= penalty
            best = max(self.players, key=lambda p: p.score)
            self.winner_id = best.id

    # ---- действия ----

    def make_move(self, pid: str, placements: List[Dict], dictionary) -> Dict:
        if self.finished:
            raise MoveError("Игра уже закончена")
        if not self.started:
            raise MoveError("Игра ещё не началась")
        if self.current_player.id != pid:
            raise MoveError("Сейчас не ваш ход")

        player = self.get_player(pid)

        score, words, used = validate_and_score(self.board, placements, dictionary, player.rack)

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
                self.board, placements, dictionary, player.rack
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
        entry = {
            'type': 'timeout' if auto else 'pass',
            'player_id': pid,
            'player_name': player.name,
            'ts': time.time(),
        }
        self.history.append(entry)
        self._check_end()
        if not self.finished:
            self._advance_turn()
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

    def add_bot(self, name: str, draw_count: int = 1) -> dict:
        """Добавить бота в комнату."""
        bot_id = len(self.bots)
        self.bots.append({
            "id": bot_id,
            "name": name,
            "rack": [],
            "score": 0,
            "draw_count": draw_count,
        })
        return {"id": bot_id, "name": name}

    def remove_bot(self, bot_id: int) -> bool:
        """Удалить бота из комнаты."""
        for i, bot in enumerate(self.bots):
            if bot["id"] == bot_id:
                self.bots.pop(i)
                return True
        return False

    def get_bot(self, bot_id: int) -> Optional[dict]:
        """Получить бота по id."""
        for bot in self.bots:
            if bot["id"] == bot_id:
                return bot
        return None

    def play_bot_move(self, bot_id: int, dictionary, board, rack) -> Optional[dict]:
        """Искусственный интеллект бота."""
        bot = self.get_bot(bot_id)
        if not bot or not bot.get("rack"):
            return None

        # Ищем валидные клетки
        valid_moves = self._find_valid_moves(board, bot["rack"])
        if not valid_moves:
            return None

        # Выбираем лучшую клетку (через центр если возможно)
        best_move = self._choose_best_move(valid_moves, bot["rack"], board)
        if not best_move:
            return None

        # Проверяем валидность хода
        try:
            total, words, tiles = validate_and_score(board, [best_move], dictionary, rack)
        except MoveError:
            return None

        # Ставим ход
        board.set(best_move['row'], best_move['col'], best_move['letter'], best_move.get('blank', False))

        # Обновляем стойку бота
        if best_move['letter'] in bot["rack"]:
            bot["rack"].remove(best_move['letter'])
        for t in tiles:
            if t in bot["rack"]:
                bot["rack"].remove(t)

        bot["score"] += total

        return {'row': best_move['row'], 'col': best_move['col'], 'letter': best_move['letter']}

    def _find_valid_moves(self, board, rack) -> list:
        """Найти валидные клетки для фишек бота."""
        valid = []
        center = (7, 7)

        # Для первой буквы — только через центр
        if not board.get(7, 7):
            valid.append({'row': 7, 'col': 7})
        else:
            # Ищем клетки рядом с уже выложенными фишками
            for r in range(15):
                for c in range(15):
                    if board.get(r, c) is None:
                        # Проверка соседей
                        if self._has_neighbor(r, c, board):
                            valid.append({'row': r, 'col': c})
        return valid

    def _has_neighbor(self, r: int, c: int, board) -> bool:
        """Есть ли сосед с фишкой."""
        for dr, dc in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
            nr, nc = r + dr, c + dc
            if board.in_bounds(nr, nc) and board.get(nr, nc) is not None:
                return True
        return False

    def _choose_best_move(self, valid_moves, rack: list, board) -> Optional[dict]:
        """Выбрать лучшую клетку."""
        if not valid_moves:
            return None
        # Ищем клетку с бонусом или через центр
        for r, c in [(7, 7), (2, 2), (12, 12), (13, 13)]:
            if {'row': r, 'col': c} in valid_moves:
                return {'row': r, 'col': c}
        # Иначе — ищем клетку с буквой, которую есть у бота
        for move in valid_moves:
            row, col = move['row'], move['col']
            if board.get(row, col) is None:
                # Проверяем, есть ли у бота букву в соседних клетках
                for dr, dc in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
                    nr, nc = row + dr, col + dc
                    if board.in_bounds(nr, nc) and board.get(nr, nc):
                        # Есть сосед — можно ставить
                        return move
        return valid_moves[0] if valid_moves else None

    # ---- сериализация ----

    def public_state(self) -> Dict:
        return {
            'room_id': self.id,
            'name': self.name,
            'max_score': self.max_score,
            'max_players': self.max_players,
            'min_players': self.min_players,
            'turn_seconds': self.turn_seconds,
            'started': self.started,
            'finished': self.finished,
            'winner_id': self.winner_id,
            'board': self.board.to_list(),
            'bag_size': len(self.bag),
            'players': [p.to_public() for p in self.players],
            'current_player_id': self.current_player.id if (self.current_player and self.started) else None,
            'turn_deadline': self.turn_deadline,
            'time_left': self.time_left(),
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
                    owner_id: Optional[int] = None) -> GameRoom:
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
