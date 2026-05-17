# ════════════════════════════════════════════
#  LOGIST AI BOT — CONFIGURATION
#  Вставьте свои ключи здесь
# ════════════════════════════════════════════

# ── ОБЯЗАТЕЛЬНО: токен вашего Telegram бота ─
# Создать бота: https://t.me/BotFather → /newbot
TELEGRAM_BOT_TOKEN = "ВСТАВЬТЕ_ТОКЕН_БОТА_СЮДА"

# ── ОПЦИОНАЛЬНО: OpenRouter API ключ ────────
# Без него — бот работает на regex-режиме (mock)
# Получить: https://openrouter.ai/keys
OPENROUTER_API_KEY = ""

# ── Telegram ID администратора ───────────────
# Ваш личный chat_id (узнать: https://t.me/userinfobot)
# Получает системные алерты и имеет доступ к /admin
ADMIN_CHAT_ID = 0  # замените на ваш числовой ID

# ── Настройки ────────────────────────────────
BOT_LANGUAGE = "ru"        # язык интерфейса бота
MAX_HISTORY  = 10          # сообщений в истории
DEBUG        = False       # подробные логи
