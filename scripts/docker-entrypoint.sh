#!/bin/sh
# Точка входа контейнера: докачивает словарь при первом запуске
# (data/ — persistent volume), затем стартует сервер.
set -e

cd /app

if [ ! -s data/words.txt ]; then
    echo "data/words.txt не найден — скачиваю словарь..."
    python scripts/download_dict.py
fi

exec python server.py
