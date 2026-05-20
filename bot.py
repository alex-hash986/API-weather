import os
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import telebot
from telebot import types
from dotenv import load_dotenv

from storage import load_user, save_user
from weather_app import (
    get_coordinates,
    get_current_weather,
    localize_weather_description,
    get_forecast_5d3h,
    get_air_pollution,
    analyze_air_pollution,
)

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

if not BOT_TOKEN:
    raise SystemExit("Ошибка: не задан BOT_TOKEN в .env")

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")


# -------------------------
# Helpers: formatting
# -------------------------
def _fmt_temp(v: Any) -> str:
    try:
        return f"{float(v):.1f}°C"
    except Exception:
        return "—"


def _safe_get_weather_line(city: str, lat: float, lon: float) -> Optional[str]:
    data = get_current_weather(lat, lon)
    if not data:
        return None
    temp = _fmt_temp(data.get("main", {}).get("temp"))
    desc = None
    w = data.get("weather", [])
    if isinstance(w, list) and w and isinstance(w[0], dict):
        desc = w[0].get("description")
    desc = localize_weather_description(desc) if desc else "—"
    return f"Погода в <b>{city}</b>: {temp}, {desc}"


def _extract_city_from_weather(data: Dict[str, Any]) -> str:
    name = data.get("name")
    return str(name) if name else "город"


