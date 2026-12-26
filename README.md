# BudgetBuddy

BudgetBuddy is a desktop app for planning monthly bills and paying down debt. List your checking accounts, bills, credit cards, loans and paychecks once, and it shows each month at a glance: what's paid, what's still due, and what's left over. It projects your checking balance and debts months ahead, warns before checking dips below $0 or a card goes over its limit, and shows when each card or loan will be paid off.

If you keep your books in GnuCash, BudgetBuddy can read them (never write) to set itself up and to check that your plan matches what actually happened. It's for anyone who budgets month to month and wants something sturdier than a spreadsheet. Written in Python with tkinter; runs on Linux (and Guix).

![The Month tab with sample data: bills, cards, loans and paychecks for December, with Paid/Due status and the month's totals](docs/screenshot-month.png)

*Sample data only.* Data lives under XDG directories (`budgetbuddy`).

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

Guix: `./start.scm` (wraps `guix shell -m manifest.scm -- python3 -m budgetbuddy`). Not run in this environment (no Guix).

## Verified in this tree

- SQLite schema (types, entities, amount history, rules, month entries, ignored, settings), first-run defaults, owner-only files
- XDG paths (`$XDG_DATA_HOME` / `$XDG_CONFIG_HOME` / `$XDG_STATE_HOME` / `budgetbuddy`)
- Single-instance lock (`BudgetBuddy is already open`)
- Prefs (theme, text size, last viewed month, horizon, section state) with clamping; `light`/`dark` map to House Light/Dark
- Vendored `tkui` header, theme dropdown (House Light/Dark, Nord, Dusk, Solarized, High Contrast), A−/A+/Reset
- Types and entity CRUD + amount history + validation
- Session undo (`Ctrl+Z`, last 20 actions): Add/Edit/Delete/Deactivate/Fork/notes/Paid–Due, Types dialog, GnuCash import wizard, audit actions; JSON import and Restore backup clear it
- JSON export/import validation (import refuses duplicate type names, bad months, wrong Paid/Due for bills and card charges, bad references and ignored rows that don't fit their scope; entities may point at later ids)
- Main window: Month / Projections / Settings tabs, shortcuts list, Types / JSON / Restore backup
- Persistent scrollbars on the Month table, audit list, notes, wizard tables, warnings and shortcuts
- Month tab: dropdown and ‹/›, section tree, totals (Income / Expenses / Paid / Due / Left over), Add/Edit/Delete/Deactivate, notes, Paid/Due toggle, card auto payment = charges, yearly items only in their month, forks; a month with no items in range says where they start (or end) with a Go to button
- Month tab → Bi-weekly… (monthly income selected): from a first paycheck date, an amount per paycheck, days between paychecks (15 by default) and a final month, makes one open-ended income row per paycheck slot (`Paycheck`, `Paycheck 2`, `Paycheck 3`) starting in the first paycheck's month, then goes month by month to the final month moving each row to that month's day (a slot with no paycheck that month ends and starts again later); after the final month the rows carry on with its days; earlier months are kept, month notes carry over, existing `<name> 2` rows are reused; run it again to recalculate; one undo step
- Settings → Import budget spreadsheet…: reads a .ods with one sheet per month (January … December) and adds every bill, loan, card, card charge and paycheck with each month's amount, Paid/Due and confirmation notes; re-importing skips names that already exist; the year comes from the file name (e.g. `2026_budget.ods`), else BudgetBuddy asks for it; rows with a negative or too-large amount are listed and left out; it is all or nothing (a failure keeps none of it); if the month on screen is before the first imported month, the view moves there
- Settings → Reset all data…: backs up, then empties every item, amount, Paid/Due and note (Restore backup… undoes it)
- Month table: double-click a row opens the Edit dialog; F2 edits the Amount / Balance cell in place (Enter saves, Esc or clicking away cancels, bad input keeps the editor open with the reason); one undo step per change, nothing written when unchanged; card Amount shows the auto figure and blank resets to auto; past-month changes ask before rewriting history
- Tooltips on the Month table: notes (hover the Notes cell or select the row) and ⚠ same-name rows, naming the other item shown that month; a same-name save warns
- Projections: daily simulation (income before bills, loan and card interest, card payment cap, account start/end), Projection start picker that resets with the selected month, horizon 3/6/12/24; daily checking and total-debt charts each with their own axis and a $0 line; grouped below-$0 / over-limit warnings; summary line (income, out, interest, checking and debt start → end, lowest checking); By month table (income, bills, debt paid, net, charged to cards, interest, lowest and month-end checking, debt; red when checking dips below $0); payoff table with start (entered), current (at the projection start) and end-of-horizon balances, first payment (* when it changes later) and average really paid, months left, interest this month and total interest to payoff
- What-if: scratch edits of amounts and balances with live solid-vs-dashed comparison against the baseline; invalid input refused; Apply saves in one transaction as one undo step and clears a payoff target the new balance date passes
- Balances carry forward: checking, loan and card balances start from the entered balance in its "as of" month and apply every income, bill, card charge, payment and interest month by month; the Month tab's checking row (and loan balances) show the carried figure ("carried from YYYY-MM"), Projections and What-if start from it, and F2 on a checking row in any month enters the real balance and carries forward from there
- Month totals line: Checking (start of month), Income, Expenses, Paid, Due, Left over (Income − Expenses), End checking (Checking + Left over, which equals the next month's Checking); a card or loan payment bigger than what it owes that month counts as what it owes, as Projections pays it (Detail: "owes $X of $Y" / "last payment $X"); a loan still at a $0 balance keeps its payment (balance not entered yet)
- Start-up: missing database offers the newest good backup (validated, restored via SQLite backup); declining or newer-version-only backups create a fresh database
- Start-up: a database that fails its integrity check (or isn't a BudgetBuddy database) is never rotated; the app offers to restore the newest good backup over it, else shows the message and exits without writing; an empty (0-byte) file counts as missing
- Text size 8–32 pt with A−/A+ disabled at the bounds; loan helper floor/finish-by each shown only when their own fields are valid, floor warn color when the payment is at or below it
- GnuCash: read-only SQLite books (XML / non-SQLite / non-GnuCash files rejected with a message), scheduled-transaction templates ignored, Settings book path with Browse…, Change start month, `scripts/live_check.py`
- Import from GnuCash wizard: step 1 accounts with their day-1 balance (only accounts in the book's currency) (unused accounts marked and skipped by Select all; accounts with transactions on day 1 — e.g. opening balances — flagged, since §6.0 leaves them out), then APR / due day / Pay from for cards and loans (a card pre-filled from its last payment in the book, a loan from its monthly recurring payment; a loan with none found must have one typed), step 2 recurring items from the past 12–25 months (median amount, even counts round the middle pair half up; a row whose bank/card account isn't imported needs a Pay from / Deposit to pick; the match rule leaves out reference numbers); book dates read as local dates
- Audit: Run Audit shows a findings panel under the Month table — Book error (a GnuCash entry with no amount or an unreadable date, listed first, not ignorable), Untracked, Missing, Amount drift, Balance drift, Stale, Link broken — with Add as entity, Update amount, Sync balance, Ignore/Unignore (spec scopes), Show ignored; findings clear on month change and go out of date after edits
- `ruff check budgetbuddy tests` is clean
- Settings tab: audit match window, tolerance (% and $), stale months; validated, saved on Enter / focus-out

## Data

| File | Location |
| --- | --- |
| Database | `~/.local/share/budgetbuddy/budgetbuddy.db` |
| Backups | `budgetbuddy.db.bak.1`–`.3` |
| Lock | `budgetbuddy.lock` |
| Prefs | `~/.config/budgetbuddy/prefs.json` |
| Log | `~/.local/state/budgetbuddy/budgetbuddy.log` |

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
