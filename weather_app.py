import os
import time
import json
import hashlib
from typing import Any, Dict, List, Optional, Tuple

import requests
from dotenv import load_dotenv

load_dotenv()
OW_API_KEY = os.getenv("OW_API_KEY", "").strip()

GEOCODING_URL = "https://api.openweathermap.org/geo/1.0/direct"
CURRENT_URL = "https://api.openweathermap.org/data/2.5/weather"
FORECAST_URL = "https://api.openweathermap.org/data/2.5/forecast"
AIR_URL = "https://api.openweathermap.org/data/2.5/air_pollution"

MAX_RETRIES = 3
BACKOFF_SECONDS = [1, 2, 4]

CACHE_DIR = os.path.join(os.path.dirname(__file__), ".cache")
CACHE_TTL_SECONDS = 10 * 60  # 10 minutes


# -------------------------
# Localization helpers
# -------------------------
_EN_RU_WEATHER = {
    "clear sky": "ясно",
    "few clouds": "малооблачно",
    "scattered clouds": "переменная облачность",
    "broken clouds": "облачно с прояснениями",
    "overcast clouds": "пасмурно",
    "mist": "туман",
    "smoke": "дымка",
    "haze": "мгла",
    "dust": "пыль",
    "fog": "туман",
    "sand": "песчаная пыль",
    "ash": "пепел",
    "squalls": "шквалы",
    "tornado": "торнадо",
    "snow": "снег",
    "light snow": "небольшой снег",
    "heavy snow": "сильный снег",
    "sleet": "мокрый снег",
    "rain": "дождь",
    "light rain": "небольшой дождь",
    "moderate rain": "умеренный дождь",
    "heavy intensity rain": "сильный дождь",
    "very heavy rain": "очень сильный дождь",
    "extreme rain": "ливень",
    "freezing rain": "ледяной дождь",
    "shower rain": "ливневый дождь",
    "light intensity shower rain": "небольшой ливень",
    "thunderstorm": "гроза",
    "thunderstorm with rain": "гроза с дождём",
    "thunderstorm with light rain": "гроза с небольшим дождём",
    "thunderstorm with heavy rain": "гроза с сильным дождём",
    "drizzle": "морось",
    "light intensity drizzle": "слабая морось",
    "heavy intensity drizzle": "сильная морось",
}


def localize_weather_description(desc: Optional[str]) -> str:
    """Translate common OpenWeather EN descriptions to RU if needed."""
    if not desc:
        return "—"
    d = desc.strip()
    low = d.lower()
    if low in _EN_RU_WEATHER:
        return _EN_RU_WEATHER[low]
    # If it already contains Cyrillic, assume RU
    if any("а" <= ch.lower() <= "я" for ch in d):
        return d
    return d  # fallback (may be EN, but we tried)


# -------------------------
# Cache helpers (lat,lon,endpoint)
# -------------------------
def _cache_path(endpoint: str, lat: float, lon: float) -> str:
    os.makedirs(CACHE_DIR, exist_ok=True)
    # normalize coords a bit to avoid filesystem issues
    key = f"{endpoint}|{lat:.5f}|{lon:.5f}"
    h = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
    return os.path.join(CACHE_DIR, f"{endpoint}_{h}.json")


def _cache_get(endpoint: str, lat: float, lon: float) -> Optional[Any]:
    path = _cache_path(endpoint, lat, lon)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        fetched_at = payload.get("fetched_at")
        data = payload.get("data")
        if not isinstance(fetched_at, (int, float)):
            return None
        if time.time() - float(fetched_at) > CACHE_TTL_SECONDS:
            return None
        return data
    except (OSError, json.JSONDecodeError):
        return None


def _cache_set(endpoint: str, lat: float, lon: float, data: Any) -> None:
    path = _cache_path(endpoint, lat, lon)
    payload = {"fetched_at": int(time.time()), "lat": lat, "lon": lon, "endpoint": endpoint, "data": data}
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        # Cache failure should not break app
        pass


# -------------------------
# HTTP helper with retries
# -------------------------
def _request_json(url: str, params: Dict[str, Any]) -> Tuple[Optional[Any], Optional[str], Optional[int]]:
    """HTTP GET with retries on 429 and transient network errors.
    Returns (json_data, error_message, status_code).
    """
    if not OW_API_KEY:
        return None, "Не задан OW_API_KEY в .env", None

    params = dict(params)
    params["appid"] = OW_API_KEY

    last_status = None

    for attempt in range(MAX_RETRIES):
        try:
            resp = requests.get(url, params=params, timeout=12)
            last_status = resp.status_code

            if resp.status_code == 429:
                if attempt < MAX_RETRIES - 1:
                    time.sleep(BACKOFF_SECONDS[attempt])
                    continue
                return None, "Слишком много запросов (429). Попробуйте позже.", resp.status_code

            if resp.status_code >= 400:
                if resp.status_code == 401:
                    return None, "Невалидный API-ключ OpenWeather (401). Проверьте OW_API_KEY.", resp.status_code
                return None, f"Ошибка OpenWeather: HTTP {resp.status_code}", resp.status_code

            try:
                return resp.json(), None, resp.status_code
            except ValueError:
                return None, "OpenWeather вернул некорректный JSON.", resp.status_code

        except requests.exceptions.RequestException:
            if attempt < MAX_RETRIES - 1:
                time.sleep(BACKOFF_SECONDS[attempt])
                continue
            return None, "Сетевая ошибка. Проверьте интернет.", last_status

    return None, "Неизвестная ошибка.", last_status