def _group_forecast_by_date(points: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for p in points:
        dt_txt = p.get("dt_txt")
        if not isinstance(dt_txt, str):
            continue
        date = dt_txt.split(" ")[0]
        grouped.setdefault(date, []).append(p)
    return grouped


def _format_forecast_day(date: str, day_points: List[Dict[str, Any]]) -> str:
    lines = [f"<b>{date}</b>"]
    for p in day_points:
        dt_txt = p.get("dt_txt", "")
        t = _fmt_temp(p.get("main", {}).get("temp"))
        desc = "—"
        w = p.get("weather", [])
        if isinstance(w, list) and w and isinstance(w[0], dict):
            desc = w[0].get("description") or "—"
        time_part = dt_txt.split(" ")[1][:5] if " " in dt_txt else ""
        lines.append(f"{time_part} — {t}, {desc}")
    return "\n".join(lines)


def _ensure_user_defaults(u: Dict[str, Any]) -> Dict[str, Any]:
    u = dict(u or {})
    u.setdefault("city", "")
    u.setdefault("lat", None)
    u.setdefault("lon", None)
    notif = u.get("notifications") or {}
    if not isinstance(notif, dict):
        notif = {}
    notif.setdefault("enabled", False)
    notif.setdefault("interval_h", 2)
    notif.setdefault("last_sent_at", None)  # ISO str
    u["notifications"] = notif
    return u


# -------------------------
# Menu / keyboards
# -------------------------
def main_menu_kb() -> types.ReplyKeyboardMarkup:
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row("Текущая погода", "Прогноз на 5 дней")
    kb.row("Моя геолокация", "Сравнить города")
    kb.row("Расширенные данные", "Уведомления")
    return kb


def share_location_kb() -> types.ReplyKeyboardMarkup:
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    btn = types.KeyboardButton("Отправить геолокацию", request_location=True)
    kb.add(btn)
    kb.add("Назад в меню")
    return kb


# -------------------------
# Simple scheduler imitation
# -------------------------
def _maybe_send_notification(user_id: int) -> None:
    u = _ensure_user_defaults(load_user(user_id))
    notif = u["notifications"]
    if not notif.get("enabled"):
        return
    interval_h = int(notif.get("interval_h") or 2)

    # determine next due
    last = notif.get("last_sent_at")
    now = datetime.utcnow()
    if last:
        try:
            last_dt = datetime.fromisoformat(last)
        except Exception:
            last_dt = None
    else:
        last_dt = None

    if last_dt and now < last_dt + timedelta(hours=interval_h):
        return

    city = u.get("city") or "город"
    lat, lon = u.get("lat"), u.get("lon")
    if lat is None or lon is None:
        # cannot notify without location/city coords
        return

    line = _safe_get_weather_line(city, float(lat), float(lon))
    if not line:
        return

    bot.send_message(user_id, "🔔 Уведомление\n" + line, reply_markup=main_menu_kb())
    notif["last_sent_at"] = now.isoformat()
    u["notifications"] = notif
    save_user(user_id, u)


def _tick_notifications_on_update(message_user_id: int) -> None:
    # As required: imitate scheduler by checking on incoming updates
    try:
        _maybe_send_notification(message_user_id)
    except Exception:
        # no tracebacks to user
        pass


# -------------------------
# /start
# -------------------------

# -------------------------
# Inline mode: user types @YourBot <город>
# Returns a simple card: Temp / description / forecast link
# -------------------------
@bot.inline_handler(func=lambda q: True)
def inline_weather(query: types.InlineQuery):
    q = (query.query or "").strip()
    results = []
    if not q:
        hint = types.InlineQueryResultArticle(
            id="hint",
            title="Введите название города",
            description="Например: Москва",
            input_message_content=types.InputTextMessageContent("Введите название города после @бота, например: @бот Москва"),
        )
        results.append(hint)
        bot.answer_inline_query(query.id, results, cache_time=1)
        return

    coords = get_coordinates(q)
    if not coords:
        notfound = types.InlineQueryResultArticle(
            id="nf",
            title="Город не найден",
            description="Проверьте название",
            input_message_content=types.InputTextMessageContent("Город не найден."),
        )
        results.append(notfound)
        bot.answer_inline_query(query.id, results, cache_time=1)
        return

    lat, lon = coords
    w = get_current_weather(lat, lon)
    if not w:
        err = types.InlineQueryResultArticle(
            id="err",
            title="Не удалось получить погоду",
            description="Попробуйте позже",
            input_message_content=types.InputTextMessageContent("Не удалось получить погоду. Попробуйте позже."),
        )
        results.append(err)
        bot.answer_inline_query(query.id, results, cache_time=1)
        return

    city_name = _extract_city_from_weather(w) or q
    temp = _fmt_temp(w.get("main", {}).get("temp"))
    desc = "—"
    ww = w.get("weather", [])
    if isinstance(ww, list) and ww and isinstance(ww[0], dict):
        desc = localize_weather_description(ww[0].get("description"))

    # Forecast link: OpenWeather city page (has forecast widgets)
    city_id = w.get("id")
    if city_id:
        link = f"https://openweathermap.org/city/{city_id}"
    else:
        link = f"https://openweathermap.org/weathermap?basemap=map&cities=true&lat={lat}&lon={lon}&zoom=8"

    text = f"🌤 <b>{city_name}</b>\nТемпература: <b>{temp}</b>\nОписание: <i>{desc}</i>\nПрогноз: {link}"

    article = types.InlineQueryResultArticle(
        id="w1",
        title=f"{city_name}: {temp}",
        description=f"{desc} • прогноз по ссылке",
        input_message_content=types.InputTextMessageContent(text, parse_mode="HTML"),
    )
    results.append(article)
    bot.answer_inline_query(query.id, results, cache_time=10)

@bot.message_handler(commands=["start"])
def start(message: types.Message):
    _tick_notifications_on_update(message.from_user.id)
    bot.send_message(
        message.chat.id,
        "Привет! Я бот погоды ☁️\nВыбери действие в меню ниже.",
        reply_markup=main_menu_kb(),
    )


# -------------------------
# Current weather (by city or location)
# -------------------------
@bot.message_handler(func=lambda m: m.text == "Текущая погода")
def current_weather_entry(message: types.Message):
    _tick_notifications_on_update(message.from_user.id)
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("По городу", callback_data="cw_city"))
    kb.add(types.InlineKeyboardButton("По геолокации", callback_data="cw_loc"))
    bot.send_message(message.chat.id, "Выбери способ:", reply_markup=kb)


