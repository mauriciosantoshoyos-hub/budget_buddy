"""prefs.json — UI prefs only. Atomic write. Missing/malformed → defaults."""

from __future__ import annotations

import json
import math
import os
import stat
from pathlib import Path
from typing import Any

from budgetbuddy.errors import ValidationError
from budgetbuddy.months import parse_month
from budgetbuddy.paths import config_dir, prefs_path

DEFAULT_TEXT_SIZE = 11
MIN_TEXT_SIZE = 8
MAX_TEXT_SIZE = 32
DEFAULT_THEME = "house-light"
LEGACY_THEMES = {"light": "house-light", "dark": "house-dark"}
THEMES = (
    "house-light",
    "house-dark",
    "nord",
    "dusk",
    "solarized-light",
    "solarized-dark",
    "high-contrast",
)
HORIZONS = (3, 6, 12, 24)
DEFAULT_HORIZON = 12


def _round_half_up_int(value: float) -> int:
    return int(math.floor(value + 0.5))


def clamp_text_size(value: Any) -> int:
    if isinstance(value, bool):
        return DEFAULT_TEXT_SIZE
    if isinstance(value, int):
        n = value
    elif isinstance(value, float):
        n = _round_half_up_int(value)
    elif isinstance(value, str):
        try:
            n = _round_half_up_int(float(value))
        except ValueError:
            return DEFAULT_TEXT_SIZE
    else:
        return DEFAULT_TEXT_SIZE
    return max(MIN_TEXT_SIZE, min(MAX_TEXT_SIZE, n))


def default_prefs() -> dict[str, Any]:
    return {
        "text_size": DEFAULT_TEXT_SIZE,
        "theme": DEFAULT_THEME,
        "sections_open": {
            "checking": True,
            "spent_from_checking": True,
            "credit_cards": True,
            "loans": True,
            "charged_to_cards": True,
            "income": True,
        },
        "last_viewed_month": None,
        "horizon": DEFAULT_HORIZON,
    }


def _load_last_month(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return parse_month(value)
    except ValidationError:
        return None


def load_prefs(path: Path | None = None) -> dict[str, Any]:
    prefs = default_prefs()
    target = path or prefs_path()
    if not target.exists():
        return prefs
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return prefs
    if not isinstance(data, dict):
        return prefs
    if "text_size" in data:
        prefs["text_size"] = clamp_text_size(data["text_size"])
    theme = data.get("theme")
    if isinstance(theme, str):
        key = LEGACY_THEMES.get(theme.lower(), theme)
        if key in THEMES:
            prefs["theme"] = key
    horizon = data.get("horizon")
    if horizon in HORIZONS:
        prefs["horizon"] = horizon
    sections = data.get("sections_open")
    if isinstance(sections, dict):
        merged = dict(prefs["sections_open"])
        for key, val in sections.items():
            if key in merged and isinstance(val, bool):
                merged[key] = val
        prefs["sections_open"] = merged
    if "last_viewed_month" in data:
        prefs["last_viewed_month"] = _load_last_month(data["last_viewed_month"])
    return prefs


def save_prefs(prefs: dict[str, Any], path: Path | None = None) -> None:
    target = path or prefs_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(target.parent, stat.S_IRWXU)
    payload = {
        "text_size": clamp_text_size(prefs.get("text_size", DEFAULT_TEXT_SIZE)),
        "theme": prefs.get("theme") if prefs.get("theme") in THEMES else DEFAULT_THEME,
        "sections_open": prefs.get("sections_open") or default_prefs()["sections_open"],
        "last_viewed_month": prefs.get("last_viewed_month"),
        "horizon": prefs.get("horizon") if prefs.get("horizon") in HORIZONS else DEFAULT_HORIZON,
    }
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    tmp.replace(target)
