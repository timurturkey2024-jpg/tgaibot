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
