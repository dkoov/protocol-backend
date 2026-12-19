# Развёртывание «Протокола» на VPS

[Локальный запуск](../README.md) · [Сервис systemd](protokol-api.service) · [Прокси nginx](nginx-protokol.conf) · [Резервная копия SQLite](backup.sh)

В этой схеме nginx принимает HTTPS на пути `/protokol/` и передаёт запросы Uvicorn на `127.0.0.1:8000`. Приложение использует SQLite и фоновый поток. Для Android адрес API имеет вид `https://<домен>/protokol/v1/`.

## Каталоги и первая установка

Локальные пути отсчитываются от корня `protocol-backend`. На сервере примеры используют `~/protokol/backend` для кода, `~/protokol/data` для базы и файлов, `~/protokol/backups` для копий. В шаблоне systemd замените пользователя `protokol` и путь `/home/protokol` на значения для Вашего сервера. Скрипт резервного копирования использует домашний каталог пользователя, который его запускает.

1. Подготовьте Linux-сервер с Python 3.12, uv, nginx, systemd и FFmpeg. Создайте каталоги от имени пользователя сервиса.
2. Передавайте только отслеживаемые файлы выбранной версии. Замените `protokol-vps` на имя хоста из Вашей конфигурации SSH. Перед обновлением действующего сервера сначала прочитайте раздел про резервные копии.
3. Для первой установки выполните следующие команды на компьютере из корня серверного репозитория.

```bash
ssh protokol-vps 'mkdir -p ~/protokol/backend ~/protokol/data ~/protokol/backups'
git archive HEAD | ssh protokol-vps 'tar -x -C ~/protokol/backend'
```

На VPS перейдите в `~/protokol/backend`, выполните `uv sync --no-dev --frozen --python 3.12` и создайте закрытый для других пользователей файл `.env`. В примере замените `<user>` в обоих путях и задайте собственный случайный секрет JWT. Перед открытием регистрации настройте отправку почты.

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

В `PUBLIC_BASE_URL` укажите внешний адрес без `/v1` и завершающего слеша. Сервер использует его для входа через Яндекс и возврата со страницы оплаты.

Для обработки реального звука задайте `AI_PROVIDER=openrouter` и `OPENROUTER_API_KEY`. Убедитесь, что пользователь сервиса может запускать ffmpeg и ffprobe. Настройку хранения исходного аудио определяет `KEEP_AUDIO`.

## Запуск и проверка

В каталоге кода на VPS проверьте `User`, `WorkingDirectory`, `EnvironmentFile` и пути запуска в копии файла сервиса. Команда `ExecStartPre` применит миграции перед стартом API.

```bash
sudo cp deploy/protokol-api.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now protokol-api
curl -fsS http://127.0.0.1:8000/health
```

Подключите блок из `deploy/nginx-protokol.conf` внутри HTTPS-конфигурации своего сайта. Проверьте конфигурацию командой `sudo nginx -t` и после успешной проверки выполните `sudo systemctl reload nginx`. Откройте `/protokol/health` на своём домене и проверьте ответ `{"status":"ok"}`. Журнал сервиса доступен через `journalctl -u protokol-api -n 100 --no-pager`.

## Почта, вход и оплата

- Для кодов подтверждения настройте `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` и `SMTP_FROM`. Без SMTP код попадает в журнал разработки. Проверьте регистрацию тестового пользователя и получение письма.
- Для Яндекс ID укажите `YANDEX_CLIENT_ID` и `YANDEX_CLIENT_SECRET`. Зарегистрируйте адрес возврата `https://<домен>/protokol/v1/auth/oauth/yandex/callback`. Доступные способы входа показывает `/protokol/v1/auth/providers`.
- По умолчанию доступно 20 минут в месяц, покупка пакетов отключена. Режим `BILLING_PROVIDER=test` позволяет начислять минуты без оплаты и подходит только для закрытого тестирования.
- Для интеграции с ЮKassa предусмотрены `BILLING_PROVIDER=yookassa`, `YOOKASSA_SHOP_ID` и `YOOKASSA_SECRET_KEY`. Адрес уведомлений — `https://<домен>/protokol/v1/billing/yookassa/notifications`. На тестовом магазине проверьте события `payment.succeeded` и `payment.canceled`.

После изменения окружения перезапустите сервис. Значения секретов храните только на сервере.

## Доступ к админке

Панель находится по пути `/protokol/admin/`. Для входа нужен пользователь с паролем и правами администратора. Из каталога кода на VPS выполните `.venv/bin/python -m app.admin.make_admin admin@example.org`, заменив адрес на подтверждённый адрес администратора. Для отзыва прав добавьте `--remove`.

В карточке пользователя можно изменить имя, почту, лимит, бонусные минуты и роль. Карточка встречи показывает статус, длительность и технические сведения. Расшифровка, итоги и содержимое документов в неё не включены.

## Резервные копии и обновление

1. Сверьте значения `DB` и `DIR` в отдельной настроенной копии `backup.sh`. Запустите её и проверьте архив. Скрипт хранит семь последних копий SQLite. Отдельно сохраните каталог загруженных файлов и защищённую копию настроек.
2. Для ежедневного запуска в 03:30 добавьте в crontab пользователя сервиса строку `30 3 * * * /bin/sh "$HOME/protokol/backend/deploy/backup.sh"`, если именно там лежит настроенная копия.
3. Перед обновлением сохраните предыдущую версию кода. Разверните архив выбранного коммита в чистый каталог, перенесите настройки и проверьте пути сервиса. Повторите установку зависимостей. При замене файла сервиса выполните `sudo systemctl daemon-reload`.
4. Выполните `sudo systemctl restart protokol-api`. Проверьте журнал миграций, доступность API и обработку тестовой записи. При восстановлении остановите сервис, распакуйте копию базы в отдельный файл, проверьте её и согласованность с версией кода до замены рабочей базы.

## Подключение Android

В корне [Android-репозитория](https://github.com/dkoov/protocol) соберите приложение с адресом своего сервера, например `./gradlew :app:assembleDebug -PapiBaseUrl=https://example.org/protokol/v1/`.
