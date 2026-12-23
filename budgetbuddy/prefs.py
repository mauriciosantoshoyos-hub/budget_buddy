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
from budgetbuddy.paths import prefs_path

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
    return math.floor(value + 0.5)


def clamp_text_size(value: Any) -> int:
    """Turn a stored text size into a usable point size (§8 Prefs).

    value: the raw ``text_size`` from prefs.json (any JSON type).
    Returns a whole size within 8–32; a value that isn't a finite number
    (including JSON's Infinity / NaN, or a string like "1e400") gets the default.
    """
    if isinstance(value, bool):
        return DEFAULT_TEXT_SIZE
    if isinstance(value, int):
        n = value
    elif isinstance(value, (float, str)):
        try:
            number = float(value)
        except ValueError:
            return DEFAULT_TEXT_SIZE
        if not math.isfinite(number):
            return DEFAULT_TEXT_SIZE
        n = _round_half_up_int(number)
    else:
        return DEFAULT_TEXT_SIZE
    return max(MIN_TEXT_SIZE, min(MAX_TEXT_SIZE, n))


def valid_horizon(value: Any) -> bool:
    """True if ``value`` is one of the allowed projection horizons.

    value: the raw ``horizon`` from prefs (any JSON type). It must be a real
    int: ``12.0`` and ``True`` compare equal to ints but are not valid.
    """
    return type(value) is int and value in HORIZONS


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
    if valid_horizon(horizon):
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
        "horizon": prefs.get("horizon") if valid_horizon(prefs.get("horizon")) else DEFAULT_HORIZON,
    }
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    tmp.replace(target)
