"""Аутентификация: локальная (username/password) + OAuth (Google, Discord)."""
import logging
import re
import time
import traceback
import uuid
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import quote

log = logging.getLogger("erudit.auth")

import bcrypt
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, Cookie
from fastapi.responses import RedirectResponse, JSONResponse
from jose import jwt, JWTError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config import (
    SECRET_KEY, BASE_URL, IS_PRODUCTION,
    GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_OAUTH_ENABLED,
    DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET, DISCORD_OAUTH_ENABLED,
)
from db import User, async_session_maker, get_session, utcnow as db_utcnow


JWT_ALG = "HS256"
COOKIE_NAME = "erudit_session"
SESSION_DAYS = 30

router = APIRouter(prefix="/auth", tags=["auth"])


# --- Серверное хранилище OAuth state (живёт ~10 минут) ---
# Не зависит от cookie — устойчиво к смене origin (localhost↔127.0.0.1)
# и к браузерам, блокирующим third-party/redirect cookies.
_oauth_states: dict[str, float] = {}  # state -> expiry_ts
_STATE_TTL = 600  # секунд


def _issue_state() -> str:
    now = time.time()
    # очищаем просроченное
    for s, exp in list(_oauth_states.items()):
        if exp < now:
            _oauth_states.pop(s, None)
    state = uuid.uuid4().hex
    _oauth_states[state] = now + _STATE_TTL
    return state


def _consume_state(state: str) -> bool:
    exp = _oauth_states.pop(state, None)
    return exp is not None and exp >= time.time()


# --- вспомогательное ---

USERNAME_RE = re.compile(r"^[a-zA-Zа-яА-Я0-9_\-]{3,24}$")

# --- Brute-force защита для логина/регистрации (IP-throttle) ---
# Простой in-memory счётчик неудачных попыток с экспоненциальным окном.
_auth_attempts: dict[str, list[float]] = {}
_AUTH_MAX_ATTEMPTS = 8           # попыток в окне
_AUTH_WINDOW = 300               # 5 минут


def _client_ip(request: Request) -> str:
    # X-Forwarded-For из заголовка НЕ читаем — его подделывает любой клиент,
    # что обнуляет throttle. За доверенным reverse-proxy uvicorn сам
    # подставляет реальный IP в request.client (proxy_headers +
    # FORWARDED_ALLOW_IPS), поэтому peer-IP здесь всегда корректен.
    return request.client.host if request.client else "unknown"


_auth_last_prune = 0.0


def _check_auth_throttle(request: Request, bucket: str = "auth") -> None:
    """Бросает 429 при превышении лимита попыток входа/регистрации."""
    global _auth_last_prune
    key = f"{bucket}:{_client_ip(request)}"
    now = time.time()
    cutoff = now - _AUTH_WINDOW
    # Раз в минуту выкидываем полностью протухшие ключи — иначе словарь
    # растёт на каждый уникальный IP без ограничения.
    if now - _auth_last_prune > 60:
        _auth_last_prune = now
        for k in list(_auth_attempts.keys()):
            if all(t <= cutoff for t in _auth_attempts[k]):
                del _auth_attempts[k]
    attempts = [t for t in _auth_attempts.get(key, []) if t > cutoff]
    if len(attempts) >= _AUTH_MAX_ATTEMPTS:
        raise HTTPException(
            429,
            "Слишком много попыток. Попробуйте через несколько минут."
        )
    attempts.append(now)
    _auth_attempts[key] = attempts


def hash_password(password: str) -> str:
    # bcrypt имеет лимит 72 байта — обрезаем безопасно
    pw_bytes = password.encode("utf-8")[:72]
    return bcrypt.hashpw(pw_bytes, bcrypt.gensalt()).decode("ascii")


def verify_password(password: str, hashed: str) -> bool:
    try:
        pw_bytes = password.encode("utf-8")[:72]
        return bcrypt.checkpw(pw_bytes, hashed.encode("ascii"))
    except Exception:
        return False


