# Telegram Weather Bot (OpenWeather)

Учебный проект: Telegram-бот погоды на базе OpenWeather API.

## ✅ Что реализовано по условиям ДЗ

**Структура и безопасность**
- `bot.py`, `weather_app.py`, `storage.py`, `requirements.txt`, `.gitignore`, `.env.example`, `User_Data.json`, `README.md`
- Токены и ключи берутся из `.env` через `python-dotenv`, в коде ключей нет
- `.gitignore`: `.env`, `venv/`, `__pycache__/`

**weather_app.py**
- `get_coordinates(city, limit=1) -> (lat, lon) | None` (Geocoding, `lang=ru`)
- `get_current_weather(lat, lon) -> dict | None` (Current Weather, `units=metric&lang=ru`)
- `get_forecast_5d3h(lat, lon) -> list[dict] | None` (5 days / 3h)
- `get_air_pollution(lat, lon) -> dict | None`
- `analyze_air_pollution(components, extended=False) -> dict` (RU-статус + детали)
- Ретраи при 429 и сетевых ошибках: до 3 попыток с паузами 1/2/4 секунды

**storage.py**
- `load_user(user_id) -> dict`
- `save_user(user_id, data) -> None`
- Формат данных:
  ```json
  {
    "<user_id>": {
      "city": "...",
      "lat": 55.75,
      "lon": 37.61,
      "notifications": {"enabled": true, "interval_h": 2, "last_sent_at": "ISO"}
    }
  }
  ```

**bot.py**
- `/start` — меню
- «Текущая погода» — по городу или по геолокации
- «Прогноз на 5 дней» — inline-выбор дня + “Назад”
- «Моя геолокация» — принимает `location` и сохраняет
- «Сравнить города» — ввод двух городов, табличный вывод температур
- «Расширенные данные» — погода + Air Quality (RU-статусы)
- «Уведомления» — вкл/выкл и интервал (часы), имитация планировщика:
  проверка выполняется при входящих апдейтах (сообщения/клики)

## 🚀 Установка и запуск

### 1) Создать виртуальное окружение и установить зависимости
**Windows (PowerShell):**
```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

### 2) Создать `.env`
Скопируй `.env.example` → `.env` и вставь реальные ключи:
```env
OW_API_KEY=ваш_ключ_openweather
BOT_TOKEN=ваш_токен_telegram
```

### 3) Запуск
```bash
python bot.py
```

## 🧪 Мини-проверки
- Невалидный город → сообщение «Город не найден.»
- Геолокации нет → просьба отправить location
- 429 / временная сеть → ретраи 1s/2s/4s (до 3 попыток)

---

Если нужно — могу добавить:
- более красивый формат “таблицы” сравнения городов,
- более детальную расшифровку Air Quality в сообщении,
- отдельный режим выбора города “по умолчанию”.


## ⭐ Средний уровень (добавлено)

- Кэш OpenWeather на 10 минут в `./.cache/*.json` по ключу `lat, lon, endpoint`.
- Локализация: если API вернул EN-описания, они переводятся на русский (наиболее частые статусы).
- Inline-режим: можно писать в любом чате `@<имя_бота> Москва` — бот вернёт карточку с температурой, описанием и ссылкой на прогноз.
  > Важно: включите Inline Mode в BotFather (Bot Settings → Inline Mode → Enable).
