# BudgetBuddy

[![Buy Me a Coffee](https://img.shields.io/badge/Buy_Me_a_Coffee-support-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/mauriciosarr)

BudgetBuddy is a desktop app for planning monthly bills and paying down debt. List your checking accounts, bills, credit cards, loans and paychecks once, and it shows each month at a glance: what's paid, what's still due, and what's left over. It projects your checking balance and debts months ahead, warns before checking dips below $0 or a card goes over its limit, and shows when each card or loan will be paid off.

If you keep your books in GnuCash, BudgetBuddy can read them (never write) to set itself up and to check that your plan matches what actually happened. Written in Python with PySide6 (Qt 6); runs on Linux and Guix (X11), in Light or Dark.

![The Month tab with sample data: stat cards for checking, income, expenses and what's left over, then bills, cards, loans and paychecks for December with Paid / Due chips](docs/screenshot-month.png)

*Sample data only.* The full behavior is in the spec: [References/spec.md](References/spec.md).

## Run

On Guix, from a clone (or with the script on its own, which clones to `~/src/budget_buddy`):

```
./start.scm
```

It pulls the latest code, builds the environment from `manifest.scm` (`python`, `python-pyside-6`) and starts the app. By hand: `guix shell -m manifest.scm -- python3 -m budgetbuddy`.

Elsewhere: `pip install PySide6`, then `python3 -m budgetbuddy` from the repo root.

First launch asks for a start month (`YYYY-MM`). There is no sample data in your database; to try the app on made-up data, point the XDG variables at a scratch folder and run `python3 scripts/sample_data.py` first.

## Tests

```
python3 -m unittest discover -s tests
```

Window tests run offscreen (`QT_QPA_PLATFORM=offscreen`, set by the tests) and are skipped without PySide6. To run them on a real X server: `QT_QPA_PLATFORM=xcb xvfb-run -a python3 -m unittest discover -s tests`. Type checks: `mypy --strict budgetbuddy/ui`; lint: `ruff check budgetbuddy tests scripts`.

`python3 scripts/screenshots.py OUT_DIR [--dark] [--size N]` renders every screen with sample data (this is how `docs/screenshot-month.png` is made, with `--only month`).

## Data

| File | Location |
| --- | --- |
| Database | `~/.local/share/budgetbuddy/budgetbuddy.db` |
| Backups | `budgetbuddy.db.bak.1`–`.3` |
| Lock | `budgetbuddy.lock` |
| Prefs (theme, text size, sections, last month, horizon) | `~/.config/budgetbuddy/prefs.json` |
| Log | `~/.local/state/budgetbuddy/budgetbuddy.log` |

Each folder follows `$XDG_DATA_HOME`, `$XDG_CONFIG_HOME` and `$XDG_STATE_HOME` when set.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
