"""Where BudgetBuddy keeps its files, per operating system (§8).

Pure: :func:`app_dirs` works the three folders out from the platform name, the
environment and the home folder it is given. The small functions below it are
the shell that hands in ``sys.platform``, ``os.environ`` and the real home.
``$XDG_DATA_HOME``, ``$XDG_CONFIG_HOME`` and ``$XDG_STATE_HOME`` win on every
system when set, so tests (and anyone who wants to) can move them.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from budgetbuddy import APP_ID, APP_NAME

DB_NAME = f"{APP_ID}.db"
LOCK_NAME = f"{APP_ID}.lock"
PREFS_NAME = "prefs.json"
LOG_NAME = f"{APP_ID}.log"
BACKUP_COUNT = 3


@dataclass(frozen=True, slots=True)
class AppDirs:
    """The app's three folders: data (database, backups, lock), config (prefs), state (log)."""

    data: Path
    config: Path
    state: Path


def app_dirs(platform: str, env: Mapping[str, str], home: Path) -> AppDirs:
    """Return BudgetBuddy's folders for one operating system.

    Args:
        platform: ``sys.platform``: "linux" (and other Unix), "darwin" (macOS) or "win32".
        env: the environment variables (XDG_*_HOME, APPDATA, LOCALAPPDATA are read).
        home: the user's home folder, used when a variable is unset.

    Returns:
        Linux and other Unix: ~/.local/share, ~/.config and ~/.local/state (XDG).
        macOS: ~/Library/Application Support/BudgetBuddy for data and prefs,
        ~/Library/Logs/BudgetBuddy for the log. Windows: %APPDATA%\\BudgetBuddy for
        data and prefs, %LOCALAPPDATA%\\BudgetBuddy\\Logs for the log. A set
        XDG_*_HOME variable replaces its folder on every system.
    """
    if platform == "darwin":
        support = home / "Library" / "Application Support" / APP_NAME
        native = AppDirs(support, support, home / "Library" / "Logs" / APP_NAME)
    elif platform == "win32":
        roaming = Path(env.get("APPDATA") or home / "AppData" / "Roaming") / APP_NAME
        local = Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local") / APP_NAME
        native = AppDirs(roaming, roaming, local / "Logs")
    else:
        native = AppDirs(home / ".local" / "share" / APP_ID, home / ".config" / APP_ID,
                         home / ".local" / "state" / APP_ID)
    data, config, state = (env.get(f"XDG_{key}_HOME") for key in ("DATA", "CONFIG", "STATE"))
    return AppDirs(
        Path(data) / APP_ID if data else native.data,
        Path(config) / APP_ID if config else native.config,
        Path(state) / APP_ID if state else native.state,
    )


def _home() -> Path:
    """Return the home folder ($HOME first, as on Unix; else what Python finds)."""
    return Path(os.environ.get("HOME") or Path.home())


def _dirs() -> AppDirs:
    return app_dirs(sys.platform, os.environ, _home())


def data_dir() -> Path:
    """Return the folder of the database, its backups and the lock."""
    return _dirs().data


def config_dir() -> Path:
    """Return the folder of prefs.json."""
    return _dirs().config


def state_dir() -> Path:
    """Return the folder of the log."""
    return _dirs().state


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
