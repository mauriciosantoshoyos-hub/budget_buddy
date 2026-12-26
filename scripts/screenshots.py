#!/usr/bin/env python3
"""Render every screen with made-up sample data to PNG files (no display needed).

Usage: ``python3 scripts/screenshots.py OUT_DIR [--dark] [--size N]``. It uses a
scratch data folder, never your real database. ``docs/screenshot-month.png``
is made with ``python3 scripts/screenshots.py docs --only month``.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--dark", action="store_true")
    parser.add_argument("--size", type=int, default=11)
    parser.add_argument("--only", default="")
    args = parser.parse_args(argv)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    tmp = tempfile.TemporaryDirectory()
    for key in ("DATA", "CONFIG", "STATE"):
        os.environ[f"XDG_{key}_HOME"] = str(Path(tmp.name) / key.lower())

    from PySide6.QtWidgets import QApplication, QWidget

    from budgetbuddy.db import InstanceLock, create_new_db
    from budgetbuddy.model import Store
    from budgetbuddy.prefs import default_prefs
    from budgetbuddy.ui.app import application
    from budgetbuddy.ui.main import MainWindow
    from budgetbuddy.ui.widgets import Theme
    from scripts.sample_data import MONTH, fill

    conn = create_new_db()
    fill(Store(conn))
    lock = InstanceLock()
    lock.acquire()
    app = application()
    theme = Theme(app, "dark" if args.dark else "light", args.size)
    prefs = default_prefs()
    prefs["last_viewed_month"] = MONTH
    win = MainWindow(conn, prefs, lock, theme)
    win.resize(1480, 940)
    win.show()
    args.out.mkdir(parents=True, exist_ok=True)
    suffix = "-dark" if args.dark else ""

    def shot(widget: QWidget, name: str) -> None:
        for _ in range(3):
            app.processEvents()
        widget.grab().save(str(args.out / f"screenshot-{name}{suffix}.png"))

    pages = {"month": 0, "projections": 1, "settings": 2}
    for name, index in pages.items():
        if args.only and name != args.only:
            continue
        win.select_tab(index)
        if name == "month":
            # A selected bill, so Edit, Delete and Deactivate show their colors.
            power = next(e for e in win.store.entities() if e.name == "Power")
            win.month_page.select_entity(power.id)
        shot(win, name)
    if not args.only:
        from budgetbuddy.ui.entity_dialog import EntityDialog
        from budgetbuddy.ui.whatif_dialog import WhatIfDialog

        win.select_tab(0)
        win.month_page.run_audit()
        shot(win, "audit")
        win.month_page.hide_audit()
        visa = next(e for e in win.store.entities() if e.name == "Car Loan")
        dlg = EntityDialog(win, win.store, win.prompts, month=MONTH, entity=visa)
        dlg.show()
        shot(dlg, "edit")
        dlg.close()
        what = WhatIfDialog(win, MONTH, 12)
        what.show()
        key = next(k for k, r in what.by_key.items() if r.name == "Car Loan" and r.field == "amount")
        what.choose(key)
        what.entry.setText("500.00")
        what.commit()
        shot(what, "whatif")
        what.close()
    win.close()
    QApplication.processEvents()
    tmp.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
