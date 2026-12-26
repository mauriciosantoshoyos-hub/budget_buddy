"""prefs.json — UI prefs only. Atomic write. Missing/malformed → defaults.

Cleaning is pure: :func:`prefs_from_json` turns whatever the file held into
usable prefs and :func:`prefs_payload` picks what to write. :func:`load_prefs`
and :func:`save_prefs` are the shell that reads and writes the file.
"""

from __future__ import annotations

import json
import math
import os
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from budgetbuddy.errors import ValidationError
from budgetbuddy.months import parse_month
from budgetbuddy.paths import prefs_path

DEFAULT_TEXT_SIZE = 11
MIN_TEXT_SIZE = 8
MAX_TEXT_SIZE = 32
DEFAULT_THEME = "light"
THEMES = ("light", "dark")
# Theme names saved by the older tkinter UI, mapped to the Light / Dark choice.
LEGACY_THEMES = {
    "house-light": "light",
    "solarized-light": "light",
    "house-dark": "dark",
    "nord": "dark",
    "dusk": "dark",
    "solarized-dark": "dark",
    "high-contrast": "dark",
}
MONTH_GROUPS = ("account", "section")  # Month table: Group by Account / Section (§5.1)
DEFAULT_MONTH_GROUP = "account"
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


def valid_month_group(value: Any) -> str:
    """Return ``value`` when it is one of MONTH_GROUPS, else the default ("account").

    value: the raw ``month_group`` from prefs (any JSON type).
    """
    return value if isinstance(value, str) and value in MONTH_GROUPS else DEFAULT_MONTH_GROUP


def clean_groups_open(value: Any) -> dict[str, bool]:
    """Return the usable part of a stored ``groups_open`` map (account group key -> open).

    value: the raw ``groups_open`` from prefs (any JSON type). Only string keys with
    true/false values are kept; anything else gives an empty map (every group open).
    """
    if not isinstance(value, dict):
        return {}
    return {k: v for k, v in value.items() if isinstance(k, str) and isinstance(v, bool)}


def default_prefs() -> dict[str, Any]:
    """Return a new dict of the default prefs (the caller may change it)."""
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
        "month_group": DEFAULT_MONTH_GROUP,
        "groups_open": {},
    }


def _load_last_month(value: Any) -> str | None:
    """A stored ``last_viewed_month`` if it is a valid month, else None."""
    if not isinstance(value, str):
        return None
    try:
        return parse_month(value)
    except ValidationError:
        return None


def prefs_from_json(data: Any) -> dict[str, Any]:
    """Turn parsed prefs.json into usable prefs (pure).

    Args:
        data: whatever the file's JSON held; anything but an object gives the defaults.

    Returns:
        A new prefs dict: the defaults, with each stored value that is valid
        (clamped for the text size, legacy theme names mapped) in place.
    """
    prefs = default_prefs()
    if not isinstance(data, dict):
        return prefs
    if "text_size" in data:
        prefs["text_size"] = clamp_text_size(data["text_size"])
    theme = data.get("theme")
    if isinstance(theme, str):
        key = LEGACY_THEMES.get(theme.lower(), theme.lower())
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
    prefs["month_group"] = valid_month_group(data.get("month_group"))
    prefs["groups_open"] = clean_groups_open(data.get("groups_open"))
    return prefs


def prefs_payload(prefs: Mapping[str, Any]) -> dict[str, Any]:
    """Return what :func:`save_prefs` writes for ``prefs`` (pure).

    Args:
        prefs: the prefs in use; invalid text size, theme or horizon fall back to defaults.

    Returns:
        A new dict of the seven stored keys.
    """
    return {
        "text_size": clamp_text_size(prefs.get("text_size", DEFAULT_TEXT_SIZE)),
        "theme": prefs.get("theme") if prefs.get("theme") in THEMES else DEFAULT_THEME,
        "sections_open": prefs.get("sections_open") or default_prefs()["sections_open"],
        "last_viewed_month": prefs.get("last_viewed_month"),
        "horizon": prefs.get("horizon") if valid_horizon(prefs.get("horizon")) else DEFAULT_HORIZON,
        "month_group": valid_month_group(prefs.get("month_group")),
        "groups_open": clean_groups_open(prefs.get("groups_open")),
    }


def load_prefs(path: Path | None = None) -> dict[str, Any]:
    """Read prefs.json (shell); a missing or unreadable file gives the defaults.

    Args:
        path: the file to read; None uses the usual prefs path.

    Returns:
        A new prefs dict (see :func:`prefs_from_json`).
    """
    target = path or prefs_path()
    if not target.exists():
        return default_prefs()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return default_prefs()
    return prefs_from_json(data)


def save_prefs(prefs: Mapping[str, Any], path: Path | None = None) -> None:
    """Write prefs.json atomically, owner-only (shell).

    Args:
        prefs: the prefs in use (see :func:`prefs_payload` for what is kept).
        path: the file to write; None uses the usual prefs path.
    """
    target = path or prefs_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(target.parent, stat.S_IRWXU)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(prefs_payload(prefs), indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    tmp.replace(target)