def make_token(user_id: int) -> str:
    payload = {
        "sub": str(user_id),
        "exp": db_utcnow() + timedelta(days=SESSION_DAYS),
        "iat": db_utcnow(),
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=JWT_ALG)


def decode_token(token: str) -> Optional[int]:
    try:
        data = jwt.decode(token, SECRET_KEY, algorithms=[JWT_ALG])
        return int(data["sub"])
    except (JWTError, KeyError, ValueError):
        return None


def set_session_cookie(resp: Response, token: str):
    resp.set_cookie(
        COOKIE_NAME, token,
        max_age=SESSION_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=IS_PRODUCTION,  # автоматически True при HTTPS BASE_URL
        path="/",
    )


async def get_current_user(
    erudit_session: Optional[str] = Cookie(None, alias=COOKIE_NAME),
    session: AsyncSession = Depends(get_session),
) -> Optional[User]:
    if not erudit_session:
        return None
    uid = decode_token(erudit_session)
    if not uid:
        return None
    result = await session.execute(select(User).where(User.id == uid))
    return result.scalar_one_or_none()


async def require_user(user: Optional[User] = Depends(get_current_user)) -> User:
    if not user:
        raise HTTPException(status_code=401, detail="Требуется авторизация")
    return user


async def get_or_create_user_for_ws(token: str) -> Optional[User]:
    """Для WebSocket: распарсить токен из cookie, вернуть User."""
    if not token:
        return None
    uid = decode_token(token)
    if not uid:
        return None
    async with async_session_maker() as sess:
        result = await sess.execute(select(User).where(User.id == uid))
        return result.scalar_one_or_none()


# --- Локальная регистрация/вход ---

@router.post("/register")
async def register(payload: dict, request: Request, response: Response, session: AsyncSession = Depends(get_session)):
    _check_auth_throttle(request, "register")
    username = (payload.get("username") or "").strip()
    password = payload.get("password") or ""
    email = (payload.get("email") or "").strip().lower() or None

    if not USERNAME_RE.match(username):
        raise HTTPException(400, "Имя: 3–24 символа, буквы/цифры/_-")
    if len(password) < 6:
        raise HTTPException(400, "Пароль минимум 6 символов")
    if len(password) > 128:
        raise HTTPException(400, "Пароль слишком длинный (макс. 128 символов)")
    if email and len(email) > 254:
        raise HTTPException(400, "Email слишком длинный")

    exists = await session.execute(select(User).where(User.username == username))
    if exists.scalar_one_or_none():
        raise HTTPException(409, "Имя занято")
    if email:
        exists = await session.execute(select(User).where(User.email == email))
        if exists.scalar_one_or_none():
            raise HTTPException(409, "Email уже зарегистрирован")

    user = User(
        username=username,
        email=email,
        password_hash=hash_password(password),
        provider="local",
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)

    token = make_token(user.id)
    set_session_cookie(response, token)
    return {"ok": True, "user": user_public(user)}


@router.post("/login")
async def login(payload: dict, request: Request, response: Response, session: AsyncSession = Depends(get_session)):
    _check_auth_throttle(request, "login")
    username = (payload.get("username") or "").strip()
    password = payload.get("password") or ""
    if len(username) > 64 or len(password) > 128:
        # Не даём раздуть bcrypt-cost злонамеренной длинной строкой.
        raise HTTPException(400, "Слишком длинное значение")
    result = await session.execute(select(User).where(User.username == username))
    user = result.scalar_one_or_none()
    if not user or not user.password_hash or not verify_password(password, user.password_hash):
        raise HTTPException(401, "Неверное имя или пароль")
    token = make_token(user.id)
    set_session_cookie(response, token)
    return {"ok": True, "user": user_public(user)}


