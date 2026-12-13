"""XDG paths. Tests override via $XDG_*_HOME."""

from __future__ import annotations

import os
from pathlib import Path

from budgetbuddy import APP_ID

DB_NAME = f"{APP_ID}.db"
LOCK_NAME = f"{APP_ID}.lock"
PREFS_NAME = "prefs.json"
LOG_NAME = f"{APP_ID}.log"
BACKUP_COUNT = 3


def _home() -> Path:
    return Path(os.environ.get("HOME") or Path.home())


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    if base:
        return Path(base) / APP_ID
    return _home() / ".local" / "share" / APP_ID


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / APP_ID
    return _home() / ".config" / APP_ID


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME")
    if base:
        return Path(base) / APP_ID
    return _home() / ".local" / "state" / APP_ID


def db_path() -> Path:
    return data_dir() / DB_NAME


def lock_path() -> Path:
    return data_dir() / LOCK_NAME


def prefs_path() -> Path:
    return config_dir() / PREFS_NAME


def log_path() -> Path:
    return state_dir() / LOG_NAME


def backup_path(n: int) -> Path:
    if n < 1 or n > BACKUP_COUNT:
        raise ValueError("backup index out of range")
    return data_dir() / f"{DB_NAME}.bak.{n}"