@bot.callback_query_handler(func=lambda c: c.data in ["cw_city", "cw_loc"])
def cw_choice(call: types.CallbackQuery):
    _tick_notifications_on_update(call.from_user.id)
    if call.data == "cw_city":
        bot.answer_callback_query(call.id)
        msg = bot.send_message(call.message.chat.id, "Введите город:")
        bot.register_next_step_handler(msg, _cw_by_city)
    else:
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, "Отправь геолокацию:", reply_markup=share_location_kb())


def _cw_by_city(message: types.Message):
    _tick_notifications_on_update(message.from_user.id)
    city = (message.text or "").strip()
    coords = get_coordinates(city)
    if not coords:
        bot.send_message(message.chat.id, "Город не найден.", reply_markup=main_menu_kb())
        return

    lat, lon = coords
    data = get_current_weather(lat, lon)
    if not data:
        bot.send_message(message.chat.id, "Не удалось получить погоду. Попробуйте позже.", reply_markup=main_menu_kb())
        return

    city_name = _extract_city_from_weather(data) or city
    line = _safe_get_weather_line(city_name, lat, lon)
    bot.send_message(message.chat.id, line or "Не удалось сформировать ответ.", reply_markup=main_menu_kb())

    # persist user
    u = _ensure_user_defaults(load_user(message.from_user.id))
    u.update({"city": city_name, "lat": lat, "lon": lon})
    save_user(message.from_user.id, u)


@bot.message_handler(content_types=["location"])
def on_location(message: types.Message):
    _tick_notifications_on_update(message.from_user.id)
    loc = message.location
    if not loc:
        bot.send_message(message.chat.id, "Пожалуйста, отправьте геолокацию (location).", reply_markup=share_location_kb())
        return

    lat, lon = loc.latitude, loc.longitude
    data = get_current_weather(lat, lon)
    if not data:
        bot.send_message(message.chat.id, "Не удалось получить погоду по геолокации.", reply_markup=main_menu_kb())
        return

    city_name = _extract_city_from_weather(data)
    line = _safe_get_weather_line(city_name, lat, lon)
    bot.send_message(message.chat.id, line or "Не удалось сформировать ответ.", reply_markup=main_menu_kb())

    # persist user
    u = _ensure_user_defaults(load_user(message.from_user.id))
    u.update({"city": city_name, "lat": lat, "lon": lon})
    save_user(message.from_user.id, u)


@bot.message_handler(func=lambda m: m.text == "Моя геолокация")
def my_location(message: types.Message):
    _tick_notifications_on_update(message.from_user.id)
    bot.send_message(message.chat.id, "Нажми кнопку ниже, чтобы отправить геолокацию:", reply_markup=share_location_kb())


# -------------------------
# Forecast 5 days with inline day picker
# -------------------------
@bot.message_handler(func=lambda m: m.text == "Прогноз на 5 дней")
def forecast_entry(message: types.Message):
    _tick_notifications_on_update(message.from_user.id)
    u = _ensure_user_defaults(load_user(message.from_user.id))
    lat, lon = u.get("lat"), u.get("lon")
    if lat is None or lon is None:
        bot.send_message(message.chat.id, "Сначала отправь геолокацию или выбери город (Текущая погода).", reply_markup=main_menu_kb())
        return

    points = get_forecast_5d3h(float(lat), float(lon))
    if not points:
        bot.send_message(message.chat.id, "Не удалось получить прогноз. Попробуйте позже.", reply_markup=main_menu_kb())
        return

    grouped = _group_forecast_by_date(points)
    dates = sorted(grouped.keys())[:5]
    kb = types.InlineKeyboardMarkup()
    for d in dates:
        kb.add(types.InlineKeyboardButton(d, callback_data=f"fc_day|{d}"))
    bot.send_message(message.chat.id, "Выбери день:", reply_markup=kb)