@router.post("/logout")
async def logout(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/me")
async def me(user: Optional[User] = Depends(get_current_user)):
    return {"user": user_public(user) if user else None,
            "oauth": {"google": GOOGLE_OAUTH_ENABLED, "discord": DISCORD_OAUTH_ENABLED}}


def user_public(user: User) -> dict:
    if not user:
        return None
    return {
        "id": user.id,
        "username": user.username,
        "avatar_url": user.avatar_url,
        "provider": user.provider,
        "stats": {
            "games_played": user.games_played,
            "games_won": user.games_won,
            "total_score": user.total_score,
            "best_score": user.best_score,
            "best_word": user.best_word,
            "best_word_score": user.best_word_score,
            "total_words": user.total_words,
            "elo": round(user.elo, 1),
        },
    }


# --- OAuth: Google ---

@router.get("/google/login")
async def google_login():
    if not GOOGLE_OAUTH_ENABLED:
        raise HTTPException(400, "Google OAuth не настроен")
    redirect_uri = f"{BASE_URL}/auth/google/callback"
    state = _issue_state()
    url = (
        "https://accounts.google.com/o/oauth2/v2/auth?"
        f"client_id={GOOGLE_CLIENT_ID}"
        f"&redirect_uri={redirect_uri}"
        "&response_type=code"
        "&scope=openid%20email%20profile"
        f"&state={state}"
    )
    return RedirectResponse(url)


@router.get("/google/callback")
async def google_callback(request: Request, code: str = "", state: str = "",
                          error: str = "", session: AsyncSession = Depends(get_session)):
    if error:
        return RedirectResponse(f"/#/login?oauth_error={quote(error, safe='')}")
    if not code:
        return RedirectResponse("/#/login?oauth_error=no_code")
    if not _consume_state(state):
        return RedirectResponse("/#/login?oauth_error=state")
    redirect_uri = f"{BASE_URL}/auth/google/callback"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            tok = await client.post("https://oauth2.googleapis.com/token", data={
                "code": code,
                "client_id": GOOGLE_CLIENT_ID,
                "client_secret": GOOGLE_CLIENT_SECRET,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            })
            if tok.status_code != 200:
                log.error("google token error %s: %s", tok.status_code, tok.text)
                return RedirectResponse(f"/#/login?oauth_error=token_{tok.status_code}")
            access = tok.json().get("access_token")
            if not access:
                return RedirectResponse("/#/login?oauth_error=no_token")
            info = await client.get("https://openidconnect.googleapis.com/v1/userinfo",
                                    headers={"Authorization": f"Bearer {access}"})
            if info.status_code != 200:
                return RedirectResponse(f"/#/login?oauth_error=userinfo_{info.status_code}")
            data = info.json()
        if not data.get("sub"):
            return RedirectResponse("/#/login?oauth_error=no_id")
        display = data.get("name") or (data.get("email") or "").split("@")[0] or f"google_{data['sub'][:6]}"
        user = await _oauth_upsert(session, "google", str(data["sub"]),
                                    data.get("email"), display, data.get("picture"))
        token = make_token(user.id)
        resp = RedirectResponse("/")
        set_session_cookie(resp, token)
        return resp
    except Exception as e:
        log.exception("google_callback failed: %s", e)
        traceback.print_exc()
        return RedirectResponse("/#/login?oauth_error=internal")


# --- OAuth: Discord ---

@router.get("/discord/login")
async def discord_login():
    if not DISCORD_OAUTH_ENABLED:
        raise HTTPException(400, "Discord OAuth не настроен")
    redirect_uri = f"{BASE_URL}/auth/discord/callback"
    state = _issue_state()
    url = (
        "https://discord.com/oauth2/authorize?"
        f"client_id={DISCORD_CLIENT_ID}"
        f"&redirect_uri={redirect_uri}"
        "&response_type=code"
        "&scope=identify%20email"
        f"&state={state}"
    )
    return RedirectResponse(url)


@router.get("/discord/callback")
async def discord_callback(request: Request, code: str = "", state: str = "",
                           error: str = "", session: AsyncSession = Depends(get_session)):
    # Discord может вернуть error=access_denied при отказе пользователя
    if error:
        return RedirectResponse(f"/#/login?oauth_error={quote(error, safe='')}")
    if not code:
        return RedirectResponse("/#/login?oauth_error=no_code")
    if not _consume_state(state):
        return RedirectResponse("/#/login?oauth_error=state")
    redirect_uri = f"{BASE_URL}/auth/discord/callback"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            tok = await client.post("https://discord.com/api/oauth2/token", data={
                "client_id": DISCORD_CLIENT_ID,
                "client_secret": DISCORD_CLIENT_SECRET,
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
            }, headers={"Content-Type": "application/x-www-form-urlencoded"})
            if tok.status_code != 200:
                log.error("discord token error %s: %s", tok.status_code, tok.text)
                return RedirectResponse(f"/#/login?oauth_error=token_{tok.status_code}")
            tok_data = tok.json()
            access = tok_data.get("access_token")
            if not access:
                log.error("discord no access_token: %s", tok_data)
                return RedirectResponse("/#/login?oauth_error=no_token")
            info = await client.get("https://discord.com/api/users/@me",
                                     headers={"Authorization": f"Bearer {access}"})
            if info.status_code != 200:
                log.error("discord userinfo error %s: %s", info.status_code, info.text)
                return RedirectResponse(f"/#/login?oauth_error=userinfo_{info.status_code}")
            data = info.json()

        if not data.get("id"):
            return RedirectResponse("/#/login?oauth_error=no_id")

        avatar_url = None
        if data.get("avatar"):
            avatar_url = f"https://cdn.discordapp.com/avatars/{data['id']}/{data['avatar']}.png"
        display = data.get("global_name") or data.get("username") or f"discord_{data['id'][:6]}"
        user = await _oauth_upsert(session, "discord", str(data["id"]),
                                    data.get("email"), display, avatar_url)
        token = make_token(user.id)
        resp = RedirectResponse("/")
        set_session_cookie(resp, token)
        return resp
    except Exception as e:
        log.exception("discord_callback failed: %s", e)
        traceback.print_exc()
        return RedirectResponse(f"/#/login?oauth_error=internal")


async def _oauth_upsert(session: AsyncSession, provider: str, provider_id: str,
                        email: Optional[str], display_name: str,
                        avatar_url: Optional[str]) -> User:
    """Создать или обновить OAuth-пользователя.

    Устойчив к: коллизии email, пустому display_name, кириллическим никам."""
    result = await session.execute(
        select(User).where(User.provider == provider, User.provider_id == provider_id)
    )
    user = result.scalar_one_or_none()
    if user:
        if avatar_url and user.avatar_url != avatar_url:
            user.avatar_url = avatar_url
            await session.commit()
        return user

    # Если email уже занят другим пользователем — не наследуем его
    if email:
        email_clean = email.strip().lower()
        r = await session.execute(select(User).where(User.email == email_clean))
        if r.scalar_one_or_none():
            email = None  # избегаем UNIQUE violation
        else:
            email = email_clean

    # Генерируем уникальный username. Разрешаем кириллицу и латиницу.
    raw = (display_name or "").strip()
    base = re.sub(r"[^a-zA-Zа-яА-ЯёЁ0-9_\-]", "", raw)[:20]
    if len(base) < 3:
        base = f"{provider}_{provider_id[:6]}"
    username = base
    i = 1
    while True:
        r = await session.execute(select(User).where(User.username == username))
        if not r.scalar_one_or_none():
            break
        i += 1
        username = f"{base}{i}"
        if i > 1000:
            username = f"{provider}_{uuid.uuid4().hex[:8]}"
            break

    user = User(
        username=username,
        email=email,
        avatar_url=avatar_url,
        provider=provider,
        provider_id=provider_id,
    )
    session.add(user)
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        # последняя попытка с случайным username
        user = User(
            username=f"{provider}_{uuid.uuid4().hex[:10]}",
            email=None,
            avatar_url=avatar_url,
            provider=provider,
            provider_id=provider_id,
        )
        session.add(user)
        await session.commit()
    await session.refresh(user)
    return user
