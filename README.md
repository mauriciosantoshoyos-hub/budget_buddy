# BudgetBuddy

Desktop budgeting app (Python + tkinter). Data lives under XDG directories (`budgetbuddy`). The GnuCash book is never written.

## Run

From the repo root:

```
python3 -m budgetbuddy
```

First launch asks for a start month (`YYYY-MM`). There is no sample data.

## Tests

```
python3 -m unittest discover -s tests
```

GUI tests are skipped automatically when no display is available.

Guix environment (not used to run tests here): `guix shell -m manifest.scm -- python3 -m budgetbuddy`

## Verified in this tree

- SQLite schema (types, entities, amount history, rules, month entries, ignored, settings), first-run defaults, owner-only files
- XDG paths (`$XDG_DATA_HOME` / `$XDG_CONFIG_HOME` / `$XDG_STATE_HOME` / `budgetbuddy`)
- Single-instance lock (`BudgetBuddy is already open`)
- Prefs (theme, text size, last viewed month, horizon, section state) with clamping
- Types and entity CRUD + amount history + validation
- Session undo stack (20 steps)
- JSON export/import validation (import refuses duplicate type names)
- Light/Dark palettes meeting the spec contrast pairs
- Main window: Month / Projections / Settings tabs, A−/A+, Light/Dark, shortcuts list, Types / JSON / Restore backup
- Month tab: dropdown and ‹/›, section tree, totals (Income / Expenses / Paid / Due / Left over), Add/Edit/Delete/Deactivate, notes, Paid/Due toggle, card auto payment = charges, yearly items only in their month, forks
- Projections: daily simulation (income before bills, loan interest), checking and total-debt charts, overdraft warnings, payoff labels, horizon 3/6/12/24
- GnuCash: read-only SQLite books, Settings book path, `scripts/live_check.py` (default `References/2026_Ledger.gnucash` or `$BUDGETBUDDY_BOOK`)
- Audit: Run Audit on the Month tab (link-broken and missing findings when a book is set)

## Data

| File | Location |
| --- | --- |
| Database | `~/.local/share/budgetbuddy/budgetbuddy.db` |
| Backups | `budgetbuddy.db.bak.1`–`.3` |
| Lock | `budgetbuddy.lock` |
| Prefs | `~/.config/budgetbuddy/prefs.json` |
| Log | `~/.local/state/budgetbuddy/budgetbuddy.log` |
