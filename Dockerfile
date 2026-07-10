# Эрудит — production-образ.
# Сборка:  docker build -t erudit .
# Запуск:  docker compose up -d   (см. docker-compose.yml)
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Зависимости отдельным слоем — кэшируются между сборками
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Непривилегированный пользователь; data/ — volume со словарём и кэшем
RUN useradd --create-home erudit \
    && mkdir -p /app/data \
    && chown -R erudit:erudit /app
USER erudit

EXPOSE 8000

# start-period большой: при первом старте pymorphy3 прогоняет словарь
# через морфоанализатор (1–2 минуты), потом читает кэш мгновенно.
HEALTHCHECK --interval=30s --timeout=5s --start-period=300s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"

ENTRYPOINT ["/app/scripts/docker-entrypoint.sh"]
