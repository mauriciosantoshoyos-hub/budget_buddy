"""Owner-only log, capped at 1 MB of whole lines."""

from __future__ import annotations

import os
import stat
import traceback
from pathlib import Path

from budgetbuddy.paths import log_path, state_dir

LOG_MAX = 1_000_000


def ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, stat.S_IRWXU)


def ensure_private_file(path: Path) -> None:
    if path.exists():
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def _trim_to_max(data: bytes) -> bytes:
    if len(data) <= LOG_MAX:
        return data
    data = data[-LOG_MAX:]
    nl = data.find(b"\n")
    if nl >= 0:
        data = data[nl + 1 :]
    return data


def append_log(text: str) -> None:
    ensure_private_dir(state_dir())
    path = log_path()
    existing = path.read_bytes() if path.exists() else b""
    addition = text.encode("utf-8", errors="replace")
    if not addition.endswith(b"\n"):
        addition += b"\n"
    combined = existing + addition
    if len(combined) > LOG_MAX:
        if len(addition) >= LOG_MAX:
            combined = _trim_to_max(addition)
        else:
            combined = _trim_to_max(combined)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(combined)
    os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    tmp.replace(path)


def log_exception(exc: BaseException) -> None:
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    append_log(tb)
