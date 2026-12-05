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
