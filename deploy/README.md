# Развёртывание «Протокола» на VPS

[Локальный запуск](../README.md) · [Сервис systemd](protokol-api.service) · [Прокси nginx](nginx-protokol.conf) · [Резервная копия SQLite](backup.sh)

В этой схеме nginx принимает HTTPS на пути `/protokol/` и передаёт запросы Uvicorn на `127.0.0.1:8000`. Приложение использует SQLite и фоновый поток. Для Android адрес API имеет вид `https://<домен>/protokol/v1/`.

## Каталоги и первая установка

Локальные пути отсчитываются от корня `protocol-backend`. На сервере примеры используют `~/protokol/backend` для кода, `~/protokol/data` для базы и файлов, `~/protokol/backups` для копий. В шаблонах systemd и резервного копирования замени имя пользователя и абсолютные пути на свои.

1. Подготовь Linux-сервер с Python 3.12, uv, nginx, systemd и FFmpeg. Создай каталоги от имени пользователя сервиса.
2. Передавай только отслеживаемые файлы выбранной версии. В примере `protokol-vps` — настроенное у тебя имя SSH-хоста. Перед обновлением действующего сервера сначала прочитай раздел про резервные копии.
3. Для первой установки выполни следующие команды на компьютере из корня серверного репозитория.

```bash
ssh protokol-vps 'mkdir -p ~/protokol/backend ~/protokol/data ~/protokol/backups'
git archive HEAD | ssh protokol-vps 'tar -x -C ~/protokol/backend'
```

На VPS перейди в `~/protokol/backend`, выполни `uv sync --no-dev --frozen --python 3.12` и создай закрытый для других пользователей файл `.env`. В примере замени `<user>` в обоих путях и задай собственный случайный секрет JWT. Перед открытием регистрации настрой отправку почты.

```dotenv
DATABASE_URL=sqlite:////home/<user>/protokol/data/protokol.db
STORAGE_DIR=/home/<user>/protokol/data/storage
PUBLIC_BASE_URL=https://<домен>/protokol
QUEUE_BACKEND=inline
JWT_SECRET=<секрет сервера>
AI_PROVIDER=fake
BILLING_PROVIDER=off
EMAIL_VERIFICATION=true
```

В `PUBLIC_BASE_URL` укажи внешний адрес без `/v1` и завершающего слеша. Сервер использует его для входа через Яндекс и возврата со страницы оплаты.

Для обработки реального звука задай `AI_PROVIDER=openrouter` и `OPENROUTER_API_KEY`. Проверь доступность ffmpeg и ffprobe пользователю сервиса. Настройку хранения исходного аудио определяет `KEEP_AUDIO`.

## Запуск и проверка

В каталоге кода на VPS проверь `User`, `WorkingDirectory`, `EnvironmentFile` и пути запуска в копии файла сервиса. Команда `ExecStartPre` применит миграции перед стартом API.

```bash
sudo cp deploy/protokol-api.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now protokol-api
curl -fsS http://127.0.0.1:8000/health
```

Подключи блок из `deploy/nginx-protokol.conf` внутри HTTPS-конфигурации своего сайта. Проверь конфигурацию командой `sudo nginx -t` и после успешной проверки выполни `sudo systemctl reload nginx`. Открой `/protokol/health` на своём домене и проверь ответ `{"status":"ok"}`. Журнал сервиса доступен через `journalctl -u protokol-api -n 100 --no-pager`.

## Почта, вход и оплата

- Для кодов подтверждения настрой `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` и `SMTP_FROM`. Без SMTP код попадает в журнал разработки. Проверь регистрацию тестового пользователя и получение письма.
- Для Яндекс ID укажи `YANDEX_CLIENT_ID` и `YANDEX_CLIENT_SECRET`. Зарегистрируй адрес возврата `https://<домен>/protokol/v1/auth/oauth/yandex/callback`. Доступные способы входа показывает `/protokol/v1/auth/providers`.
- По умолчанию доступно 20 минут в месяц, покупка пакетов отключена. Режим `BILLING_PROVIDER=test` позволяет начислять минуты без оплаты и подходит только для закрытого тестирования.
- Для интеграции с ЮKassa предусмотрены `BILLING_PROVIDER=yookassa`, `YOOKASSA_SHOP_ID` и `YOOKASSA_SECRET_KEY`. Адрес уведомлений — `https://<домен>/protokol/v1/billing/yookassa/notifications`. На тестовом магазине проверь события `payment.succeeded` и `payment.canceled`.

После изменения окружения перезапусти сервис. Значения секретов храни только на сервере.

## Доступ к админке

Панель находится по пути `/protokol/admin/`. Для входа нужен пользователь с паролем и правами администратора. Из каталога кода на VPS выполни `.venv/bin/python -m app.admin.make_admin admin@example.org`, заменив адрес на подтверждённый адрес администратора. Для отзыва прав добавь `--remove`.

В карточке пользователя можно изменить имя, почту, лимит, бонусные минуты и роль. Карточка встречи показывает статус, длительность и технические сведения. Расшифровка, итоги и содержимое документов в неё не включены.

## Резервные копии и обновление

1. Сверь значения `DB` и `DIR` в отдельной настроенной копии `backup.sh`. Запусти её и проверь архив. Скрипт хранит семь последних копий SQLite. Отдельно сохрани каталог загруженных файлов и защищённую копию настроек.
2. Для ежедневного запуска в 03:30 добавь в crontab пользователя сервиса строку `30 3 * * * /bin/sh "$HOME/protokol/backend/deploy/backup.sh"`, если именно там лежит настроенная копия.
3. Перед обновлением сохрани предыдущую версию кода. Разверни архив выбранного коммита в чистый каталог, перенеси настройки и проверь пути сервиса. Повтори установку зависимостей. При замене файла сервиса выполни `sudo systemctl daemon-reload`.
4. Выполни `sudo systemctl restart protokol-api`. Проверь журнал миграций, доступность API и обработку тестовой записи. При восстановлении останови сервис, распакуй копию базы в отдельный файл, проверь её и согласованность с версией кода до замены рабочей базы.

## Подключение Android

В корне [Android-репозитория](https://github.com/dkoov/protocol) собери приложение с адресом своего сервера, например `./gradlew :app:assembleDebug -PapiBaseUrl=https://example.org/protokol/v1/`.
