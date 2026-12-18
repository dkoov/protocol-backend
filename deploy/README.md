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

## Вход: почта с кодом, VK ID, Яндекс ID

Всё включается строками в `~/protokol/backend/.env` на сервере, после правки — `sudo systemctl restart protokol-api`.
Ключи и пароли в чат и в git не отправлять.

**Почта для кодов.** Aeza закрывает исходящую почту на стандартных портах 25, 465 и 587 (проверено
27.11.2026), поэтому Яндекс и Gmail с этого сервера не отправят. Mail.ru принимает на запасном порту 2525
с шифрованием STARTTLS — он открыт. Завести ящик на mail.ru, в настройках «Безопасность» → «Пароли
для внешних приложений» создать пароль (обычный не подойдёт), затем:

```
SMTP_HOST=smtp.mail.ru
SMTP_PORT=2525
SMTP_USER=protokol.app@mail.ru
SMTP_PASSWORD=<пароль для внешних приложений>
SMTP_FROM=Протокол <protokol.app@mail.ru>
EMAIL_VERIFICATION=true
```

**Яндекс ID** (проще, начать с него). На oauth.yandex.ru: «Создать приложение» → «Для авторизации
пользователей». Название «Протокол», иконка, почта для связи. Платформа «Веб-сервисы»,
Redirect URI: `https://dkoov.ru/protokol/v1/auth/oauth/yandex/callback`. Доступы: «Адрес электронной почты»
и «Логин, имя и фамилия, пол». После создания в карточке приложения — ClientID и Client secret:

```
YANDEX_CLIENT_ID=<ClientID>
YANDEX_CLIENT_SECRET=<Client secret>
```

**VK ID.** Вход в кабинет id.vk.ru — только через VK Бизнес ID; профиль бизнеса нужно подтвердить
в течение 60 дней после создания первого приложения, иначе приложение заблокируют.
«Мои приложения» → «Добавить приложение», платформа **Web**, базовый домен `dkoov.ru`,
доверенный redirect URL `https://dkoov.ru/protokol/v1/auth/oauth/vk/callback`.
В «Ключи доступа»: уровень конфиденциальности «Конфиденциальное», IP-адрес сервера `109.120.147.159`.
В «Доступы» включить почту (если она в расширенных — появится после подтверждения профиля;
без почты вход тоже работает, просто аккаунт будет без адреса).

```
VK_CLIENT_ID=<ID приложения>
VK_SERVICE_TOKEN=<Сервисный ключ доступа>
```

Проверка: `curl https://dkoov.ru/protokol/v1/auth/providers` — включённые способы будут `true`,
и в приложении появятся кнопки.

## Оплата: тарифы и пакеты минут

Что продаётся, задано в `app/services/billing.py` (`PRODUCTS`): «Про» на 30 дней — 300 минут в месяц,
пакеты по 60 и 300 минут (не сгорают). Автопродления нет — каждая покупка разовая.

**Учебная оплата** (`BILLING_PROVIDER=test`, по умолчанию): вместо карты страница с кнопками
«Оплатить» и «Отменить». Деньги не списываются — подходит для защиты курсовой. Но минуты так может
получить любой пользователь, поэтому перед публикацией в RuStore переключитесь на ЮKassa.

**ЮKassa, тестовый магазин** (деньги тоже не списываются, но страница оплаты настоящая):

1. Зарегистрируйтесь на yookassa.ru и в личном кабинете создайте **тестовый магазин**.
2. «Интеграция» → «Ключи API» → выпустите секретный ключ (начинается с `test_`). Там же — `shopId`.
3. «Интеграция» → «HTTP-уведомления»: адрес `https://dkoov.ru/protokol/v1/billing/yookassa/notifications`,
   события `payment.succeeded` и `payment.canceled`. Без уведомлений тоже работает — сервер спрашивает
   статус сам, когда браузер возвращается со страницы оплаты, — но с ними надёжнее.
4. На сервере (`LANG=C.UTF-8 nano ~/protokol/backend/.env`):

```
BILLING_PROVIDER=yookassa
YOOKASSA_SHOP_ID=<shopId>
YOOKASSA_SECRET_KEY=<секретный ключ>
```

5. `sudo systemctl restart protokol-api`. Платите тестовыми картами из документации ЮKassa
   («Тестирование» → «Тестовые банковские карты»).

Боевой магазин — тот же путь с боевыми ключами; для него ЮKassa попросит самозанятость или ИП
и чеки по 54-ФЗ.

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
