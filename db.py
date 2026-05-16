"""База данных: модели + сессия."""
from datetime import datetime
from typing import Optional
from sqlalchemy import String, Integer, DateTime, ForeignKey, Boolean, Text, Float
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from config import DATABASE_URL


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    email: Mapped[Optional[str]] = mapped_column(String(128), unique=True, nullable=True)
    password_hash: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    avatar_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    bio: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default="")
    provider: Mapped[str] = mapped_column(String(20), default="local")  # local|google|discord
    provider_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    # Статистика
    games_played: Mapped[int] = mapped_column(Integer, default=0)
    games_won: Mapped[int] = mapped_column(Integer, default=0)
    total_score: Mapped[int] = mapped_column(Integer, default=0)
    best_score: Mapped[int] = mapped_column(Integer, default=0)
    best_word_score: Mapped[int] = mapped_column(Integer, default=0)
    best_word: Mapped[str] = mapped_column(String(32), default="")
    total_words: Mapped[int] = mapped_column(Integer, default=0)
    elo: Mapped[float] = mapped_column(Float, default=1200.0)


class Game(Base):
    __tablename__ = "games"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    room_name: Mapped[str] = mapped_column(String(64))
    max_score: Mapped[int] = mapped_column(Integer, default=200)
    turn_seconds: Mapped[int] = mapped_column(Integer, default=120)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    winner_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)


class GamePlayer(Base):
    __tablename__ = "game_players"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id"))
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    guest_name: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    final_score: Mapped[int] = mapped_column(Integer, default=0)
    is_winner: Mapped[bool] = mapped_column(Boolean, default=False)
    words_played: Mapped[int] = mapped_column(Integer, default=0)
    best_word: Mapped[str] = mapped_column(String(32), default="")
    best_word_score: Mapped[int] = mapped_column(Integer, default=0)


class Room(Base):
    """Активная игра (парты) в БД для persistence."""
    __tablename__ = "rooms"
    id: Mapped[str] = mapped_column(String(8), primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    max_score: Mapped[int] = mapped_column(Integer, default=200)
    max_players: Mapped[int] = mapped_column(Integer, default=4)
    min_players: Mapped[int] = mapped_column(Integer, default=2)
    turn_seconds: Mapped[int] = mapped_column(Integer, default=120)
    private: Mapped[bool] = mapped_column(Boolean, default=False)
    owner_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    winner_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    # Ссылка на владельца (RoomManager.owner_id)
    owner: Mapped[Optional[User]] = relationship(User, foreign_keys=[owner_id], backref="owned_rooms")
    # Many-to-many с ботами через room_bot
    bots_list: Mapped[list] = relationship("Bot", secondary="room_bot", back_populates="rooms_list")


class Bot(Base):
    """Бот для игры."""
    __tablename__ = "bots"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(32))
    room_id: Mapped[Optional[str]] = mapped_column(String(8), ForeignKey("rooms.id"), nullable=True)
    draw_count: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    room: Mapped[Optional[Room]] = relationship("Room", back_populates="bots_list")
    rooms_list: Mapped[list] = relationship("Room", secondary="room_bot", back_populates="bots_list")


# Join table для many-to-many Room-Bot
class RoomBot(Base):
    __tablename__ = "room_bot"
    room_id: Mapped[str] = mapped_column(ForeignKey("rooms.id"), primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id"), primary_key=True)
    draw_count: Mapped[int] = mapped_column(Integer, default=1)


# Async engine и session factory
engine = create_async_engine(DATABASE_URL, echo=False, future=True)
async_session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_session() -> AsyncSession:
    async with async_session_maker() as session:
        yield session