@bot.callback_query_handler(func=lambda c: isinstance(c.data, str) and c.data.startswith("fc_day|"))
def forecast_day(call: types.CallbackQuery):
    _tick_notifications_on_update(call.from_user.id)
    user_id = call.from_user.id
    date = call.data.split("|", 1)[1]
    u = _ensure_user_defaults(load_user(user_id))
    lat, lon = u.get("lat"), u.get("lon")
    if lat is None or lon is None:
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, "Сначала отправь геолокацию.", reply_markup=main_menu_kb())
        return

    points = get_forecast_5d3h(float(lat), float(lon))
    if not points:
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, "Не удалось получить прогноз.", reply_markup=main_menu_kb())
        return

    grouped = _group_forecast_by_date(points)
    day_points = grouped.get(date, [])
    text = _format_forecast_day(date, day_points[:8])  # show first 8 points for readability

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("⬅️ Назад", callback_data="fc_back"))
    bot.answer_callback_query(call.id)
    bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=kb)


@bot.callback_query_handler(func=lambda c: c.data == "fc_back")
def forecast_back(call: types.CallbackQuery):
    _tick_notifications_on_update(call.from_user.id)
    bot.answer_callback_query(call.id)
    # Reopen picker
    msg = types.Message(
        message_id=call.message.message_id,
        from_user=call.from_user,
        date=call.message.date,
        chat=call.message.chat,
        content_type="text",
        options={},
        json_string="",
    )
    # We cannot reliably reconstruct; just send a new picker
    forecast_entry(call.message)


# -------------------------
# Compare cities
# -------------------------
@bot.message_handler(func=lambda m: m.text == "Сравнить города")
def compare_entry(message: types.Message):
    _tick_notifications_on_update(message.from_user.id)
    msg = bot.send_message(message.chat.id, "Введите два города через запятую (например: Москва, Санкт-Петербург):")
    bot.register_next_step_handler(msg, _compare_cities)


def _compare_cities(message: types.Message):
    _tick_notifications_on_update(message.from_user.id)
    text = (message.text or "").strip()
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if len(parts) != 2:
        bot.send_message(message.chat.id, "Нужно два города через запятую.", reply_markup=main_menu_kb())
        return

    c1, c2 = parts
    res = []
    for city in [c1, c2]:
        coords = get_coordinates(city)
        if not coords:
            res.append((city, None, None))
            continue
        lat, lon = coords
        w = get_current_weather(lat, lon)
        if not w:
            res.append((city, None, None))
            continue
        temp = w.get("main", {}).get("temp")
        res.append((city, temp, w))

    # Table-like output
    lines = ["<b>Сравнение городов</b>", ""]
    for city, temp, _ in res:
        if temp is None:
            lines.append(f"{city}: — (не удалось получить данные)")
        else:
            lines.append(f"{city}: {_fmt_temp(temp)}")
    bot.send_message(message.chat.id, "\n".join(lines), reply_markup=main_menu_kb())


# -------------------------
# Extended data: weather + air quality
# -------------------------
@bot.message_handler(func=lambda m: m.text == "Расширенные данные")
def extended_data(message: types.Message):
    _tick_notifications_on_update(message.from_user.id)
    u = _ensure_user_defaults(load_user(message.from_user.id))
    lat, lon = u.get("lat"), u.get("lon")
    if lat is None or lon is None:
        bot.send_message(message.chat.id, "Сначала отправь геолокацию или выбери город.", reply_markup=main_menu_kb())
        return

    w = get_current_weather(float(lat), float(lon))
    if not w:
        bot.send_message(message.chat.id, "Не удалось получить погоду.", reply_markup=main_menu_kb())
        return

    city = _extract_city_from_weather(w)
    line = _safe_get_weather_line(city, float(lat), float(lon)) or f"Погода в {city}: —"

    ap = get_air_pollution(float(lat), float(lon))
    aq_text = "Качество воздуха: —"
    if ap and isinstance(ap.get("list"), list) and ap["list"]:
        comp = ap["list"][0].get("components", {})
        if isinstance(comp, dict):
            analysis = analyze_air_pollution(comp, extended=False)
            status = analysis.get("status", "—")
            # show a few key pollutants
            det = analysis.get("details", {})
            pm25 = det.get("pm2_5", {}).get("value")
            pm10 = det.get("pm10", {}).get("value")
            no2 = det.get("no2", {}).get("value")
            aq_text = f"Качество воздуха: <b>{status}</b>\nPM2.5: {pm25} | PM10: {pm10} | NO₂: {no2}"

    bot.send_message(message.chat.id, "📌 <b>Расширенные данные</b>\n" + line + "\n\n" + aq_text, reply_markup=main_menu_kb())


