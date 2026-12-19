# tgaibot

Telegram-бот на DeepSeek. Работает через long polling (входящие порты и домен не нужны).

## Деплой на VPS
```bash
git clone <repo> && cd tgaibot
cp .env.example .env && nano .env
docker compose up -d --build
docker compose logs -f
```

## Проверка сети перед деплоем (если на VPS есть VPN)
```bash
curl -sS -m 10 https://api.telegram.org   # должен ответить (даже 404 — ок)
curl -sS -m 10 https://api.anthropic.com  # должен ответить (даже 404 — ок)
```
Если Telegram не открывается — задай `TELEGRAM_PROXY`. Если VPN ломает Docker — `network_mode: host`.

## Vercel (вебхук)
1. Импортировать репозиторий в Vercel.
2. Env: `BOT_TOKEN`, `DEEPSEEK_API_KEY`, `WEBHOOK_SECRET` (длинная случайная строка), `ALLOWED_USER_IDS`.
3. Storage → Marketplace → Upstash Redis → подключить к проекту (память диалогов).
4. После деплоя открыть один раз `https://<проект>.vercel.app/api/setup?key=<WEBHOOK_SECRET>`.

Переезд на VPS: `docker compose up -d --build` (polling; вебхук сам снимется при старте).

## Business-режим (бот отвечает клиентам в ваших личных чатах)
1. @BotFather → /mybots → бот → Bot Settings → **Business Mode** → включить.
2. Telegram → Настройки → Telegram для бизнеса → Чат-боты → выбрать бота, дать право отвечать.
3. В боте: `/business` — режим (Выкл / Черновик / Авто), `/persona текст` — сведения для ответов.
Бот молчит час после вашего ручного ответа, не более 15 автоответов на чат в час, сложное передаёт вам.

### Режим «Входящие» (кто мне что писал)
Пока бот подключён как Business-бот, он ведёт журнал ваших личных переписок (30 дней, `LOG_DAYS`). В меню `/menu` выберите
режим **Входящие** и спрашивайте: «кто мне писал сегодня?», «что просил Иван?», «кому я не ответил?».
Журнал ведётся только с момента подключения. Очистить: `/clearlog`. Часовой пояс сводок: `UTC_OFFSET` (по умолчанию 3).

## Мини-приложение (Telegram Mini App)
Просмотр переписок из журнала, поиск, вопросы к журналу, настройки Business. Сервер встроен в бота (порт 8080 в контейнере,
наружу не публикуется — только `127.0.0.1:8080`). Каждый запрос подтверждается подписью Telegram (`initData`), пускаются только `ALLOWED_USER_IDS`.
Нужен публичный **HTTPS**-адрес, который проксирует на `127.0.0.1:8080`; затем в `.env`: `WEBAPP_URL=https://...` — и в боте появится кнопка «Открыть».

## Анимированные эмодзи (пак в стиле Oyni)
В `assets/oyni` лежат 17 исходных эмодзи пака и 11 новых иконок в том же стиле (кремовый + коралловый, прозрачный фон, тёмная обводка — читаются и на светлой, и на тёмной теме):
`study`, `write`, `translate`, `inbox`, `spark`, `ok`, `math`, `wait`, `today`, `short`, `more`.
Перегенерировать новые TGS (без загрузки):
```bash
python tools/oyni_pack.py
```
Создать пак в Telegram и прописать ID иконок в `.env` (на VPS):
```bash
cd /opt/tgaibot
docker compose build
docker compose run --rm -v "$PWD:/host" bot python tools/oyni_pack.py --upload --write-env /host/.env
docker compose up -d
```
Скрипт создаёт custom-emoji пак `oyni_bot_by_<бот>` (если уже есть — берёт ID из него; пересоздать: `--recreate`), выводит `ICON_IDS`, `TEXT_ICON_IDS`, `EMOJI_IDS` и сам вписывает их в `.env`.
После `docker compose up -d` бот использует анимированные иконки в меню, кнопках и тексте. Если Telegram не примет premium-иконки — останется автоматический откат на обычные эмодзи.
