# Безопасность

## Что включено

- **Хэширование паролей.** bcrypt с randomly-generated salt. Длина пароля
  ограничена 128 символами, bcrypt-safe truncate на 72 байтах.
- **Защита от перебора пароля.** Per-IP throttle: 8 попыток
  логина/регистрации за 5 минут. После — 429.
- **Cookie-сессия.** JWT (HS256) подписанный `SECRET_KEY` из `.env`,
  cookie `httponly + samesite=lax`, флаг `Secure` автоматически
  включается при `ERUDIT_ENV=production` или `BASE_URL=https://…`.
- **CSP** ограничивает источники скриптов/стилей/коннектов до `'self'`
  + минимум inline. `frame-ancestors 'none'`, `base-uri 'self'`,
  `form-action 'self'`.
- **HSTS** только в production (`max-age=31536000; includeSubDomains`).
- **X-Frame-Options: DENY**, **X-Content-Type-Options: nosniff**,
  **Referrer-Policy: strict-origin-when-cross-origin**,
  **Permissions-Policy** запрещает геолокацию/микрофон/камеру.
- **Rate limiting** на чтение списка комнат и определений слов:
  100 RPM на пару `(cookie, path)`.
- **OAuth state** хранится на сервере с TTL 10 минут. Серверная
  валидация устойчива к смене origin (localhost ↔ 127.0.0.1) и
  к браузерам, режущим third-party cookies.
- **WebSocket-аутентификация** через ту же session cookie.
- **CSRF-защита по Origin.** Изменяющие запросы (POST/PUT/PATCH/DELETE)
  с чужим или `null` Origin отклоняются (403) — в дополнение к
  `samesite=lax`. WebSocket-хендшейк проверяется так же (анти-CSWSH).
- **Радио-прокси защищён от SSRF.** Приватные/внутренние адреса запрещены,
  редиректы перепроверяются на каждом hop'е, произвольный URL потока —
  только для авторизованных (иначе это открытый streaming-прокси).
- **Анти-brute-force не доверяет X-Forwarded-For из заголовка** — реальный
  IP подставляет uvicorn (`proxy_headers` + `FORWARDED_ALLOW_IPS`), иначе
  лимит обходился бы подделкой заголовка.

## Что нужно сделать перед деплоем в публичный интернет

1. Сгенерировать сильный `SECRET_KEY`: `python -c "import secrets; print(secrets.token_hex(32))"`
   и положить в `.env`. Никогда не коммитить.
2. Поставить `ERUDIT_ENV=production` и/или `BASE_URL=https://...`.
3. Поставить fail2ban / cloudflare / WAF на endpoint `/auth/*`.
4. Заменить SQLite на PostgreSQL (`DATABASE_URL=postgresql+asyncpg://...`).
5. Поставить reverse-proxy (nginx/caddy) с HTTPS и `X-Forwarded-For`.
6. Если разворачиваете за CDN — настроить `trusted_hosts` и убрать
   логирование полных request bodies.

## Известные ограничения

- **Rate limiter в памяти процесса.** Если масштабироваться больше чем
  на один воркер, нужно переложить на Redis.
- **Игра и создание комнат требуют аккаунта** (гостевой режим убран);
  WS-подключение без валидной сессии закрывается сразу после хендшейка.

## Куда сообщать о уязвимостях

iliy05032004@gmail.com — пишите «security:» в теме письма.