# -------------------------
# Notifications
# -------------------------
@bot.message_handler(func=lambda m: m.text == "Уведомления")
def notifications_menu(message: types.Message):
    _tick_notifications_on_update(message.from_user.id)
    u = _ensure_user_defaults(load_user(message.from_user.id))
    enabled = bool(u["notifications"].get("enabled"))
    interval_h = int(u["notifications"].get("interval_h") or 2)

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("✅ Включить" if not enabled else "❌ Выключить", callback_data="nt_toggle"))
    kb.add(types.InlineKeyboardButton("⏱ Интервал (часы)", callback_data="nt_interval"))
    bot.send_message(
        message.chat.id,
        f"Уведомления: <b>{'включены' if enabled else 'выключены'}</b>\nИнтервал: <b>{interval_h} ч</b>\n"
        "⚠️ Имитация планировщика: проверка выполняется при входящих сообщениях/кликах.",
        reply_markup=kb,
    )


@bot.callback_query_handler(func=lambda c: c.data in ["nt_toggle", "nt_interval"])
def notifications_actions(call: types.CallbackQuery):
    _tick_notifications_on_update(call.from_user.id)
    user_id = call.from_user.id
    u = _ensure_user_defaults(load_user(user_id))

    if call.data == "nt_toggle":
        bot.answer_callback_query(call.id)
        u["notifications"]["enabled"] = not bool(u["notifications"].get("enabled"))
        # reset last sent to allow immediate notify next time (optional)
        u["notifications"]["last_sent_at"] = None
        save_user(user_id, u)
        bot.send_message(call.message.chat.id, "Готово ✅", reply_markup=main_menu_kb())
        return

    if call.data == "nt_interval":
        bot.answer_callback_query(call.id)
        msg = bot.send_message(call.message.chat.id, "Введите интервал в часах (например: 2):")
        bot.register_next_step_handler(msg, _set_interval)
        return


def _set_interval(message: types.Message):
    _tick_notifications_on_update(message.from_user.id)
    text = (message.text or "").strip()
    try:
        val = int(text)
        if val <= 0 or val > 24:
            raise ValueError
    except ValueError:
        bot.send_message(message.chat.id, "Нужно целое число от 1 до 24.", reply_markup=main_menu_kb())
        return

    u = _ensure_user_defaults(load_user(message.from_user.id))
    u["notifications"]["interval_h"] = val
    u["notifications"]["last_sent_at"] = None
    save_user(message.from_user.id, u)
    bot.send_message(message.chat.id, f"Интервал установлен: {val} ч ✅", reply_markup=main_menu_kb())


# -------------------------
# Back to menu
# -------------------------
@bot.message_handler(func=lambda m: m.text == "Назад в меню")
def back_to_menu(message: types.Message):
    _tick_notifications_on_update(message.from_user.id)
    bot.send_message(message.chat.id, "Меню:", reply_markup=main_menu_kb())


# -------------------------
# Fallback: on any text -> check notifications and keep menu
# -------------------------
@bot.message_handler(func=lambda m: True, content_types=["text"])
def fallback(message: types.Message):
    _tick_notifications_on_update(message.from_user.id)
    # Keep chat friendly
    bot.send_message(message.chat.id, "Выбери действие в меню 👇", reply_markup=main_menu_kb())


if __name__ == "__main__":
    print("Bot is running...")
    bot.infinity_polling(timeout=30, long_polling_timeout=30)