def get_coordinates(city: str, limit: int = 1) -> Optional[Tuple[float, float]]:
    """City -> (lat, lon) using OpenWeather Geocoding."""
    city = (city or "").strip()
    if not city:
        return None

    data, err, _ = _request_json(GEOCODING_URL, {"q": city, "limit": limit, "lang": "ru"})
    if err or not isinstance(data, list) or len(data) == 0:
        return None

    first = data[0]
    lat = first.get("lat")
    lon = first.get("lon")
    if lat is None or lon is None:
        return None
    try:
        return float(lat), float(lon)
    except (TypeError, ValueError):
        return None


def get_current_weather(lat: float, lon: float) -> Optional[Dict[str, Any]]:
    cached = _cache_get("current", lat, lon)
    if isinstance(cached, dict):
        return cached

    data, err, _ = _request_json(CURRENT_URL, {"lat": lat, "lon": lon, "units": "metric", "lang": "ru"})
    if err or not isinstance(data, dict):
        return None

    # Ensure RU description if API returned EN
    try:
        w = data.get("weather", [])
        if isinstance(w, list) and w and isinstance(w[0], dict):
            d = w[0].get("description")
            w[0]["description"] = localize_weather_description(d)
    except Exception:
        pass

    _cache_set("current", lat, lon, data)
    return data


def get_forecast_5d3h(lat: float, lon: float) -> Optional[List[Dict[str, Any]]]:
    cached = _cache_get("forecast", lat, lon)
    if isinstance(cached, dict):
        lst = cached.get("list")
        if isinstance(lst, list):
            return [x for x in lst if isinstance(x, dict)]

    data, err, _ = _request_json(FORECAST_URL, {"lat": lat, "lon": lon, "units": "metric", "lang": "ru"})
    if err or not isinstance(data, dict):
        return None

    # Localize descriptions inside list if needed
    lst = data.get("list")
    if isinstance(lst, list):
        for p in lst:
            if isinstance(p, dict):
                w = p.get("weather", [])
                if isinstance(w, list) and w and isinstance(w[0], dict):
                    d = w[0].get("description")
                    w[0]["description"] = localize_weather_description(d)

    _cache_set("forecast", lat, lon, data)
    lst = data.get("list")
    if not isinstance(lst, list):
        return None
    return [x for x in lst if isinstance(x, dict)]


def get_air_pollution(lat: float, lon: float) -> Optional[Dict[str, Any]]:
    cached = _cache_get("air", lat, lon)
    if isinstance(cached, dict):
        return cached

    data, err, _ = _request_json(AIR_URL, {"lat": lat, "lon": lon})
    if err or not isinstance(data, dict):
        return None

    _cache_set("air", lat, lon, data)
    return data


def analyze_air_pollution(components: Dict[str, Any], extended: bool = False) -> Dict[str, Any]:
    """Return RU status + details for air pollution components."""
    thresholds = {
        "pm2_5": [(0, 12, "Хорошо"), (12, 35, "Умеренно"), (35, 55, "Вредно"), (55, 150, "Очень вредно")],
        "pm10":  [(0, 50, "Хорошо"), (50, 100, "Умеренно"), (100, 250, "Вредно"), (250, 600, "Очень вредно")],
        "no2":   [(0, 40, "Хорошо"), (40, 80, "Умеренно"), (80, 200, "Вредно"), (200, 400, "Очень вредно")],
        "o3":    [(0, 60, "Хорошо"), (60, 120, "Умеренно"), (120, 180, "Вредно"), (180, 300, "Очень вредно")],
        "co":    [(0, 4000, "Хорошо"), (4000, 9000, "Умеренно"), (9000, 15000, "Вредно"), (15000, 40000, "Очень вредно")],
        "so2":   [(0, 20, "Хорошо"), (20, 80, "Умеренно"), (80, 250, "Вредно"), (250, 500, "Очень вредно")],
    }

    def label_for(p: str, v: float) -> str:
        for lo, hi, lab in thresholds.get(p, []):
            if lo <= v < hi:
                return lab
        return "Неизвестно"

    details: Dict[str, Any] = {}
    worst_rank = {"Хорошо": 0, "Умеренно": 1, "Вредно": 2, "Очень вредно": 3, "Неизвестно": 0}
    worst_label = "Хорошо"

    for k in ["pm2_5", "pm10", "no2", "o3", "co", "so2"]:
        v = components.get(k)
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        lab = label_for(k, fv)
        details[k] = {"value": fv, "status": lab}
        if worst_rank.get(lab, 0) > worst_rank.get(worst_label, 0):
            worst_label = lab

    result = {"status": worst_label, "details": details}
    if extended:
        result["thresholds_note"] = "Пороговые значения приблизительные (учебная сводка)."
    return result
