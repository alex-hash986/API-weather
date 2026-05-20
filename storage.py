import json
import os
from typing import Dict, Any

DATA_FILE = os.path.join(os.path.dirname(__file__), "User_Data.json")


def _safe_load_json(path: str) -> Dict[str, Any]:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
        return {}
    except (OSError, json.JSONDecodeError):
        return {}


def _safe_write_json(path: str, data: Dict[str, Any]) -> None:
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def load_user(user_id: int) -> Dict[str, Any]:
    """Load user record from User_Data.json. Returns {} if not found."""
    db = _safe_load_json(DATA_FILE)
    return db.get(str(user_id), {})


def save_user(user_id: int, data: Dict[str, Any]) -> None:
    """Upsert user record into User_Data.json."""
    db = _safe_load_json(DATA_FILE)
    db[str(user_id)] = data
    _safe_write_json(DATA_FILE, db)
