# Деплой в production

Два поддерживаемых пути: **Docker Compose** (рекомендуется) и **bare-metal**
(systemd + venv). В обоих случаях TLS терминирует reverse-proxy (Caddy или nginx).

## Чек-лист перед запуском

1. `SECRET_KEY` — сгенерировать и положить в `.env`:
   `python -c "import secrets; print(secrets.token_hex(32))"`
   Без него в production сервер **не стартует** (сброс ключа = разлогин всех).
2. `ERUDIT_ENV=production` и `BASE_URL=https://ваш-домен` — включает
   Secure-cookies и HSTS.
3. `POSTGRES_PASSWORD` — сильный пароль (для docker compose обязателен).
4. OAuth (опционально): в консолях Google/Discord добавить redirect
   `https://ваш-домен/auth/google/callback` (и discord аналогично).
5. DNS → сервер, порты 80/443 открыты, 8000 наружу **закрыт**.

## Вариант A: Docker Compose

```bash
git clone <repo> && cd erudit
cp .env.example .env        # заполнить SECRET_KEY, BASE_URL, POSTGRES_PASSWORD
docker compose up -d --build
curl http://127.0.0.1:8000/healthz   # {"status":"ok"} после прогрева
```

Первый старт занимает 1–3 минуты: контейнер скачивает словарь и pymorphy3
строит кэш (сохраняется в volume `erudit_data` — дальше старт мгновенный).
Healthcheck образа учитывает это (`start-period=300s`).

Приложение слушает только `127.0.0.1:8000` — наружу его выводит reverse-proxy.

### Reverse-proxy: Caddy (проще всего)

`/etc/caddy/Caddyfile`:

```
ваш-домен.ru {
    reverse_proxy 127.0.0.1:8000
}
```

Caddy сам получает и продлевает сертификаты Let's Encrypt и проксирует
WebSocket без дополнительной настройки.

### Reverse-proxy: nginx

```nginx
server {
    listen 443 ssl http2;
    server_name ваш-домен.ru;
    # ssl_certificate / ssl_certificate_key — certbot

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        # WebSocket
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 300s;   # держим WS при длинных ходах
    }
}
```

## Вариант B: bare-metal (systemd)

```bash
sudo useradd --system --home /opt/erudit erudit
sudo git clone <repo> /opt/erudit && cd /opt/erudit
sudo -u erudit python3 -m venv .venv
sudo -u erudit .venv/bin/pip install -r requirements.txt
sudo -u erudit .venv/bin/python scripts/download_dict.py
sudo -u erudit cp .env.example .env && sudo -u erudit nano .env
```

`/etc/systemd/system/erudit.service`:

```ini
[Unit]
Description=Erudit game server
After=network.target postgresql.service
Wants=postgresql.service

[Service]
Type=simple
User=erudit
WorkingDirectory=/opt/erudit
ExecStart=/opt/erudit/.venv/bin/python server.py
Restart=on-failure
RestartSec=5
# Hardening
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=/opt/erudit/data
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now erudit
journalctl -u erudit -f      # логи
```

## Мониторинг

- `GET /healthz` — 200 `{"status":"ok"}` когда БД доступна и словарь загружен,
  иначе 503. Подходит для uptime-мониторинга (UptimeRobot и т.п.),
  docker healthcheck и LB-проб.
- Логи пишутся в stdout (journald / `docker logs`). Уровень — `LOG_LEVEL`.

## Бэкапы

Единственное персистентное состояние — PostgreSQL (аккаунты, история игр, ELO).
Словарь и кэш восстанавливаются автоматически.

```bash
# docker
docker compose exec db pg_dump -U erudit erudit | gzip > backup-$(date +%F).sql.gz
# восстановление
gunzip -c backup-2026-07-04.sql.gz | docker compose exec -T db psql -U erudit erudit
```

Поставьте в cron ежедневно и уносите копии с сервера.

## Обновление

```bash
git pull
docker compose up -d --build        # docker
# или: sudo systemctl restart erudit  (bare-metal, после pip install -r ...)
```

Схема БД создаётся идемпотентно (`create_all`) — новые таблицы/колонки
добавляются автоматически только для новых таблиц; изменение существующих
колонок потребует ручной миграции (или внедрения Alembic — см. ограничения).

Активные партии живут в памяти процесса: рестарт разрывает текущие игры
(клиенты переподключаются в лобби). Обновляйтесь в часы минимальной нагрузки.

## Известные ограничения масштабирования

- **Ровно 1 воркер.** Комнаты, WebSocket-подключения и rate-limiter живут
  в памяти процесса. Больше одного uvicorn-воркера или нескольких реплик
  запускать **нельзя** — потребуется вынос состояния в Redis и sticky
  sessions. Одного процесса хватает на сотни одновременных игроков
  (игра пошаговая, нагрузка лёгкая).
- **Миграции.** `create_all` не меняет существующие колонки; при эволюции
  схемы добавить Alembic.
- Прочее — в [SECURITY.md](SECURITY.md).
