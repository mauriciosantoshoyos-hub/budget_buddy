# BudgetBuddy

[![Buy Me a Coffee](https://img.shields.io/badge/Buy_Me_a_Coffee-support-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/mauriciosarr)

BudgetBuddy is a desktop app for planning monthly bills and paying down debt. List your checking accounts, bills, credit cards, loans and paychecks once, and it shows each month at a glance: what's paid, what's still due, and what's left over. Each account's month is one list (everything paid from or into it, with a Type column) that you can sort by date, amount or name, or switch to the fixed sections. It projects your checking balance and debts months ahead, warns before checking dips below $0 or a card goes over its limit, and shows when each card or loan will be paid off.

If you keep your books in GnuCash, BudgetBuddy can read them (never write) to set itself up and to check that your plan matches what actually happened. Written in Python with PySide6 (Qt 6); runs on Linux (Guix, X11), macOS and Windows, in Light or Dark.

![The Month tab with sample data: stat cards for checking, income, expenses and what's left over, then one sorted list per account for December with Type chips and Paid / Due chips](docs/screenshot-month.png)

*Sample data only.* The full behavior is in the spec: [References/spec.md](References/spec.md).

## Run

You need Python 3.12 or newer and PySide6 (Qt 6). First launch asks for a start month (`YYYY-MM`).

### Linux on Guix

From a clone (or with the script on its own, which clones to `~/src/budget_buddy`):

```
./start.scm
```

It pulls the latest code, builds the environment from `manifest.scm` (`python`, `python-pyside-6`) and starts the app. By hand: `guix shell -m manifest.scm -- python3 -m budgetbuddy`.

### Other Linux

```
git clone https://github.com/mauriciosantoshoyos-hub/budget_buddy.git
cd budget_buddy
python3 -m venv .venv
.venv/bin/pip install PySide6
.venv/bin/python -m budgetbuddy
```

### macOS

Install Python from python.org or Homebrew (`brew install python`), then in Terminal:

```
git clone https://github.com/mauriciosantoshoyos-hub/budget_buddy.git
cd budget_buddy
python3 -m venv .venv
.venv/bin/pip install PySide6
.venv/bin/python -m budgetbuddy
```

### Windows

Install Python from python.org (tick "Add python.exe to PATH") and Git, then in PowerShell:

```
git clone https://github.com/mauriciosantoshoyos-hub/budget_buddy.git
cd budget_buddy
py -m venv .venv
.venv\Scripts\pip install PySide6
.venv\Scripts\python -m budgetbuddy
```

To start it again later, run the last line from the `budget_buddy` folder. To try the app on made-up data, point the XDG variables at a scratch folder and run `python3 scripts/sample_data.py` first.

## Tests

```
python3 -m unittest discover -s tests
```

Window tests run offscreen (`QT_QPA_PLATFORM=offscreen`, set by the tests) and are skipped without PySide6. To run them on a real X server: `QT_QPA_PLATFORM=xcb xvfb-run -a python3 -m unittest discover -s tests`. Type checks: `mypy --strict budgetbuddy/ui`; lint: `ruff check budgetbuddy tests scripts`. GitHub Actions runs all three on Linux and Windows on every push; macOS is not tested there (`.github/workflows/tests.yml`).

`python3 scripts/screenshots.py OUT_DIR [--dark] [--size N]` renders every screen with sample data (this is how `docs/screenshot-month.png` is made, with `--only month`).

## Data

| File | Linux | macOS | Windows |
| --- | --- | --- | --- |
| Database, backups `.bak.1`–`.3`, lock | `~/.local/share/budgetbuddy/` | `~/Library/Application Support/BudgetBuddy/` | `%APPDATA%\BudgetBuddy\` |
| Prefs (theme, text size, grouping, open groups and sections, last month, horizon) | `~/.config/budgetbuddy/prefs.json` | `~/Library/Application Support/BudgetBuddy/prefs.json` | `%APPDATA%\BudgetBuddy\prefs.json` |
| Log | `~/.local/state/budgetbuddy/budgetbuddy.log` | `~/Library/Logs/BudgetBuddy/budgetbuddy.log` | `%LOCALAPPDATA%\BudgetBuddy\Logs\budgetbuddy.log` |

`$XDG_DATA_HOME`, `$XDG_CONFIG_HOME` and `$XDG_STATE_HOME` move these folders on any system when set.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
