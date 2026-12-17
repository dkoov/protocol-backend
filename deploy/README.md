# Сервер «Протокол» на VPS

Боевой адрес API: **https://dkoov.ru/protokol/v1/**, документация: https://dkoov.ru/protokol/docs.

## Как это устроено

VPS (1 ядро, 2 ГБ, Нидерланды) уже держит личный VPN и сайт dkoov.ru. Порт 443 занят VPN (Xray Reality):
всё, что не является VPN-подключением, он прозрачно отдаёт nginx на `127.0.0.1:8443`, где живёт сайт.
Сервер приложения встроен туда же: nginx по пути `/protokol/` проксирует на uvicorn `127.0.0.1:8000`.
**Настройки VPN (Xray, 3x-ui) не меняются**, добавлен только один `location` в конфиг сайта.

Тяжёлая работа (расшифровка, спикеры, итоги) идёт в облаке OpenRouter, сервер только режет файл
ffmpeg и пересылает его. Поэтому 1 ядра и 2 ГБ хватает.

VPN всегда в приоритете: сервис ограничен 900 МБ памяти и 70% ядра, процессор и диск ему достаются
с пониженным приоритетом (`deploy/protokol-api.service`). Аудио после успешной обработки удаляется,
на сервере остаётся только текст — килобайты на встречу (`KEEP_AUDIO=false`). База — SQLite, очередь — фоновый поток:
для курсового проекта этого достаточно и не нужен Docker.

## Первая установка

Пакеты и uv:

```bash
sudo env NEEDRESTART_SUSPEND=1 apt-get install -y --no-install-recommends ffmpeg && curl -LsSf https://astral.sh/uv/install.sh | sh
```

Код (с ноутбука, из корня репозитория):

```bash
rsync -a --delete --exclude .venv --exclude storage --exclude '*.db' --exclude .env backend/ pale:~/protokol/backend/
```

Настройки на сервере, `~/protokol/backend/.env`:

```
DATABASE_URL=sqlite:////home/mark/protokol/data/protokol.db
STORAGE_DIR=/home/mark/protokol/data/storage
QUEUE_BACKEND=inline
JWT_SECRET=<python3 -c "import secrets; print(secrets.token_hex(32))">
AI_PROVIDER=openrouter
OPENROUTER_API_KEY=<ключ>
```

Сервис и nginx:

```bash
cd ~/protokol/backend && ~/.local/bin/uv sync --no-dev --frozen --python 3.12 && mkdir -p ~/protokol/data
```

```bash
sudo cp deploy/protokol-api.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now protokol-api
```

Вставить `deploy/nginx-protokol.conf` в блок `listen 127.0.0.1:8443 ssl` файла `/etc/nginx/sites-enabled/dkoov.ru`, затем:

```bash
sudo nginx -t && sudo systemctl reload nginx
```

Проверка:

```bash
curl https://dkoov.ru/protokol/health
```

## Бэкап

Каждую ночь в 03:30 `deploy/backup.sh` копирует базу в `~/protokol/backups/` (сжато, последние 7 дней).
Установка (один раз):

```bash
(crontab -l 2>/dev/null; echo "30 3 * * * /home/mark/protokol/backend/deploy/backup.sh") | crontab -
```

Восстановление: остановить сервис, распаковать нужную копию поверх `~/protokol/data/protokol.db`, запустить.

```bash
sudo systemctl stop protokol-api && gunzip -c ~/protokol/backups/<копия>.db.gz > ~/protokol/data/protokol.db && sudo systemctl start protokol-api
```

## Обновление

```bash
rsync -a --delete --exclude .venv --exclude storage --exclude '*.db' --exclude .env backend/ pale:~/protokol/backend/ && ssh pale 'cd ~/protokol/backend && ~/.local/bin/uv sync --no-dev --frozen --python 3.12 && sudo systemctl restart protokol-api'
```

## Приложение под этот сервер

```bash
./gradlew assembleDebug -PapiBaseUrl=https://dkoov.ru/protokol/v1/
```

## Логи

```bash
ssh pale 'journalctl -u protokol-api -n 100 --no-pager'
```
