# **Budget App — Spec (v4.1)**

# **1\. Goal**

A simple desktop budgeting app (Python \+ PySide6 / Qt 6) that replaces the monthly bills spreadsheet. It holds a small set of **entities** (accounts, debts, expenses, income), projects balances forward, and audits them against the GnuCash book so nothing real goes untracked.

Guiding rule: **simplicity**. One window (tabs), one database (plus its rotating backups), one small prefs file, a lock file and a log (§8), no server.

## **1.1 No dependence on today's date**

The app never looks at the clock to decide anything. A month is a static thing: what it shows changes only when the user adds or edits something. Same data in → same screen and same projection out, any day you open it.

## **1.2 Glossary**

These words mean exactly this everywhere: spec, code (class, column and function names), UI labels and tests. If a new idea needs a word, add it here first.

| Term | Meaning |
| :---- | :---- |
| **Book** | The user's GnuCash file (SQLite). Read-only. |
| **Entity** | One thing the app tracks: an account, a debt, an expense or an income. |
| **Kind** | Fixed behavior class of an entity: `checking`, `loan`, `card`, `expense`, `income` (§4.0). Code-defined. |
| **Type** | User-editable label on a kind, e.g. "Monthly Expense", "HELOC". Expense and income types carry the frequency. |
| **Frequency** | `monthly` or `yearly`; belongs to the type. |
| **Account** | An entity of kind `checking`, `loan` or `card` (has a balance). Never a GnuCash account. |
| **Book split** | One line of a GnuCash transaction (`splits` table): an amount in one book account. Matching works on book splits. |
| **Used book split** | A book split that forms an entity's matched amount; used at most once (§6.1). |
| **Book account** | An account in the book (GnuCash), linked from an entity by `gnucash_account`. |
| **GnuCash type** | A book account's type in the book: BANK, CREDIT, LIABILITY, INCOME, EXPENSE (others, e.g. ASSET, CASH, are not used). Never an entity type. |
| **Book account picker** | The Edit dialog's control for `gnucash_account`: eligible book accounts by full path, plus "None" (§5.2). |
| **Debt payment** | A book transaction with a book split that reduces what's owed in a CREDIT or LIABILITY book account and a book split in a BANK book account; other book splits (e.g. interest) allowed (§6.1). |
| **Debt** | An entity of kind `loan` or `card`. |
| **Bill** | Something paid from checking: a checking-paid expense, a loan payment or a card payment. Only bills have a status. |
| **Card charge** | An expense whose `pay_from` is a card (never "auto-charge"). Shown under "Charged to Cards"; not a bill; its Status cell shows **On card**. |
| **On card** | Status text of a card charge (not toggleable). |
| **Month** | A calendar month (`YYYY-MM`). The unit the app works in; never derived from the clock. |
| **Selected month** | The month chosen on the Month tab. |
| **Start month / End month** | First and last month an entity is in range. No end month \= forever. |
| **In range** | A month from the entity's start month through its end month. |
| **Shown** | In range, and either monthly (checking, loans and cards count as monthly) or yearly in its due month / deposit month. The Month tab lists only shown entities. |
| **Deactivate** | Set an entity's end month. |
| **Reactivate** | Clear an entity's end month, or move it later (Edit dialog). |
| **Fork** | For an expense or income only: end it before the selected month and start a copy with the edited field from the selected month on (§4.0c). |
| **Amount** | An expense's or income's money value, or a debt's payment. Has history. |
| **Amount in effect** | The `amount_history` row with the latest `effective_month` ≤ the month in question. For a card on Auto it is that month's card charges. |
| **Auto** | A card payment equal to that month's card charges (`amount = NULL`). |
| **Auto amount** | A card's card charges for a month (what its payment would be on Auto), whether or not the card is on Auto. |
| **Override** | A card payment the user set by hand; shown as "\$X (edited)" (§4.1). |
| **Reset to auto** | Write an auto (`NULL`) payment row for a card at the selected month (§4.1). |
| **Balance** | What an account holds (checking) or owes (debt). Positive \= owed for debts; a negative debt balance is a credit (e.g. a refund on a card). |
| **Carried balance** | A card's balance at the end of its previous due day (after its payment, if any), before this month's card charges. Interest is charged on it. |
| **Balance as of** | The month whose day 1 (before any day-1 transactions) the balance belongs to. Used by the audit, Payment to finish by and the carry-forward (§7a): later months start from this balance. |
| **Status** | A bill's per-month state: **Paid** or **Due**. Set by hand only. |
| **Expenses** (total) | Sum of bills for the month \= checking outflows. Excludes card charges and \$0 bills. |
| **Income / Paid / Due** (totals) | Income: sum of amounts in effect of shown income. Paid / Due: sum of amounts in effect of bills with that status, excluding \$0 bills. |
| **Spent from Checking** | Month tab section of expenses paid from checking. Its subtotal is only part of Expenses (total), which also counts loan and card payments. |
| **—** | Status text of a bill whose amount in effect is \$0: not toggleable, not counted (§5.3). |
| **Left over** | Income − Expenses for the month. |
| **Month tab** | The tab showing the selected month's entities, totals and audit panel. |
| **Section** | A fixed top-level row group in the Month table when grouped by Section (§5.1). |
| **Month table** | The Month tab's one tree table: account groups or sections, with their entities as children (§5.1). |
| **Grouping** | How the Month table groups its rows: **Group by Account** (the default) or **Group by Section**; switched with the `Account` · `Section` toggle and remembered in prefs (§5.1). |
| **Account group** | In Group by Account, one top-level row per account money moves in or out of: the account's own row (checking only), every row paid from it (Pay from) and every income deposited to it (Deposit to). Rows with no known account go in **No account**, last (§5.1). |
| **Money in / Money out** | An account group's income deposited to the account / bills and card charges paid from it this month (\$0 rows add nothing). The group row's Amount is Money in − Money out. |
| **Type column** | Month table column showing each entity's type name (e.g. "Monthly Expense", "Credit Card") as a **Type chip** colored by kind. |
| **Type filter** | The Month tab's `All types` dropdown: shows only rows of one type, in either grouping. Not remembered. |
| **Button tone** | The color of a button by what it does (§5.1a): primary (filled accent: add, save, go on), edit (blue: change the selected item), tool (teal: check or bring in data), danger (red: delete, remove, reset) or plain. |
| **Stat card** | A small card showing one total in large type (Month tab: Checking, Income, Expenses, Left over, End checking, Paid / Due; Projections tab: horizon totals). |
| **Status chip** | The rounded label drawn in a bill's Status cell: **Paid** (green), **Due** (amber), **On card** (grey), or plain `—` (§5.3). |
| **Light / Dark** | The two themes (§5.1a). Each is one palette of semantic colors. |
| **Header** | The bar across the top of the window: logo, the tab buttons, `Light` · `Dark`, `A−` · `A` · `A+` and the text size (§5.1). |
| **This-month note / Always note** | Per-month note on an entity / note shown in every month. |
| **Projection** | Day-by-day simulation from a projection start over a horizon. Pure function; no clock. |
| **Projection start** | The first month a projection simulates (chosen on the Projections tab). Not an entity's start month. |
| **Horizon** | Projection length N \= 3, 6, 12 or 24 months: the projection start and the N−1 following months. |
| **Payoff run** | The projection simulation continued over 360 months: the projection start and the 359 following months (§7). |
| **Payoff** | What the payoff run (§7) shows for each debt in range in the horizon: "Paid off", "Paid in full", the month it first ends a due day at ≤ \$0 (for a card entered at ≤ \$0: after a due day that ended \> \$0), "Ended ", "Never (payment ≤ interest)" or "\> 30 years". |
| **Avg. paid** | Payoff list column: the average payment really made per due day until payoff (§7). |
| **Start / Current / End balance** | Payoff list columns for each debt: its balance as entered (on day 1 of its `balance_as_of` month) / carried forward to day 1 of the projection start (§7a) / at the end of the horizon's last day (§7). |
| **Paid in full** | Payoff text for a card whose entered balance is ≤ \$0 and that ends every due day of the payoff run at ≤ \$0 (up to its end month, if set within the run). |
| **Warning** | A projection warning (§7): **ended account**, **below \$0**, **override below auto** or **over limit**. |
| **Baseline / What-if** | Projection from saved data / from the What-if scratch copy. |
| **Scratch copy** | The What-if dialog's in-memory copy of the data; nothing is saved until Apply. |
| **First simulated month** | A card's first month in a projection: the projection start, or the card's start month if later (§7). |
| **Payment cap** | On a due day a debt's payment is `max(0, min(payment, balance))`, the balance already including that day's interest (§7). |
| **Interest-only floor** | `balance × (APR / 100) / 12` (APR stored as a percent); a loan payment at or below it, if never raised, never pays off (§4.2). |
| **Target month** | Month a loan should be paid off by; drives Payment to finish by. |
| **Payment to finish by** | Loan Edit-dialog helper giving the smallest payment that reaches ≤ \$0 by the target month (§4.2). |
| **Audit** | Comparison of the selected month's entities against the book. |
| **Finding** | One audit result. Its **finding type** is **Book error**, **Untracked**, **Missing**, **Amount drift**, **Balance drift**, **Stale** or **Link broken** (never called "kind"). |
| **Book error** | Finding for a book transaction the app can't read: a split with no amount (or one that can't be read) or a date that can't be read (§6.4). Never ignored. |
| **Link broken** | Finding for an entity whose `gnucash_account` is not in the book or is not eligible (§5.2); it replaces that entity's other findings (§6.4). |
| **Match** | A book split tied to an entity (never a checking) by book account and/or match rule within the match window, in the entity's direction (§6.1). Tolerance is applied after matching (Amount drift). |
| **Stale-match** | A book transaction meeting the book account / rule (and debt-payment) conditions of §6.1, ignoring match window and tolerance (§6.4). |
| **Due date / Expected occurrence** | An entity's date in a month where it is shown: its due day (or deposit day) in that month, clamped (§4.0a). |
| **Linked** | An entity with a `gnucash_account` or a match rule. Only linked entities are audited. |
| **Linked to**  | An entity whose `gnucash_account` is that book account. A rule-only entity is linked but linked to no book account. |
| **Dependent** | An entity whose `pay_from` / `deposit_to` is the given account. |
| **Candidate** | A recurring group offered in wizard step 2 (§6.2). |
| **Match rule** | At most one per entity: `description_contains` plus optional tolerance override. |
| **Match window** | ± days around the due date a match may fall in (may cross months). |
| **Tolerance** | Allowed amount difference: `max((pct / 100) × amount, abs)` (pct stored as a percent), where amount \= the entity's amount in effect (the group median in detection). Drift only when the difference is greater than the tolerance. |
| **Ignore / Unignore** | Hide a finding for its scope (§6.4) / bring it back. |
| **Show ignored** | Audit panel toggle that also lists ignored findings, so they can be unignored. |
| **Sync balance / Update amount / Add as entity** | Audit actions (§6.4): set an account's balance from the book / write the matched amount as the amount / create a linked entity from an Untracked group. |
| **Month entry** | Per-entity, per-month row holding status and this-month note (`month_entries`). |
| **Description** | A book transaction's description text (the payee). Match rules test it. |
| **Counter book account** | The book account of a book transaction's split in an INCOME or EXPENSE book account (the one with the largest absolute amount if several; ties: lower split GUID, §6.1). |
| **Source book account** | The book account of a book transaction's split with the largest absolute amount among its BANK, CREDIT or LIABILITY book accounts (ties: lower split GUID, §6.1). A transaction with no such split has none. |
| **Recurring group** | Book transactions the detector (§6.2) groups as one repeating item. |
| **Detection window** | The months recurring detection (§6.2) reads, ending with the selected month: 12 months for the monthly test, 25 months for the yearly test. |
| **Description key** | A description trimmed, casefolded (`str.casefold`), every run of 4 or more digits (reference / ID numbers) replaced by `#`, and inner whitespace collapsed to one space, e.g. "ACH COMCAST 88812345" → "ach comcast #" (§6.2). |
| **Stable text** | The match rule text the wizard gives a description group: the longest stretch of the most recent member's trimmed description between runs of 4 or more digits, trimmed (the first if several are as long); none if only digits are left (§6.2). |
| **Description group / Book-account group** | A group of book transactions with the same non-empty description key / a fallback group with the same counter book account (for step-1 loan detection: the same book account of the member's BANK book split) (§6.2). |
| **Member / Most recent member** | One book transaction in a group (after the tolerance filter, a kept one only) / the member with the latest `post_date`, then the later `enter_date`, then the higher transaction GUID (§6.2). |
| **Stale window** | The months the Stale check reads, ending with the selected month: `stale_months` months for a monthly entity, 13 months for a yearly one (§6.4). |
| **Wizard** | The Import from GnuCash dialog (§6.2). |
| **Past-months question** | The "Everywhere / From  on" prompt (§4.0c). |
| **Detail** | Month tab column for per-kind info (§5.1). |
| **Due day** | The day an expense, loan or card payment falls; interest posts that day (§7). |
| **Due month** | The month (1–12) a yearly expense falls (`due_month`). |
| **Deposit day / Deposit month** | The day an income is deposited (`deposit_day`) / the month (1–12) a yearly income is deposited (`deposit_month`). |
| **Backup** | One of up to three rotating copies of the database, made at start, before JSON import and before Restore backup (not before a wizard import) (§8). |
| **Good backup** | A backup that passes `quick_check`. |
| **Prefs** | UI preferences in `prefs.json` (text size, theme, grouping, open sections and account groups, last month, projection horizon). |
| **Settings** | App settings in the database (book path, match window, tolerance, stale months). Never the tab. |
| **Settings tab** | The third tab (§5.1), where Settings are edited. |

# **2\. Non-goals**

* Not a ledger. GnuCash stays the source of truth for transactions.  
* Never writes to the GnuCash book (read-only).  
* No multi-user, no sync, no web UI, no bank connections.

# **3\. Platform**

* Python 3 standard library plus **PySide6** (Qt 6, LGPL, used as shared libraries) for the window. The calculation core (§9) imports no Qt.  
* Charts are drawn with `QPainter` (no matplotlib, no QtCharts): simple lines with a soft fill, so the theme palette and text size apply directly.  
* Runs on Linux (built for Guix on X11, the Qt `xcb` platform; any window manager, e.g. i3), macOS and Windows, with the same window, Fusion style and palettes on each. Launch: `python3 -m budgetbuddy`. Nothing in the app is specific to one system except where its files live (§8) and the single-instance lock.  
* **macOS and Windows:** Python 3.12 or newer and `pip install PySide6`. A GitHub Actions workflow (`.github/workflows/tests.yml`) runs lint, the type check and every test, window tests included (offscreen), on Linux and Windows on each push. macOS is not run there (GitHub rarely had a Mac machine free), so macOS is untested.  
* **Guix:** `manifest.scm` lists `python`, `python-pyside-6` and `xvfb-run`; `start.scm` pulls the repo, builds that environment with `guix shell -m manifest.scm` and starts the app (§9).  
* Tests use stdlib `unittest` (no pytest). Window tests use Qt's `QtTest` and run offscreen (`QT_QPA_PLATFORM=offscreen`) or on a real X server under `xvfb-run`; they are skipped when PySide6 is missing.

# **4\. Entities**

## **4.0 Kinds and types**

Behavior comes from a fixed set of **kinds**. Each kind has a fixed set of fields and rules:

| Kind | Fields | Rules |
| :---- | :---- | :---- |
| `checking` | `balance`, `balance_as_of` | Can be `pay_from` and `deposit_to`. No match rule. |
| `loan` | `balance`, `balance_as_of`, `apr`, `payment`, `due_day`, `pay_from`, `target_month` (optional, §4.2) | Fixed payment from checking. |
| `card` | `balance`, `balance_as_of`, `apr`, `limit` (optional), `payment` (§4.1), `due_day`, `pay_from` | Revolving: can be `pay_from` for expenses; auto payment \= card charges; projection warns over `limit` only when a limit is set (\> \$0). |
| `expense` | `amount`, `due_day`, `due_month` (yearly), `pay_from`, `category` | Debits its `pay_from`. |
| `income` | `amount`, `deposit_day`, `deposit_month` (yearly), `deposit_to` | Credits its `deposit_to`. |

`balance_as_of` is a month: the entered `balance` is the account's balance on day 1 of that month. The balance carries forward from there (§7a); the audit uses it (§6.4).

Frequency (monthly or yearly) belongs to the **type**, not the entity: a "Monthly Expense" is monthly, a "Yearly Expense" is yearly.

Types are user-editable labels on top of a kind, e.g. "HELOC" → `card`, "Car Loan" → `loan`. A type is `name` \+ `kind` (+ `frequency` for expense/income). The seven defaults:

| Type | Kind | Frequency |
| :---- | :---- | :---- |
| Checking Account | checking | — |
| Loan | loan | — |
| Credit Card | card | — |
| Monthly Expense | expense | monthly |
| Yearly Expense | expense | yearly |
| Monthly Income | income | monthly |
| Yearly Income | income | yearly |

The Types dialog adds, renames or removes types. Type names are trimmed, non-empty and unique (case-insensitive; §4.0d); expense and income types need a frequency. Checking, loan and card types have no frequency (NULL); a frequency on them is refused. Once any entity uses a type, its `kind` and `frequency` are locked and it can't be removed (it can still be renamed). The last type of a kind (and, for expense/income, of a frequency) can't be removed or have its kind or frequency changed. Adding a new kind is a code change.

An entity's type can be changed only to another type of the **same kind**. Changing to a yearly type requires a due month (expense) or deposit month (income); changing to a monthly type clears it. For expenses and income, a type change that switches monthly ↔ yearly asks the past-months question (§4.0c); any other type change applies everywhere.

pay\_from / deposit\_to reference by kind, not type name:

* `pay_from` for loans and cards → any `checking` entity.  
* `pay_from` for expenses → any `checking` or `card` entity.  
* `deposit_to` → any `checking` entity.

All entities share: id, name, type, notes, start\_month, end\_month (optional), gnucash\_account (optional GUID of a **book account** — the one canonical place for it, used for both balance sync and audit matching; set in the wizard, by Add as entity or with the Edit dialog's Book account picker, §5.2), match rule (§6.3; not for checking).

**Delete & deactivate**

* **Delete** removes the entity from **all** months, past included (for mistakes). Its confirmation says: "Removes it from every month. To stop it from now on, use Deactivate." Undoable (§5.2).  
* A `checking` or `card` entity can't be deleted while it has dependents. The dialog lists the dependents and offers to deactivate instead.  
* An entity is **in range** from `start_month` through `end_month` (no `end_month` \= forever), and the Month tab lists it in months where it is **shown** (§1.2). `start_month` defaults to the selected month when it is added.  
* **Deactivate** \= set `end_month` (defaults to the selected month). Months up to it keep showing the entity and its Paid/Due history; later months leave it out. Projections past it leave out an ended expense or income; an ended account is left out of the charts (including the total-debt line) but still simulated (§7). The Edit dialog can later change or clear `end_month` (reactivate); one undo step.  
* Deactivating a `checking` or `card` that has dependents running past its `end_month` shows a warning listing them, so they can be reassigned or deactivated too. An `end_month` earlier than the `start_month` of a dependent is refused (§4.0d).

## **4.0a Dates**

Every entity except checking has exactly **one** date (one day per month, or one month \+ day per year); checking has none. Something that happens twice a month is two entities, e.g. "Paycheck (11th)" and "Paycheck (25th)". Bi-weekly paychecks (§5.2b) are built the same way: one entity per paycheck slot of the month.

A day of 29–31 is clamped to the last day of shorter months: `min(day, last_day_of_month)`. The clamped day is used everywhere: Month tab order, projections and audit due dates.

## **4.0b Notes**

* An expense paid by a card (e.g. a streaming service → Visa CC) adds to that card's balance; it does not hit checking directly. This replaces the "CC Auto Payments" table.  
* **Month totals count checking outflows only:** expenses paid from checking \+ loan payments \+ card payments. Card charges are shown in their own section (with its own subtotal) but are **not** added to Expenses, Paid, Due or Left over — they are already inside the card payment.  
* Categories: free text with autocomplete from existing values.  
* Money stored as integer cents. Any computed amount (interest, tolerance, helper payments) is rounded once to the cent, half up (`Decimal` with `ROUND_HALF_UP`; never Python's `round()`, which rounds half to even), except where a rule says "rounded up" (§4.2).  
* Irregular spending (groceries, gas, Amazon) is entered by hand as a monthly expense, e.g. "Groceries \$600".

## **4.0c Amount history (past months keep their amounts)**

* An expense's or income's `amount`, and a loan's or card's `payment`, live in one table: `amount_history (entity_id, effective_month, amount)`.  
* The row with the latest `effective_month` ≤ the month in question is in effect. Adding an expense, income, loan or card writes its first row at `start_month`.  
* Editing an amount (inline or in the Edit dialog) writes a row for the **selected month** (replacing any row for that month; at most one row per entity and month). Earlier months keep their old amount; later months use the new one until a later row. An amount edit (inline, Edit dialog or What-if Apply) writes an `amount_history` row only for a value that differs from the one in effect at the month the row would take effect (a blank card payment on Auto \= unchanged, §4.1). For a card, the comparison is between stored values: a typed amount on a card on Auto (stored `NULL`) always differs and writes an override row, even if it equals the auto amount; only a blank entry on Auto is unchanged. First rows and a fork's copied rows are always written.  
* Only amounts have history. Other fields (name, due day / deposit day, pay from, category, APR, limit, balance, type) are single values.  
* **Editing a field that shapes past months** asks **Everywhere** or **From  on** (for both inline edits and the Edit dialog), only for **expenses and income** that are already in range before the selected month, and only for:  
  * an expense's `pay_from` changing to a card, from a card, or between two cards (moves it between sections or changes past card auto payments);  
  * a due day, deposit day, due month or deposit month change (past audits use it);  
  * a type change that switches monthly ↔ yearly.


  "In range before the selected month" uses the stored (pre-save) `start_month`. If th

e same save moves `start_month` to the selected month or later, or sets `end_month` before the selected month, nothing forks (the question isn't asked) and every change applies everywhere. Cancelling the past-months question (`Cancel` / `Escape`) aborts the save and changes nothing.

Everything else applies everywhere without asking: name, notes, category, match rules, gnucash\_account, pay\_from checking → checking, `deposit_to`, and every field of accounts (checking, cards, loans never fork). Note: changing a debt's due day applies to every month, so re-auditing an old month may show a "Missing" for it; Ignore handles that.

* *Everywhere*: edit in place.  
* *From  on* (a **fork**), one undo step:  
  * the old entity's `end_month` \= the month before the selected month;  
  * a copy starts at the selected month with every field of the old entity (including its original `end_month`, notes, match rule and `gnucash_account`), except the edited fields, which take their new values;  
  * every non-forking field changed in the same save (name, notes, category, match rule, `gnucash_account`, `deposit_to`, `pay_from` checking → checking) applies to both the old entity and the copy; a `start_month` change applies to the old entity and an `end_month` change to the copy (an `end_month` before the selected month means no fork, see above);  
  * amounts: the copy gets an `amount_history` row at the selected month (the amount in effect there; an existing row at that month moves instead of being copied), and every later row moves to the copy; an amount edited in the same save becomes the copy's row at the selected month, and the old entity keeps its earlier rows;  
  * month entries (status, this-month note) from the selected month on move to the copy; Missing, Amount drift and Stale ignores (§6.4) with month ≥ the selected month move to the copy, and earlier ones stay with the old entity; a Link broken ignore stays with the old entity and is also copied to the copy;  
  * past months, totals and card auto payments stay as they were.  
* **Bill status follows `pay_from`:** when an expense becomes a card charge (its `pay_from` changes from checking to a card), `paid` is set to NULL in its affected month entries (all of them when edited in place; those moved to the copy in a fork); when it becomes a bill, NULL becomes 0 (Due). Undo restores the old values.  
* If two entities with the same name (trimmed, compared case-insensitively with `str.casefold`) are both **shown** in at least one common month (e.g. a copy's start month moved back over the old one), a warning is shown when the change that creates the overlap is saved, and both rows get a `⚠` mark in the Name column (with a tooltip naming the overlap) in those overlapping months; it doesn't block.  
* The Month tab, projections and the audit all read the amount in effect for the month they're looking at.  
* If `start_month` is moved earlier than the earliest `amount_history` row, that row's `effective_month` moves back to the new `start_month`, so every month the entity is in range has an amount. When the same Edit-dialog save both moves `start_month` earlier and edits the amount, the earliest row's `effective_month` moves back to the new `start_month` **first**, and then the amount edit is written at the selected month.

## **4.0d Validation**

Checked when saving (inline or dialog); a bad value is refused with a short message and nothing is saved.

* Name: entity and type names are trimmed of leading/trailing whitespace before saving and must be non-empty after trimming. Uniqueness and the same-name overlap check (§4.0c) use the trimmed name, compared case-insensitively (`str.casefold`).  
* Money input: optional `$` and thousands commas, at most 2 decimals (more is refused); a leading `-` only where a negative value is allowed. Money values are at most \$999,999,999.99 in magnitude; larger values are refused.  
* Amounts / payments: ≥ \$0, in cents. Blank only for a card payment (= auto, §4.1).  
* Balances: any sign. Checking may be negative (overdraft); a debt may be negative (credit).  
* APR: 0–100 %, at most 3 decimals, stored as a `Decimal` string. APR and tolerance pct are stored as percents (e.g. `5.25`, `10`); formulas divide them by 100\. Limit: blank or \> \$0.  
* Due day / deposit day: 1–31 (clamped per §4.0a). Due month / deposit month: 1–12.  
* Months (`start_month`, `end_month`, `balance_as_of`, `target_month`): `YYYY-MM`, year 1900–2999, month 01–12. The same bounds apply to the first-run month dialog and the projection start picker; the month dropdowns omit months outside them, `‹` / `›` disable at the bounds, and `Alt+←` / `Alt+→` do nothing there (§5.1b).  
* `start_month` ≤ `end_month` (when set). `target_month` ≥ `balance_as_of`.  
* `pay_from` / `deposit_to`: an entity of an allowed kind (§4.0) that is in range in the entity's `start_month`. For a fork (§4.0c) it is checked for the copy at its start month (the selected month) and for the old entity at its (possibly new) `start_month`; either failure refuses the save. For Everywhere, it is checked at the entity's `start_month`. When a save asks the past-months question, the question is asked first, then the save is validated.  
* Changing a checking or card's `start_month` is refused if a dependent starts earlier; the message lists the dependents.  
* Setting a checking or card's `end_month` earlier than the `start_month` of a dependent is refused; the message lists the dependents.  
* Checking entities can't have a match rule.  
* No two accounts (checking, loan, card) may have the same `gnucash_account`.  
* **Required fields:** every entity: name, type, `start_month`. Accounts: balance, `balance_as_of`. Loan: APR, due day, pay from, payment. Card: APR, due day, pay from (payment may be blank \= auto). Expense: amount, due day, pay from. Income: amount, deposit day, deposit to. Yearly expense: due month; yearly income: deposit month. Optional: category, limit, `target_month`, `end_month`, notes, `gnucash_account`, match rule.  
* **Settings:** match window integer 0–31 days (default 5); stale months integer 1–24 (default 3); tolerance pct 0–100, at most 2 decimals (stored as a percent in a `Decimal` string, like APR, default 10); tolerance abs: money ≥ \$0 (default \$5). A match rule's tolerance override follows the same limits; a part left blank \= `NULL` (Settings default). A match rule's `description_contains` is stored trimmed; matching tests whether the casefolded rule text is a substring of the casefolded (untrimmed) description (§6.1). It is non-empty after trimming, except that it may be blank (= no description test) when the rule sets a tolerance override and the entity has a `gnucash_account`. Clearing `gnucash_account` (Book account picker "None") while the entity's rule, after the save, has blank `description_contains` is refused with "Set match text or remove the tolerance override first". Saving the rule with blank text and both override parts blank removes the rule (deletes its `rules` row). Settings save on `Enter` or when the field loses focus, after validation.

## **4.1 Credit card payment**

* **Default (auto):** payment \= sum of that month's expenses whose `pay_from` is the card.  
* **Manual override:** editing the payment for a month sets it for that month **and all later months** until edited again.  
* Stored in `amount_history` (§4.0c) like every other amount, with one addition: `amount = NULL` means auto. A new card's first row is the payment entered in the Edit dialog, or NULL (auto) when left blank; the wizard always uses NULL.  
* **Reset to auto** — a button in the card's Edit dialog, or clearing the card's Amount / Balance cell inline — writes a row `(card, selected month, NULL)` (replacing any row for that month). In the Edit dialog, `Reset to auto` clears the payment field; the `NULL` row is written on Save, in the same undo step as the rest of the save. The button is disabled when the card is already on Auto at the selected month. Clearing a card's payment in What-if means auto too, at the month the What-if edit takes effect (§7). Clearing the Amount of any non-card entity is rejected (amounts are required). Earlier overrides stay in their months; later ones stay too, so a later override still wins from its own month on.  
* The Month tab's auto amount is the month's card charges; it doesn't subtract a credit balance. A card or loan payment greater than what the account owes on its due day (carried-forward balance incl. interest and charges, §7a) counts on the Month tab as what it owes, as Projections pays it (payment cap, §7): Detail adds " · owes \$X of \$Y" (card) or " · last payment \$X" (loan). A loan still at a \$0 entered balance keeps its payment (balance not entered yet, e.g. after a spreadsheet import).  
* On the Month tab an overridden card payment shows as "\$X (edited)" in Amount / Balance; Detail always shows the auto amount as "auto \$Y".  
* For a card on Auto, the Edit dialog payment field, the inline editor and the What-if row start blank, with the auto amount shown as a hint. Saving them still blank writes nothing (§4.0c). For a card with an override, they start with the override, and clearing it means auto (see Reset to auto above).  
* Projection warning when, in a month within the horizon, a card's auto amount is greater than its override (e.g. a yearly expense lands on it). Not checked after the card's `end_month`.

## **4.2 Loan payment helpers**

Shown in the loan's Edit dialog, next to the payment field. Hints only; they never change the payment unless you press `Use this`.

* Helpers recompute from the dialog's current (unsaved) field values. `B` \= the balance field's current value.  
* Both helpers are hidden when `B` is ≤ \$0. Each helper is hidden while a field it uses is blank, can't be parsed, or fails its §4.0d rule (floor: balance, APR; Payment to finish by: balance, APR, as-of, target). A target before `balance_as_of` is the exception: the hint says why (below).  
* **Interest-only floor** \= `B × (APR / 100) / 12`. A payment at or below it, if never raised, never pays the loan off (payoff shows "Never (payment ≤ interest)" unless an earlier case of §7 applies). Shown in the palette's `warn` color when the value in the payment field is at or below it; with a blank or unparseable payment field, in the normal text color.  
* **Payment to finish by** a target month (optional field `target_month`, saved on the loan):  
  * `n` \= months from `balance_as_of` to `target_month` **inclusive** (`months_between + 1`; same month \= 1 payment), since the as-of month has a payment too. `r` \= (APR / 100\) / 12\. No clock.  
  * starting guess \= `B × r / (1 − (1 + r)^−n)` (if APR is 0, `B / n`), rounded up to the cent. The helper's payment is the **smallest whole-cent payment** for which the projection's own monthly loan loop (interest rounded half up, then the payment cap, §7), starting from `B` in the `balance_as_of` month, reaches ≤ \$0 by `target_month`.  
  * If that payment exceeds the money limit (§4.0d), the hint says "not reachable by the target month" and `Use this` is disabled.  
  * `target_month` must be ≥ `balance_as_of`: while it isn't, the hint says why and `Use this` is disabled, and Save refuses it (§4.0d).  
  * `Use this` puts the result in the payment field (saved like any amount edit, §4.0c).  
  * The helper counts from `balance_as_of`; projections count from their projection start (§7). The projected payoff matches the helper's result (≤ \$0 on or before the target month) only when the projection start \= `balance_as_of` and the new payment is in effect from `balance_as_of` (selected month \= `balance_as_of`).  
  * In the Edit dialog, Save refuses a `target_month` earlier than `balance_as_of` (e.g. after a balance change pre-fills a later as-of month), and the dialog shows why.  
  * Only Sync balance and What-if Apply clear `target_month` automatically: if one moves `balance_as_of` past `target_month`, `target_month` is cleared in the same action and the user is told.

# **5\. UI**

## **5.1 Main window**

One window: a **header** (logo, the three tab buttons Month · Projections · Settings, then `Light` · `Dark` and `A−` · `A` · `A+` with the current text size) over the three tabs:

**Month**

* Month dropdown at the top; it opens on the last month you viewed (remembered in prefs), not on today's month. On first run (no saved month) a small dialog asks which month to start on and saves it: an empty `YYYY-MM` field (no clock), validated; `Cancel` exits the app. `‹` / `›` buttons beside the dropdown step one month back/forward; the dropdown lists 12 months either side of the selected month (no clock), within the §4.0d year bounds.  
* The selected month's name is the tab's title (e.g. "December 2026"). The title has a fixed width, that of the longest month name at the current text size, so `‹`, the dropdown and `›` stay put when the month changes.  
* At the right of the month bar: **Group by** `Account` · `Section` (a two-part switch, remembered in prefs; default Account) and the **Type filter** (`All types`, then the types the month's rows use, sorted case-insensitively). Picking a type shows only its rows; groups and sections left empty are hidden, and group and section totals count only the rows shown. When the month has no row of the picked type, the filter goes back to All types.  
* Totals, as **stat cards**: **Checking** (carried-forward checking balance on day 1, §7a), **Income**, **Expenses**, **Left over** (= Income − Expenses; green when ≥ \$0, red below), **End checking** (= Checking \+ Left over; equals the next month's Checking when every payment is within what's owed), and **Paid / Due**: the share of Expenses marked Paid as a percentage and a bar, with the Paid and Due amounts under it. Expenses \= checking outflows only (§4.0b). Hovering a card explains its figure.  
* **One month table** holds the whole month. Grouped by **Account** (the default), each account group is a top-level row with its entities as children (see Group by Account below). Grouped by **Section**, fixed sections are top-level rows; entities are their children:  
  1. Checking  
  2. Spent from Checking  
  3. Credit Cards  
  4. Loans  
  5. Charged to Cards (card charges)  
  6. Income


  Sections are fixed by kind and `pay_from`, not by type. Empty sections are hidden

.

* **Group by Account:** one account group per checking account, then per card, then per loan or other account (each by name, case-insensitive, then entity id), then **No account**. A checking group holds the account's own row first (its balance), then every bill paid from it (checking-paid expenses, card and loan payments) and every income deposited to it, so its whole month reads in date order. A card group holds its card charges (the card's own payment is in the group of the account it is paid from). Each entity is in exactly one group. In this view Amount / Balance shows money out as `−$X` and income as `+$X` (in the theme's `good` color); a checking account's own row shows its balance unsigned. The group row shows Money in − Money out in Amount / Balance (green above \$0, red below) and in Detail "in \$X · out \$Y", plus for a checking group "start → end" (day-1 balance → balance after everything is paid as shown; for one checking account this equals End checking). With a Type filter that hides a checking account's own row, the start → end part is left out. The stat cards and totals are the same in both groupings.  
* **Sorting:** clicking a column heading sorts the rows inside every group or section by that column (again: reversed); groups and sections themselves keep their order. Default: Day, ascending. Day sorts by the clamped day (§4.0a), with a checking account's own row first; Amount / Balance by the value (by Account: money out most negative first, then money in); text columns case-insensitively with blanks last. Ties keep the §5.1 order (day, then name, then entity id). The sort holds across refreshes for the session; it isn't saved.  
* **Shared columns:** Name · Type · Amount / Balance · Pay from / to · Day · Status · Detail · Notes. Type is the entity's type name, drawn as a Type chip colored by kind (checking blue, expense orange, card purple, loan rose, income green; Light and Dark each have their own pair), so the text is always there and color is never the only signal.  
  Name shows a `⚠` mark (with a tooltip naming the overlap) when two entities with the same name are both shown in the selected month (§4.0c).  
  Detail holds what differs per kind: category (expenses and card charges), card charges total (cards, as "auto \$X"), balance (loans), blank (income). Checking rows show the carried-forward balance (§7a) in Amount / Balance and "as of \<YYYY-MM\>" (the as-of month) or "carried from \<YYYY-MM\>" (later months) in Detail; loans show their carried-forward balance in Detail. A card's balance appears only in its Edit dialog and the What-if dialog.  
* Only **shown** entities are listed (§1.2): yearly items only in their own month (`due_month` / `deposit_month`).  
* Unsorted (before any heading click), rows within a section are ordered by day (clamped, §4.0a), then name (case-insensitive, `str.casefold`), then entity id. Checking rows are ordered by name (case-insensitive, `str.casefold`), then entity id.  
* Each section row shows its total in the Amount / Balance column: Checking \= sum of balances; Spent from Checking, Charged to Cards, Income \= sum of amounts in effect; Credit Cards, Loans \= sum of payments in effect (a card on Auto counts its card charges). Clicking a section or account group row's arrow (or double-clicking the row) toggles it; `Expand all` / `Collapse all` loop over the top-level rows. Open/closed state is remembered per section and per account group (§8); both default to open. The table's own scrollbar handles overflow.  
* Buttons: `+ Add` (pick type, then the Edit dialog for the new entity), `Edit`, `Delete`, `Deactivate…`, `Bi-weekly…`, `Run Audit`, each in its button tone (§5.1a). `Edit`, `Delete` and `Deactivate…` (and the keys `Enter`, `F2`, `Space`, `n`, `Delete`) act only on a selected entity row: with a section row or nothing selected, the buttons are disabled and the keys do nothing. The month table and the findings list select one row at a time.  
* **Audit panel:** below the month table in a vertical splitter, hidden until `Run Audit` and collapsible (`Hide`, or `Ctrl+Shift+A`, §5.1b). Findings are a small table (finding type · item · detail); the action buttons (`Add as entity`, `Update amount`, `Sync balance`, `Ignore`, `Unignore`) act on the selected finding and enable only when they apply (`Unignore` only on an ignored finding while "Show ignored" is on; `Add as entity`, `Update amount` and `Sync balance` not while the findings are out of date, §6.4).

**Projections**

* Projection start, horizon and `What-if…` at the top; stat cards for the horizon (income, paid out, interest, checking at end, debt at end) and the summary sentence; the checking and total-debt charts side by side; the Payoff list (with a **Progress** bar: the share of the Current balance paid off by the End balance); the By month table and the warnings (see §7).

**Settings tab** (tab label "Settings"), laid out as cards: GnuCash book, Audit, Import, Your data and Keyboard shortcuts

* GnuCash book path, `Import from GnuCash` wizard.  
* Types dialog (§4.0).  
* Audit match window (days, default 5), default amount tolerance (`max(10 %, $5)`), stale months (default 3); limits in §4.0d.  
* JSON export/import (import replaces everything, §8).  
* **Restore backup…**: lists the backups that exist (up to three) with their dates and entity counts; a backup that fails `quick_check` or has a newer schema is shown disabled with the reason; restoring replaces the database after a confirmation, like JSON import (not undoable; clears the undo stack). Order: the chosen backup is read into memory first and migrated there if older (as JSON import does; a migration failure leaves the database and backups untouched and shows the error), then the current database is rotated in as `.bak.1` (so a restore can be reversed, and restoring `.bak.3` isn't lost to the rotation), then the chosen (migrated) copy is written (no second rotation, §8). When the current database fails `quick_check` (start-up offer, or the check run before a restore from the Settings tab, §8), the rotation is skipped and the chosen copy overwrites it. A backup's date is the file's modification time, shown only (never used to decide anything).  
* Keyboard shortcuts list (§5.1b).

## **5.1a Appearance & accessibility**

* **Text size:** `A−` / `A+` buttons in the header, one point per press, range 8–32 pt, `A` resets to the default (11 pt); the current size shows beside them. Buttons disable at the bounds. Shortcuts `Ctrl+Minus`, `Ctrl+Plus`/`Ctrl+Equal`, `Ctrl+0`; they don't fire while typing in an entry. Tooltips show on hover and on keyboard focus.  
* **Font family** falls back to each system's own UI font when Inter, Noto Sans, Cantarell and DejaVu Sans are missing: Segoe UI on Windows, the system font (then Helvetica Neue) on macOS.  
* **Fonts:** one base size in points for the whole app (the application font and the style sheet); headings, titles and stat-card figures scale from it. Covers labels, buttons, entries, menus, the header, table cells and headings, tooltips and chart text. Table row heights and column widths follow the font metrics. Font family: Inter, else Noto Sans, Cantarell, DejaVu Sans, then the system sans-serif.  
* **Theme:** a two-part switch `Light` · `Dark` in the header, the current theme selected; a change applies at once to every tab and any open dialog, without rebuilding widgets. The Qt `Fusion` style is used everywhere, with one application style sheet built from the palette. All colors come from one semantic palette per theme (bg, surface, surface_alt, text, muted, border, accent, accent_text, selection, hover, focus, paid / paid_bg, due / due_bg, due_row, warn, good, edit / edit_bg, tool / tool_bg, danger_bg, series1–series6, and a Type chip pair per kind); charts and painted cells read the same palette. Chart lines use series1–series6, cycled per checking account (the total-debt line uses series4); What-if is solid and Baseline dashed in the same series color. Text pairs meet 4.5:1 contrast. The pairs: text, muted, warn and good on bg, surface and surface_alt; accent on surface; accent_text on accent; text on selection; text and warn on the `due_row` tint; paid on paid_bg; due on due_bg; edit on edit_bg, tool on tool_bg and warn on danger_bg, and each on its hover tint; each Type chip's text on its fill. Series colors meet 3:1 against bg and surface. Default theme (first run or no valid saved value): Light. Shortcut `Ctrl+T` toggles Light/Dark; like the text-size shortcuts, it doesn't fire while typing in an entry (§5.1b).  
* **Buttons** are colored by what they do (button tone), the same in every tab and dialog: **primary**, filled accent (`+ Add`, `Save`, `Go`, `Next`, Types `Add`, `Save path`); **edit**, blue text on a soft blue fill (`Edit`, `Deactivate…`, `Bi-weekly…`, Types `Rename`, `Types…`, `Change start month…`, `Reset to auto`, `Use this payment`, `Add as entity`, `Update amount`, `Sync balance`); **tool**, teal on soft teal (`Run Audit`, `Run again`, `What-if…`, `Import from GnuCash…`, `Import budget spreadsheet…`, `Export JSON…`, `Import JSON…`, `Restore backup…`); **danger**, red on soft red (`Delete`, Types `Remove`, `Reset all data…`); everything else (`Cancel`, `Hide`, `Ignore`, `Collapse all`, `Select all`, `‹` / `›`, `A−` / `A` / `A+`, `Browse…`) is plain. A tinted button's border is its text color mixed 35 % into its fill, and its hover fill 12 %. Disabled buttons of every tone look the same (muted text on bg).  
* Text-size and theme shortcuts also work inside an open dialog (with focus on a widget that isn't an entry).  
* **Remembered:** see §8.  
* **DPI:** Qt 6 high-DPI scaling stays on (fractional factors passed through); fonts in points; padding in `em` scales with the text. The same on X11, macOS (Retina) and Windows (125 % / 150 % scaling).  
* **Overflow:** the month table and the audit list scroll with their own scrollbars (mouse wheel and keyboard). The Settings and Projections tabs scroll if needed. Dialogs fit on screen: a dialog whose content is taller than the screen scrolls its content area (mouse wheel and keyboard); its buttons stay visible.  
* **Dialogs:** modal edit dialogs keep focus inside, start on the first field, close on `Escape`, and return focus to where it came from. Each has a title, short explanation, its fields, and a button row with `Cancel` and the main (accent) button on the right.  
* **Tooltips:** every button and field has one; buttons with a shortcut name it.

## **5.1b Keyboard**

All actions work without a mouse. Shortcuts are shown in button tooltips and in a "Keyboard shortcuts" list on the Settings tab:

* Month tab: `↑`/`↓` move, `←`/`→` collapse/expand a section, `Enter` opens the Edit dialog, `F2` inline-edits the Amount / Balance cell, `Space` toggle status, `n` notes, `Delete` delete, `Ctrl+N` add, `Alt+←`/`Alt+→` previous/next month (like `‹` / `›`; at the year bounds of §4.0d they do nothing), `Ctrl+Shift+A` collapses/expands the audit panel.  
* Everywhere: `Ctrl+Z` undo, `Ctrl+1/2/3` switch tabs, text size (`Ctrl+Minus`, `Ctrl+Plus`/`Ctrl+Equal`, `Ctrl+0`) and theme (`Ctrl+T`) per §5.1a.  
* Shortcuts never fire while typing in an entry. "Entry" \= any line edit, editable combobox, spin box or multi-line text field.  
* Dialog keys (`Enter`, `Escape`, `Ctrl+Enter`) are not shortcuts and work in every modal dialog: `Ctrl+Enter` \= Save / Apply (the dialog's main button); `Escape` \= Cancel (§5.1a); `Enter` activates the focused button and, in an Entry, Combobox or Spinbox, moves to the next field (in a Text widget it inserts a new line).  
* While a modal dialog is open, only dialog keys (`Enter`, `Escape`, `Ctrl+Enter`) and (with focus off an entry) text-size and theme shortcuts work; all other app and tab shortcuts (`Ctrl+Z`, `Ctrl+1/2/3`, `Ctrl+N`, `Alt+←`/`Alt+→`, `Ctrl+Shift+A`, and Month-tab row keys) do nothing.

## **5.2 Editing ("editable at the push of a button")**

* **Double-click** a row opens the Edit dialog (§4.0b); cells are not edited in place by clicking. **Inline edit:** `F2` on the selected row → a field over its Amount / Balance cell (with a hint beside it and any error under it); `Enter` saves, `Escape` cancels. Section rows aren't editable.  
* Status and Notes cells react to a single click only (§5.3, §5.2a); a double-click on them does nothing extra.  
* **Edit dialog:** the `Edit` button or `Enter` on a row opens the full Edit dialog for that entity.  
* **Deactivate dialog (`Deactivate…`):** modal dialog (per §5.1a) with an `end_month` field pre-filled with the selected month, validated per §4.0d. If deactivating a `checking` or `card` with dependents running past `end_month`, it shows the §4.0 warning listing them. `Save` (or `Ctrl+Enter`) sets `end_month` as one undo step; `Cancel`/`Escape` discards.  
* On a **card** row, editing Amount / Balance sets a payment override from the selected month on (§4.1); clearing it resets to auto. The card's balance, APR and limit are edited in the full Edit dialog (the balance also in What-if, §7).  
* On a **checking** row, Amount / Balance shows the carried-forward balance: editing it inline sets `balance` and `balance_as_of` \= the selected month (one undo step), the same rule as Sync balance and the wizard. Saving it unchanged writes nothing (the as-of month stays).  
* On a **loan** row, Amount / Balance shows the payment in effect; editing it writes a payment row for the selected month (§4.0c).  
* A loan's balance shown in Detail isn't editable inline; use the Edit dialog. In any Edit dialog, changing the balance pre-fills "Balance as of" with the selected month; the user can change it before saving.  
* The Edit dialog shows all fields of the entity. Its **Book account picker** (`gnucash_account`) lists, by full path name, only eligible book accounts (§6.1, §6.2): in the book's currency, not placeholder or hidden, of the GnuCash type for the kind (checking: BANK; loan and card: CREDIT or LIABILITY; expense: EXPENSE; income: INCOME), and, for accounts, not already linked to another account; plus "None". The current link is always listed: by full path, marked "(not eligible)" if it fails a rule above; by its GUID, marked "(not in book)", if the book lacks it; by its GUID alone if no book is readable. With no book readable, it offers only the current link and "None".  
* **Saving:** inline edits and status toggles save immediately. Dialogs (Edit, Notes, Types, Deactivate) save on `Save`, What-if on `Apply`; `Cancel`/`Escape` discards.  
* `Ctrl+Z` undo: in-memory, this session only, last 20 **actions**. Not kept after quitting. Each action undoes as one step and restores exactly what was there before:  
  * single edits: entity fields, amounts (if an amount edit replaced an existing `amount_history` row, undo puts that row back), status, notes;  
  * **Delete** (asks for confirmation first): restores the entity with its amount history, month entries, notes, match rule and ignores;  
  * **What-if Apply** and **Sync balance**: restore every row they changed;  
  * **Add**, **Fork**, **Deactivate**, **Reset to auto** (inline; in the Edit dialog it is part of that Save, §4.1), saving the **Types** dialog, a **wizard import**, **Add as entity**, **Update amount**, **Ignore** and **Unignore** are one step each;  
  * **JSON import** and **Restore backup** can't be undone; their confirmations say so (and that a backup is made first, or why not, §8), and they clear the undo stack.  
  * Text size and theme (prefs) and Settings (edited on the Settings tab) aren't undoable; they save on change.

## **5.2a Notes**

* Every entity row has a **Notes** cell showing a text glyph: `○` when empty, `●` when the entity has a note for this month or an "Always" note. It is drawn as a dot: a filled accent dot (●) or a hollow ring (○).  
* Clicking that cell, or pressing `n` on a selected row, opens the **Notes** popup (modal, per §5.1a dialog rules) with two fields:  
  * **This month** — e.g. confirmation number, date paid. Stored per entity per month; other months don't see it.  
  * **Always** — general notes for the entity (account number hints, phone number, login site…). Shown in every month.  
* `Save` (or `Ctrl+Enter`) saves both; `Cancel`/`Escape` discards.  
* Hovering the cell, or selecting the row, shows a tooltip with the first line of each note.  
* Notes are plain text. Undo (§5.2) covers note edits.

## **5.2b Bi-weekly paychecks**

* **Bi-weekly…** button on the Month tab, enabled when a monthly income is selected. The dialog asks for the first paycheck date (`YYYY-MM-DD`), the amount per paycheck, days between paychecks (default 15; 14 \= every other week) and a final month (`YYYY-MM`). Defaults: the selected month on the income's deposit day, its amount in effect, 15, and the selected month \+ 11 (or later, to cover rows already built). A live preview lists the paycheck count, the rows used and the months with three paychecks; invalid input shows the reason and Calculate does nothing.
* Paychecks fall every N days from the first date, whatever the month length, so their days move and some months get three. Each paycheck slot of the month is an open-ended monthly income: `<name>`, `<name> 2`, `<name> 3` (`<name> 2` selected → series `<name>` when that income exists).
* Starting in the first paycheck's month and going month by month to the final month, a slot whose day changes continues as a new entity with the same name from that month (the old one ends the month before); a slot with no paycheck that month ends and starts again when one lands in it. After the final month the rows carry on with its days.
* Re-running rebuilds the series from the first paycheck's month on: earlier months keep their entities and amounts; month notes and Paid status from that month on move to the new rows; a slot the new plan no longer needs ends the month before. Fields (type, deposit to, category, GnuCash account, notes) come from the existing row. One undo step; all or nothing (an ended deposit account etc. refuses the whole run).

## **5.3 Status**

* Per-month status per bill, shown as a status chip in the Status cell: `✓ Paid` (green) or `● Due` (amber); the chip text stays, so color is never the only signal. A Due row also gets a light row tint (`due_row`) from the theme palette; Paid rows have no tint.  
* "Bill" \= an `expense` paid from checking, a `loan`, or a `card`. `checking` and `income` rows have a blank, non-toggleable Status cell. Card charges show **On card** (not toggleable).  
* Set **manually only** — click the status cell (or `Space`) to toggle.  
* Toggling updates the Paid and Due totals instantly (section totals are amounts and don't change). Paid \+ Due always equals Expenses for that month (\$0 bills excluded).  
* A month with no saved status shows every bill as Due.  
* A bill whose amount in effect is \$0 (e.g. a \$0 loan payment, or a card on auto with no charges that month) shows `—`, can't be toggled, and isn't counted in Expenses, Paid or Due.

# **6\. GnuCash integration (read-only)**

## **6.1 Reading**

* **Prerequisite:** the book must be saved as SQLite (GnuCash default is gzipped XML). A gzipped or plain XML file gives "This book is XML; in GnuCash use *File › Save As… › sqlite3*". Any other non-SQLite file gives "Not a SQLite book". A SQLite file without the GnuCash tables (below) gives "Not a GnuCash book".  
* Open read-only with `file:...?mode=ro` (not `immutable`, which would hide changes GnuCash makes during a read). Only on `SQLITE_BUSY` / `SQLITE_LOCKED`, copy the file to a temp file (mode 0600), read the copy, and delete it afterwards.  
* Tables used: `books`, `accounts`, `transactions`, `splits`, `commodities`. The root book account \= `books.root_account_guid`. Book splits in book accounts under the template root (`books.root_template_guid`, scheduled-transaction templates) and book splits with quantity 0 are ignored everywhere (balances, matching, detection, Stale-match, Untracked).  
* Amounts are fractions → convert to cents with `Decimal`, rounded half up. Use `quantity_num / quantity_denom` (the amount in the book account's own commodity). Any sum of book splits (a balance, a matched amount, a member's amount) adds the signed split fractions exactly, rounds once half up to cents, then, where an absolute value is used, takes the absolute value.  
* **Largest absolute amount:** every pick of the book split with the largest absolute amount (counter and source book account, a rule-only matched amount, a debt payment's BANK book split) breaks ties by the lower split GUID.  
* **Single currency:** the app works in the book's default currency \= the root book account's commodity (e.g. USD). Book accounts in another commodity (foreign currency, stocks) are not offered by the wizard and can't be linked.  
* Placeholder and hidden book accounts are not offered by the wizard or the Book account picker (§5.2).  
* **Balance on day 1** of a month \= the sum of the book account's book splits (that book account only, not book sub-accounts) whose transaction `post_date` (local date) is **before** day 1, i.e. excluding day-1 transactions (projections simulate those).  
* Every use of `post_date` (balances, matching, Stale-match, detection) takes its local date.  
* **Matching is per book split.** A transaction matches an entity when:  
  * it has a book split in the entity's `gnucash_account` (that book account only, not book sub-accounts), if one is set; **and**  
  * its description contains the match rule text (stored trimmed, §4.0d; the casefolded rule text is a substring of the casefolded, untrimmed description), if a rule with non-blank text is set;  
  * and its `post_date` is within `due date ± match window days` of an expected occurrence, inclusive: \|`post_date` − due date\| ≤ match window days (the window may cross months).

**Checking entities are never matched:** they take no part in matching, Stale-match, the Untracked test (§6.4) or the step-2 filter (§6.2). A checking's `gnucash_account` is used only for balances (Balance drift, Sync balance, wizard) and, as a `pay_from` / `deposit_to`, by the rules that read that entity's book account (Matched amount and Debts below; step-2 `pay_from` / `deposit_to`, §6.2).

**Matched amount** (for a debt with a `gnucash_account`, see Debts below): the book splits in the `pay_from` / `deposit_to` entity's book account (summed) if that entity has a `gnucash_account` and the transaction has a book split there, so the amount is the money that actually leaves or arrives. Otherwise: the book split(s) in `gnucash_account` (summed); with a rule only (no `gnucash_account`), the book split with the largest absolute amount (ties: lower split GUID). Amounts are compared as absolute values (income and expenses have opposite signs in GnuCash). A paycheck with deductions matches on the net deposit into the linked checking (its BANK book split), not on gross pay; an expense split over several EXPENSE book accounts matches on the whole outflow from its `pay_from`.

**Direction** (debts with a `gnucash_account` use the debt-payment test below instead): the matched amount must have the entity's direction, judged in the book before the sign flip. For an expense, or a rule-only debt: a debit in an EXPENSE book account, a credit in any other book account (money leaving the `pay_from`). For an income: a credit in an INCOME book account, a debit in any other book account (money arriving in the `deposit_to`). A transaction whose matched amount has the opposite direction (e.g. a refund) doesn't match. Stale-match and Untracked (§6.4) don't test direction.

**One use per book split:** the book splits whose amounts form the matched amount are the **used** book splits. A book split is used at most once: it matches at most one entity, and only that entity's expected occurrence whose due date is nearest to it (ties go to the earlier occurrence); it never satisfies an adjacent month's occurrence. Other book splits of the same transaction stay available to other entities. Possible `(transaction, occurrence)` pairs are ordered nearest due date first (smallest `|post_date − due date|`; ties: earlier `post_date`, then earlier `enter_date`, then lower transaction GUID, then lower entity id) and assigned in that order, skipping any pair whose occurrence is already matched or whose used book splits overlap an already-used book split.  
Assignment covers the expected occurrences of every linked entity in the selected month and in the months before and after it, whether or not the entity is in range in the selected month. Occurrences whose amount in effect is \$0 take no part, and neither do entities with a broken link (Link broken, §6.4).

* **Debt payment:** a book transaction with a book split that **reduces** what's owed in a CREDIT or LIABILITY book account (after the sign flip) and a book split in a BANK book account. Other book splits (e.g. interest to an EXPENSE book account) are allowed. Purchases and refunds have no BANK book split, so they are never debt payments.  
* **Debts** (loan or card bills with a `gnucash_account`) match only a debt payment whose reducing book split is in the debt's book account. If the debt's `pay_from` checking has a `gnucash_account`, its BANK book split must be in that book account. Matched amount for a debt payment \= the absolute amount of its BANK book split (the whole payment, interest included; the largest absolute one if several qualify; ties: lower split GUID). A debt with a match rule but no `gnucash_account` matches as an ordinary rule-only entity (the debt-payment test is skipped; direction as for an expense).  
* **Sign:** GnuCash stores CREDIT and LIABILITY balances as negative; the app stores what you owe as positive. `gnucash.py` flips the sign for those GnuCash types before any compare or sync.  
* **No book needed for the basics:** the Month tab, the Projections tab and the Settings tab work with no book configured (Milestones 1–3 need none). The wizard and audit show a clear message and do nothing else when the path is empty ("No book set"), the file is missing ("Book not found at …"), or it isn't a SQLite GnuCash book (the XML, "Not a SQLite book" or "Not a GnuCash book" message above). Any other failure to open or read the book (e.g. permission denied, a corrupt file, `SQLITE_BUSY` again while copying, a failed temp copy) gives "Can't read book: \<reason\>" (also logged), and the wizard, audit and Book account picker behave as with no book readable.

## **6.2 Create entities from GnuCash**

* Wizard lists **book accounts** by GnuCash type:  
  * BANK → kind `checking`  
  * CREDIT → kind `card`  
  * LIABILITY → kind `loan`  
  * INCOME / EXPENSE → source of candidates (recurring income/expense)

Step 1 type \= the lowest-id type of that kind. The user can change a row's type to any type of an allowed kind for its GnuCash type: BANK → `checking`; CREDIT or LIABILITY → `card` or `loan` (e.g. a HELOC held in a LIABILITY book account as a card). The row's fields and loan payment detection follow its current kind.

Book accounts of other GnuCash types (ASSET, CASH, …) are not offered. Only step 1 (BANK / CREDIT / LIABILITY) shows book accounts already linked to an entity as disabled (no duplicate accounts). Candidates and Add as entity may link a counter book account that another entity is already linked to.

* **Recurring detection** (also used by Untracked, §6.4), over a **detection window** ending with the selected month (no clock): **12 months** for monthly items, **25 months** for yearly items.  
  * Input: book transactions with a book split in an INCOME or EXPENSE book account. Excluded: debt payments (§6.1), and transactions whose counter book account is not in the book's currency, or is placeholder or hidden; these are not candidates and not input to Untracked. (For a loan's payment in step 1: debt payments (§6.1) whose reducing book split is in that loan's book account.)  
  * Grouping and filtering run separately over the 12-month detection window (monthly test) and the 25-month detection window (yearly test).  
  * Group them by description: by description key (§1.2: trimmed, casefolded, runs of 4+ digits masked, so a payee whose description carries a changing reference number still groups) (description groups). Transactions with an empty description after trimming are never grouped by description. Transactions whose description group has fewer than 2 members, and those with an empty description, are grouped by counter book account instead (book-account groups; for step-1 loan detection: by the book account of the member's BANK book split, the one its amount comes from, §6.1, not the source book account).  
  * A member's amount \= the absolute value of the sum of its book splits in its source book account (the money that left or arrived, as for the matched amount, §6.1), or, if it has no source book account, in its counter book account; for step-1 loan detection, the absolute amount of its BANK book split (§6.1 debt payment).  
  * First keep members whose amount is within tolerance (§6.3 default, with amount \= the group's median) of the group's median amount. An even-count median is the mean of the two middle values, rounded half up. After this filter a group's members are its kept members only: the member count, gaps, recency test, most recent member and the step-2 / Untracked "any of whose transactions" test all use kept members.  
  * Then, on the kept members: Monthly: ≥ 3 members, and every consecutive gap is 25–35 days. Yearly: ≥ 2 members, and every consecutive gap is 350–380 days.  
  * A group counts only if its most recent member falls in the last 2 months of the detection window (monthly) or the last 13 months (yearly).  
  * Detected amount, day (and month for yearly), counter book account and source book account (possibly none, §1.2) \= those of the most recent member. Most recent member \= latest `post_date`, then the later `enter_date`, then the higher transaction GUID. A description group's description \= the most recent member's trimmed description.  
  * Kind \= `income` if the counter book account is INCOME, `expense` if EXPENSE. Frequency \= the detection test (monthly or yearly) the group passed. A 12-month group and a 25-month group are the same group when they have the same key (description key for description groups; counter book account for book-account groups) or share a member. When both pass, only the monthly one is a candidate / Untracked finding (one candidate).  
* Two steps, accounts first:  
  * **1\. Accounts:** tick book accounts to add. Name \= book account name. Cards start on Auto. A loan's payment comes from a detected recurring debt payment into it (§6.1; amount \= its BANK book split); if none is found the payment is required (\$0 allowed). Step-1 loan detection runs the monthly test only (12-month detection window). If several groups pass, it uses the one whose most recent member is latest; ties: more members, then the lower GUID of the most recent member's BANK book split's book account. The user enters APR, due day and pay from (required) for each loan and card. Step 1's pay-from list offers existing checking entities in range in the selected month plus BANK book accounts ticked in this step.  
  * **2\. Recurring items:** tick candidates. Step 2 lists only groups that would be Untracked (§6.4): a group any of whose transactions (kept members) meets the book account / rule (and debt-payment) conditions of §6.1 for any linked expense, income, loan or card without a broken link (whatever its start and end months) is not offered, so re-running the wizard offers nothing already tracked. Name \= the group's description (detection above; or counter book account name for book-account groups); amount, due day / deposit day and (yearly) due month / deposit month from detection; type \= the lowest-id type of the detected kind and frequency; category blank. The user can change a row's type to any type of the same kind; switching monthly → yearly requires a due month / deposit month (pre-filled from the most recent member's month), and yearly → monthly clears it (§4.0). `pay_from` / `deposit_to` \= the entity linked to the source book account; if the most recent member has no source book account (§1.2), the field is left blank for the user to pick; if no entity is linked to it, or that entity's kind isn't allowed (§4.0, e.g. a loan, or income into a card) or it isn't in range in the selected month, the user picks one (or goes back to step 1). A source book account ticked in step 1 counts as linked to the entity that row will create (the row's current kind, start month \= the selected month). The pick list is the same as step 1's: checking entities in range in the selected month plus BANK rows ticked in step 1; for expenses, also card entities in range in the selected month plus step-1 rows ticked with a card type. Debt payments (§6.1) are not candidates (they are that debt's payment).  
* Every entity the wizard creates is **linked**: accounts get `gnucash_account` \= their book account; recurring items get `gnucash_account` \= the counter book account, plus a match rule `description_contains` \= the group's stable text (§1.2; not the whole description, whose reference number would stop next month's payment matching; no rule when there is no stable text) **whenever** the group was formed by description (a rule on a group formed by book account alone would stop it matching, since book account and rule must both hold).  
* `Add as entity` (§6.4) opens the Edit dialog pre-filled as in step 2, linked the same way, with `start_month` \= the selected month. Save creates the entity, as one undo step; Cancel creates nothing.  
* New checking/card/loan entities get `balance` \= GnuCash's balance on day 1 of the selected month (sign flipped per §6.1) and `balance_as_of` \= that month. Every entity the wizard creates starts in that month.

## **6.3 Match rules**

Each entity has at most one match rule (unique `entity_id` in `rules`), used together with the entity's `gnucash_account` (§4.0):

* `description_contains` (e.g. "ACME CABLE"), and  
* optional tolerance override (`tolerance_pct`, `tolerance_abs`).

**Amount tolerance** \= `max((pct / 100) × amount, abs)`, where amount \= the entity's amount in effect (in detection, the group's median). The default (Settings) is `max(10 %, $5)`; an entity's rule overrides either part (a `NULL` part uses the Settings default). Amount drift only when abs(matched − amount in effect) \> tolerance.

Checking entities have no match rule (§4.0d). A rule's `description_contains` may be blank only as §4.0d allows (tolerance override on an entity with a `gnucash_account`).

`gnucash_account` is not repeated in `rules`.

## **6.4 Audit**

Run on demand for the **selected month** only. Results depend only on the book and the app data, never on today's date.

* Changing month clears the findings, and so do JSON import and Restore backup. Any other change to app data or Settings (an edit, an undo, an Ignore / Unignore, a wizard import) marks them "out of date — run again"; Ignore and Unignore also update the list at once. While findings are out of date, `Add as entity`, `Update amount` and `Sync balance` are disabled; `Ignore` / `Unignore` stay enabled.  
* **Which entities:** only **linked** entities in range in the selected month. Missing, Amount drift and Stale apply to expenses, income, loans and cards (loans and cards count as monthly), never to checking. Balance drift applies only to accounts with a `gnucash_account`. Any entity whose amount in effect that month is \$0 is skipped by Missing, Amount drift and Stale. Link broken applies to every entity with a `gnucash_account`, checking included.  
* The panel header shows "N entities not linked (not audited)", where N \= entities in range in the selected month with neither `gnucash_account` nor a match rule.

Findings:

1. **1\. Untracked** — a recurring group (§6.2 detection) none of whose transactions (kept members, §6.2) meets the book account / rule (and debt-payment) conditions of §6.1 for any linked expense, income, loan or card without a broken link, whatever its start and end months, ignoring match window and tolerance (as for Stale-match). Debt payments (§6.1), e.g. a card payment, are never Untracked (they are excluded from detection input, §6.2). Actions: `Add as entity` / `Ignore`.  
   2. **2\. Missing** — entity with an expected occurrence in the selected month and no match (§6.1). Informational only; never changes Paid/Due. Action: `Ignore`.  
      3. **3\. Amount drift** — matched, but abs(matched amount − amount in effect) is greater than the tolerance (§6.3; e.g. Power \$150 → \$187). Reported only for the match of the entity's expected occurrence in the selected month, compared with the amount in effect in that month. Actions: `Update amount` (writes the matched amount, absolute, as an `amount_history` row for the selected month; disabled for a card on Auto) / `Ignore`.  
         4. **4\. Balance drift** — an account's entered `balance` differs by 1 cent or more (no tolerance) from the GnuCash balance on day 1 of its `balance_as_of` month (checked whatever month is selected, so it never fires just because you changed month). Actions: `Sync balance` (sets `balance` to GnuCash's balance on day 1 of the **selected** month and `balance_as_of` to the selected month) / `Ignore`.  
         5. **5\. Stale** — monthly entity with no Stale-match in the `stale_months` months (default 3, in Settings) ending with the selected month; yearly entity with none in the 13 months ending with the selected month (maybe cancelled) — these months are the **Stale window**. Only months from the entity's `start_month` on count, and Stale isn't checked until the entity has existed for the whole Stale window. A **Stale-match** is any transaction meeting the book account / rule (and debt-payment) conditions of §6.1 with `post_date` in those months; match window and tolerance are ignored. Action: `Ignore`.  
         6. **6\. Link broken** — an entity whose `gnucash_account` is not in the book, or is not eligible (§5.2: other currency, placeholder, hidden, or the wrong GnuCash type for its kind). It gets this one finding instead of Missing, Amount drift, Balance drift and Stale, and takes no part in match assignment (§6.1) or in the Untracked and wizard step-2 filters (§6.2, §6.4). Fix it with the Edit dialog's Book account picker. Action: `Ignore`.
            7. **7\. Book error** — a transaction anywhere in the book (scheduled-transaction templates left out) that the app can't read correctly: a split with no amount, a split whose amount can't be read (denominator 0), or a post date that can't be read. Message: "<description> (<stored post date>): <what's wrong>; fix it in GnuCash". Listed first, whatever month is selected. The unreadable split counts as \$0 and a transaction with an unreadable date falls outside every window, so the same entry may also cause other findings; nothing about it is dropped silently. No action: it can't be ignored, and it goes away once the entry is fixed in GnuCash.

**Ignore** is remembered with a scope per finding type:

* Untracked: for good. Description groups are keyed by their description key (§1.2) alone; book-account groups by the counter book account alone.  
* Missing, Amount drift: that entity in that month only.  
* Link broken: that entity while it stays linked to that same book account GUID (a new link can flag again).  
* Balance drift: that account at that `balance_as_of` month (a new as-of month can flag again).  
* Stale: stored with `month` \= the selected month when ignored. It hides Stale in a selected month M ≥ that month only while the entity has no Stale-match from that month through M. Computed at audit time; the ignore row is never deleted automatically.

Ignored findings can be shown again with a "Show ignored" toggle; `Unignore` removes the ignore. Show ignored is off at start and is not remembered.

# **7\. Projections**

* **Horizon** selectable: 3 / 6 / 12 / 24 months (default 12, remembered in prefs, §8). A horizon of N covers the projection start and the N−1 following months, through their last day.  
* **Projection start** picker on the Projections tab. It resets to the selected month whenever the selected month changes (and starts there), and offers the same 12-months-either-side list as the month dropdown (§5.1).  
* The §4.0d year bounds limit entered months only. The simulation and the payoff run may run past 2999-12 and show such months; the projection start picker stays within the bounds.  
* Day-by-day simulation from day 1 of the projection start. Every account (checking, loan, card) starts from its carried-forward balance on day 1 of the projection start (§7a); an account whose `balance_as_of` is the projection start or later starts from its entered balance. Every item in the projection start month is simulated on its day; Paid/Due status is ignored.  
* A pure function of (entities, balances, projection start, horizon): no clock.  
* **Accounts that start or end inside the horizon:** an account starting after the projection start joins the simulation on day 1 of its own `start_month`, with its entered balance. After an account's `end_month` it's hidden from the charts (including the total-debt line), but its balance keeps being simulated: anything still paying from or depositing to it changes that balance, and the ended-account and below-\$0 warnings still fire for it. After a debt's `end_month` it makes no payments, but its interest and the card charges still pointing to it continue.  
* Each day, in this order:  
  7. 0\. (day 1 only) every card charge of that month is added to its card's balance, so charges are on the card before its due day;  
     8. 1\. income deposits into its `deposit_to`;  
        9. 2\. expenses paid from checking are debited;  
        10. 3\. on a debt's due day: interest is added to the debt **first**, then the payment (capped, below) moves money from checking to the debt.

The `< $0` check runs once, at the end of the day.

* **Interest** (monthly, on the due day), rounded half up to the cent:  
  * loans: `max(balance, 0) × (APR / 100) / 12`;  
  * cards: `max(carried balance, 0) × (APR / 100) / 12`, where carried balance \= the balance at the end of the previous due day (after its payment, if any), before this month's card charges (grace period: `$0` when nothing positive is carried).  
  * **first simulated month of a card** (the projection start, or the card's own `start_month` if later; no prior month): interest is `$0` if the entered balance ≤ 0, or if that month's payment ≥ entered balance \+ that month's card charges; otherwise `entered balance × (APR / 100) / 12`.  
* **Payment cap:** payment \= `max(0, min(payment, balance))`, where balance already includes this due day's interest, so a debt never goes below \$0 from a payment and checking isn't over-debited. A debt at or below \$0 gets no payment (a credit is used up by new charges first).  
* Output:  
  * **two charts stacked**, each with its own y-axis: (1) checking balance, one line per checking account, with a \$0 line; (2) total debt (loans \+ cards), summing signed balances (a credit reduces it). Each line plots the end-of-day balance for every day of the horizon (for an account that joins late or ends inside it, only the days it is charted); the \$0 line uses the palette's `border` color;  
  * **warnings**, listed by date; they cover the horizon only (not the payoff run beyond it):  
    * **ended account:** in a month of the horizon, an expense, income or debt in range that month (a debt makes no payments after its own `end_month`), whose `pay_from` / `deposit_to` account's `end_month` is before that month (still simulated against that account's balance);  
    * **below \$0:** **each** checking account ending a day below \$0 (checked per account, never combined);  
    * **override below auto:** a card whose auto amount is greater than its override in a month (§4.1); not checked after the card's `end_month`;  
    * **over limit:** a card's balance over its `limit` (balance \> limit; only if a limit is set), checked once at the end of the day like below \$0, including after the card's `end_month`.

Daily warnings (below \$0, over limit) on consecutive days are grouped into one line with a date range and the worst value, e.g. "Main Bank below \$0, Jan 1–10 (lowest −\$212.40)". Monthly warnings (ended account, override below auto) are grouped over consecutive months.

* **payoff** per loan and card: the payoff list shows each loan and card in range in at least one month of the horizon (so a debt that ends before the projection start or starts after the horizon isn't listed). The payoff run is the same day-by-day simulation continued past the horizon: it covers the projection start and the 359 following months, through their last day (a payoff in the 360th month is shown as that month), using the amount in effect each month (the last row continues), with yearly items recurring. Cases 2–4 ignore an `end_month` later than the payoff run's last month (the debt is treated as having no `end_month`). Each row also shows the debt's **Start balance** (as entered, on day 1 of its `balance_as_of` month), **Current balance** (carried forward to day 1 of the projection start, §7a; a What-if balance edit is used as typed) and **End balance** (at the end of the horizon's last day, from the same simulation as the charts). Its **Payment** is the payment in effect in its first simulated month, marked "\*" when the payment in effect differs on a later due day before payoff (a later `amount_history` row, or a card on Auto following its card charges); **Avg. paid** is the average payment really made per due day (capped, §7) from the first simulated month through the payoff month (or the whole payoff run when there is no payoff month, or through its `end_month`), rounded half up to the cent, so the row adds up when the payment changes. The Payoff text shows the first of these that applies, in this order:  
  11. 1\. "Paid off" — a loan whose entered balance is ≤ \$0;  
      12. 2\. "Paid in full" — a card whose entered balance is ≤ \$0 and whose capped payment clears the balance on every due day of the run (it ends every due day at ≤ \$0; up to its `end_month`, if set);  
          13. 3\. the month of the first due day the debt ends at ≤ \$0 (for a card entered at ≤ \$0: the first such due day after a due day that ended \> \$0), if that is on or before its `end_month` (when set);  
          14. 4\. "Ended \<YYYY-MM\>" (its `end_month`) — a debt with an `end_month` that has no case-3 due day by then;  
          15. 5\. if the 360-month run has no case-3 due day: "Never (payment ≤ interest)" when, on every due day, the payment in effect ≤ that day's interest (loan) or ≤ that month's card charges \+ interest (card);  
          16. 6\. "\> 30 years" otherwise.  
* **What-if** (button on the Projections tab) opens a dialog listing every entity shown in any month of the horizon (yearly items included): expenses, income, loans and cards with their amount/payment in effect at `max(projection start, entity's start_month)`, and accounts (checking, loans and cards) shown in any month of the horizon with their balance, all editable. Changes go to a scratch copy. Each What-if cell is validated (§4.0d) when it is committed (`Enter` / focus-out); an invalid value is refused with the §4.0d message and the preview is not updated. The dialog has its own small checking and total-debt charts and a payoff comparison, showing **What-if** (solid) against **Baseline** (dashed).  
  * An edited amount takes effect at **`max(projection start, entity's start_month)`**, in both the scratch copy (preview) and `Apply`, so the preview and the saved result always match.  
  * It follows normal `amount_history` rules (§4.0c): it applies from that month until any later existing row. If such a later row exists inside the horizon, the row shows a note: "a later change from \<YYYY-MM\> still applies".  
  * `Apply` saves those amount rows and changed balances with `balance_as_of` \= `max(projection start, account's start_month)`; `Cancel` discards. Nothing is saved until Apply.

## **7a Balance carry-forward**

* An account's `balance` is its balance on day 1 of `balance_as_of` (or its `start_month`, if later). For any later month, its balance on day 1 is carried forward: the §7 simulation runs from that as-of month, applying every income, bill, card charge, payment and interest, up to the end of the month before. Each account anchors at its own as-of month (flows before it don't count). In the as-of month and earlier, the entered balance is used as is.
* Used by: the Month tab's checking rows, loan balances in Detail and the **Checking** / **End checking** totals (§5.1); the payment cap shown on the Month tab (§4.1); the projection start balances (§7); and What-if balance rows (a What-if balance edit is used as typed).
* Entering a real balance in a later month (inline, Edit dialog, Sync balance, What-if Apply) moves `balance_as_of` there and carries forward from it. Paid/Due status is ignored, as in §7.

# **8\. Storage**

Files live in three folders per system: **data** (database, backups, lock), **config** (prefs) and **state** (log). On every system, `$XDG_DATA_HOME`, `$XDG_CONFIG_HOME` or `$XDG_STATE_HOME`, when set, replaces its folder with `<variable>/budgetbuddy` (tests use this to point at temp dirs). Otherwise:

| Folder | Linux (XDG) | macOS | Windows |
| :---- | :---- | :---- | :---- |
| data | `~/.local/share/budgetbuddy` | `~/Library/Application Support/BudgetBuddy` | `%APPDATA%\BudgetBuddy` |
| config | `~/.config/budgetbuddy` | `~/Library/Application Support/BudgetBuddy` | `%APPDATA%\BudgetBuddy` |
| state | `~/.local/state/budgetbuddy` | `~/Library/Logs/BudgetBuddy` | `%LOCALAPPDATA%\BudgetBuddy\Logs` |

| File | Folder and name |
| :---- | :---- |
| Database | data / `budgetbuddy.db` |
| Backups (up to 3\) | data / `budgetbuddy.db.bak.1` – `.3` |
| Lock | data / `budgetbuddy.lock` |
| Prefs | config / `prefs.json` |
| Log | state / `budgetbuddy.log` |

**App data** — `budget.db` (SQLite):

* `entity_types` (id, name unique case-insensitive, kind, frequency; NULL for checking, loan and card types)  
* `entities` (id, type\_id, name, fields…, start\_month, end\_month, notes) — no `frequency` column (it comes from the type)  
* `amount_history` (entity\_id, effective\_month, amount; NULL \= auto, cards only; UNIQUE(entity\_id, effective\_month)) — §4.0c. No amount/payment columns on `entities`.  
* `rules` (entity\_id **unique**, description\_contains, tolerance\_pct, tolerance\_abs — §6.3; tolerance columns NULL \= use Settings default)  
* `month_entries` (entity\_id, month, paid, note; UNIQUE(entity\_id, month)) — `paid` is NULL for non-bills; for bills it is 0 (Due) unless toggled (also when the row exists only for a note); a change between bill and card charge updates it (§4.0c); `note` is the "This month" note  
* the "Always" note is `entities.notes`  
* `ignored` (finding\_type, entity\_id NULL, description NULL, book\_account NULL, month NULL) — `finding_type` is the finding type; which columns are set follows the scope in §6.4 (Untracked: description \= the description key, §1.2, for a description group, or book\_account for a book-account group; Missing / Amount drift: entity\_id \+ month; Balance drift: entity\_id \+ month \= the as-of month; Stale: entity\_id \+ month \= the month it was ignored in; Link broken: entity\_id \+ book\_account \= the linked GUID).  
* `settings` (GnuCash book path, match window days, default tolerance pct and abs, stale\_months, `schema_version`)  
* On start, a newer app migrates an older database in place (numbered migration steps, after the start-up backup in "Data safety"). An older app refuses a newer database with a clear message.

**Single instance:** the app holds an exclusive, non-blocking lock on `budgetbuddy.lock` for as long as it runs: `fcntl.flock` on Linux and macOS, `msvcrt.locking` on the file's first byte on Windows (the OS releases it on exit or crash, so there are no stale locks). On Linux and macOS the process id is written into the file for information only. A second copy can't take the lock, shows "Budget is already open" and exits.

**Prefs** — `prefs.json`:

* text size, theme, grouping (`month_group`: "account" or "section"), section open/closed state, account group open/closed state (`groups_open`: group key → true / false, keys "account:<entity id>" and "none"), last viewed month, projection horizon.  
* Atomic write on change; loaded before the window is shown.  
* A missing or malformed file → all defaults. In a valid file, each bad value is handled for that key only: a bad text size is clamped to 8–32 (a non-integer one is rounded half up first; one that isn't a number gets the default, 11 pt); an invalid last viewed month (not `YYYY-MM` or outside the §4.0d year bounds) is treated as missing (the first-run month dialog is shown); any other bad value (theme, a horizon not in 3 / 6 / 12 / 24, a grouping other than "account" / "section", section state) is set to its default; `groups_open` keeps only string keys with true / false values.

**JSON export / import** covers the app data, including `schema_version` (not prefs).

* Import **wipes and replaces** the whole database (no merge), after a confirmation that says it can't be undone.  
* Order: parse, migrate and validate in memory → `quick_check` the current database → confirm → rotate the current database into `.bak.1` (the same step as Restore backup; skipped if `quick_check` failed, see Data safety) → write. Any failure before the write leaves the database and backups untouched.  
* Import is all-or-nothing: the file must parse, every row must pass §4.0d, the Types rules of §4.0 and the schema's constraints (§8), and references must resolve; otherwise nothing changes and the error is shown. An export from an older schema is migrated; one from a newer schema is refused with a message.  
* Import also enforces these stored invariants:  
  * `month_entries.paid` is NULL for non-bills (checking, income, card charges) and 0 or 1 for bills;  
  * `amount_history.amount` is NULL only for cards; checking entities have no `amount_history` rows;  
  * every expense, income, loan and card has an `amount_history` row with `effective_month` ≤ its `start_month`;  
  * `effective_month`, `month_entries.month` and `ignored.month` are valid `YYYY-MM` within the §4.0d year bounds;  
  * each `ignored` row sets exactly the columns its finding type's scope uses (above, §6.4), with any set `description` non-empty, trimmed and casefolded (`str.casefold`), any set `book_account` non-empty, and no duplicate `ignored` rows for the same scope.

**Data safety**

* SQLite with `PRAGMA foreign_keys = ON`; `amount_history`, `month_entries`, `rules` and `ignored` rows are deleted with their entity (`ON DELETE CASCADE`), and Delete's undo restores them (§5.2).  
* Every user action (one undo step) is one database transaction: it saves completely or not at all.  
* **Start-up order:** set `umask 077` → take the lock (else exit, see Single instance) → load prefs → `PRAGMA quick_check` → read `schema_version` (newer: refuse with a message and exit, no backup) → backup rotation → migrate → show window (then the first-run month dialog, §5.1, if no month is saved). Messages shown before prefs are loaded ("Budget is already open") use the default Light theme at 11 pt. Nothing is written to the database or the backups before the backup rotation, except the restore offer and first-run creation described below (the lock file and directories are created as needed).  
* If no database file exists and no good backup of a non-newer schema exists (first run), the app creates the schema with the seven default types (§4.0) and default Settings (§4.0d), and skips `quick_check` and the backup. If good backups of a newer schema exist, it first says "Backups from a newer version were found and left unchanged".  
* If no database file exists but a good backup does (not of a newer schema), the app offers to restore the newest one (the same restore as the `quick_check` offer below) before creating anything. Declining creates the schema with the seven default types and default Settings, as on first run.  
* Backup rotation: only if `quick_check` passes is the database copied to `budget.db.bak.1` (older copies shift to `.2`, `.3`; three kept). Copies are made with `sqlite3.Connection.backup()` (never a plain file copy). Migrations, JSON import and Restore backup use the same backup step. A migration run as part of a restore or import does not rotate backups again; the one rotation before the write is its backup. A "good backup" is one that passes `quick_check`.  
* A database that fails `quick_check` is never rotated into a backup; the app says so and offers to restore the newest good backup (not of a newer schema). That restore skips the rotation and overwrites the failing database with the copy migrated in memory (§5.1; a migration failure shows the error and exits without writing); start-up then resumes at "read `schema_version`", skips backup rotation for this start, and migrates if older (nothing is left to migrate). If no backup passes, or the user declines, the app shows the message and exits without writing.  
* JSON import and Restore backup from the Settings tab run `quick_check` on the current database first. If it fails, rotation is skipped (the failing database is never rotated in) and the confirmation says so.

**Privacy**

* Notes can hold account hints. At start the app sets `umask 077`; its data, config and state directories are mode `0700`, and every file it creates (database, SQLite journal/WAL files, backups, lock, prefs, log, exports, the temp book copy) is mode `0600`. Windows has no such mode bits; there the files are private because they sit in the user's own `%APPDATA%` / `%LOCALAPPDATA%` folders.  
* The export dialog says the file includes notes.

**Errors and logging**

* Unexpected errors show a short dialog ("Something went wrong — details in the log") and are written with a traceback to `budget.log`. When a write would push `budget.log` past 1 MB, the oldest whole lines are dropped so the file stays ≤ 1 MB. An entry larger than 1 MB is truncated to its last 1 MB of whole lines (the file then holds only it). Nothing fails silently. No data leaves the machine.

# **9\. Code layout**

Calculations form a pure core: each takes a frozen snapshot of the data (`snapshot.load` reads the database once, in the shell) and returns new values; it never reads the database, the clock or global state, and never changes what it is given. The UI and the save/load code are the thin shell around it.

```
budget/
  __main__.py      # start app
  db.py            # schema, migrations, backups, lock, quick_check
  model.py         # kinds, entity dataclasses, load/save, validation
  undo.py          # action stack (§5.2)
  prefs.py         # prefs.json (UI prefs): pure cleaning, thin file read/write
  gnucash.py       # read-only book access; frozen book snapshot (BookData) for one date window
  detect.py        # recurring detection, step-1 loan detection (pure: works on snapshots)
  audit.py         # audit checks and matching (pure: works on snapshots), thin action writes
  wizard.py        # GnuCash import wizard: pure facts and plans, thin writes
  bookpick.py      # Book account picker choices (pure on the book's accounts)
  snapshot.py      # frozen read-only copy of the database (BudgetData) for the pure core
  projection.py    # simulation, payoff (pure: works on a snapshot)
  monthview.py     # Month tab rows and totals (pure: works on a snapshot)
  inline.py        # Month tab inline edits: pure checks and plan, thin save shell
  paychecks.py     # Bi-weekly paychecks (§5.2b): pure row plan, one all-or-nothing write
  sheet_import.py  # budget spreadsheet import: pure .ods parse and plan, thin write
  importdata.py    # JSON import checks (pure), run on a private in-memory copy
  ui/              # PySide6 shell: windows only; all wording and rules come from logic.py / palette.py
    logic.py       # pure: what each screen shows (row texts, stat cards, enabling rules, shortcuts)
    palette.py     # pure: Light / Dark palettes, contrast checks, the style sheet
    app.py         # QApplication (Fusion, high DPI), start-up messages, run_app
    main.py        # main window: header, tabs, shortcuts, Settings actions
    widgets.py     # theme object, dialog base (keys), cards, buttons, message boxes
    month_page.py  # Month tab: month picker, stat cards, month table, inline editor
    audit_panel.py # audit findings panel
    proj_page.py   # Projections tab
    settings_page.py # Settings tab
    entity_dialog.py # Add / Edit dialog
    dialogs.py     # start month, year, types, restore, past months, notes, deactivate, bi-weekly, type picker
    whatif_dialog.py # What-if
    wizard.py      # Import from GnuCash
    charts.py      # QPainter line charts with hover read-out
    icons/         # check and chevron SVGs used by the style sheet
tests/
scripts/           # sample_data.py (made-up data), screenshots.py (renders every screen offscreen)
manifest.scm       # Guix: python, python-pyside-6, xvfb-run
start.scm          # Guix: pull the repo, guix shell -m manifest.scm, start the app
```

# **9a. Tests**

Each rule below gets at least one `unittest` case; window cases run offscreen or under `xvfb-run`. Fixtures: a small `.gnucash` SQLite book; temp XDG dirs.

**Entities and types**

* Types: name non-empty and unique (case-insensitive: "heloc" refused when "HELOC" exists); expense/income types need a frequency; a frequency on a checking, loan or card type is refused; type in use can't be removed but can be renamed; kind/frequency locked once used; the last type of a kind/frequency can't be removed or have its kind/frequency changed; the seven default types are created on first run.  
* Type change only within the same kind; to yearly requires a due month (expense) or deposit month (income); to monthly clears it; monthly ↔ yearly asks the past-months question.  
* `pay_from` / `deposit_to` accept only allowed kinds in range in the entity's start month; moving a checking or card's `start_month` past a dependent's start is refused and lists the dependents; setting a checking or card's `end_month` before a dependent's `start_month` is refused and lists the dependents; an expense whose `pay_from` changes to a card starting after the expense's `start_month` is refused with Everywhere and saved with "From \<YYYY-MM\> on" when the card is in range in the selected month (the question is asked before validation); a fork that changes the due day and moves `pay_from` to a checking that starts after the old entity's `start_month` is refused (the old entity is checked at its own `start_month`, the copy at the selected month).  
* Entities shown only in range (`start_month` through `end_month`), yearly ones only in their month; Deactivate dialog pre-fills `end_month` with the selected month, validates per §4.0d, saves on Save, discards on Cancel/Escape, and shows the dependent warning when applicable; `start_month` of a new entity defaults to the selected month; reactivate by clearing `end_month`.  
* Delete: confirmation text; referenced checking/card refused, and the dialog lists the dependents and offers to deactivate instead; cascade removes amount history, month entries, rule and ignores; undo restores all.  
* Deactivate warning lists entities still pointing to the account (and running past its `end_month`).  
* Validation (§4.0d): every rule refuses a bad value and saves nothing; required fields per kind; blank payment allowed only on cards; negative balances allowed; \$0 limit refused; Settings limits; rule text non-empty, except blank with a tolerance override on an entity with a `gnucash_account`; rule text " acme " is stored as "acme" and matches "ACME CABLE"; clearing `gnucash_account` while the rule text is blank is refused with "Set match text or remove the tolerance override first"; a checking match rule refused; money input accepts `$` and commas and refuses 3 decimals; APR with 3 decimals kept exactly, 4 refused; months must be `YYYY-MM` with year 1900–2999 (`1899-12` and `3000-01` refused); the month dropdowns omit months outside the bounds and `‹`/`›` disable there; tolerance pct (Settings and rule override) with 2 decimals kept exactly (stored as a `Decimal` string), 3 refused, over 100 refused; tolerance abs below \$0 refused; a blank override part is stored as `NULL`; saving a rule with blank text and both override parts blank deletes its `rules` row; entity and type names are stored trimmed and a whitespace-only name is refused ("HELOC " refused when "heloc" exists); \$999,999,999.99 accepted and \$1,000,000,000.00 refused (also negative balances); a second account with the same `gnucash_account` is refused.  
* Settings values save on `Enter` and on focus-out, after validation; a bad value is refused and not saved.  
* Day 31 is clamped to Feb 28 (29 in a leap year) in the Month tab, the projection and the audit due date; rows still sort by the clamped day.  
* Category autocomplete offers existing category values.  
* Any save that fails partway (a failure injected mid-fork, mid-wizard import or mid-What-if Apply) leaves the database unchanged.

**Amount history and forks**

* An edit in March leaves January–February unchanged and applies March on; a later edit wins from its own month; first row written at `start_month` (not for checking); moving `start_month` earlier moves the first row back; moving `start_month` earlier and editing the amount in the same save moves the earliest row back first and then writes the new amount at the selected month; saving an unchanged amount (inline, Edit dialog or What-if Apply) writes no row.  
* Fork: card ↔ checking, card A → card B, a due day or deposit day change and a due month or deposit month change each ask (both inline edits and the Edit dialog); cancelling the past-months question saves nothing; category, checking → checking, `deposit_to`, accounts and a frequency-keeping type change don't; nothing asks when the entity isn't in range before the selected month (judged by the stored `start_month`); a save that also moves `start_month` to the selected month or later, or sets `end_month` before the selected month, doesn't ask, doesn't fork and applies everywhere. "From \<YYYY-MM\> on": past totals and past card auto payments unchanged; the copy keeps every field including `end_month`, `gnucash_account` and the rule; later amount rows, month entries and Missing/Amount-drift/Stale ignores with month ≥ the selected month move to the copy, earlier ignores stay with the old entity, and a Link broken ignore is on both; a row already at the selected month moves to the copy and is gone from the old entity; non-forking fields saved in the same edit apply to both (a `start_month` change to the old entity, an `end_month` change to the copy); an amount saved in the same edit becomes the copy's row at the selected month and the old entity keeps its earlier rows; one undo step.  
* Same-name overlap: warning on save and `⚠` in the Name column (with tooltip) on both rows in overlapping **shown** months, also for "Rent" vs "rent" (trimmed, `str.casefold`); two yearly entities with the same name in different months do not trigger an overlap warning or `⚠`.  
* Bill status follows `pay_from`: an in-place change checking → card sets `paid` to NULL in the month entries; card → checking turns NULL into 0 (Due); a fork does the same for the month entries it moves; undo restores the old values.

**Card payments**

* Auto \= card charges; override carries forward; Reset to auto after an earlier override; a later override still wins after a reset; clearing a card's Amount resets; clearing a non-card Amount is rejected; same in What-if; an override shows "\$X (edited)" in Amount / Balance and Detail shows "auto \$Y"; a new card's first row is the payment entered in the Edit dialog, or NULL when blank (wizard: always NULL); the Month tab's auto amount doesn't subtract a credit balance; for a card on Auto, the Edit dialog payment field, the inline editor and the What-if row start blank with the auto amount as a hint, and saving them blank writes no row (the card stays on Auto); typing an amount equal to the auto amount on a card on Auto writes an override row (inline, Edit dialog and What-if Apply), and a later change in charges leaves that override in place.  
* Reset to auto in the Edit dialog clears the payment field and writes the `NULL` row only on Save, in the same undo step as the rest of the save; Cancel writes nothing; the button is disabled when the card is already on Auto at the selected month.

**Loan helpers**

* Interest-only floor value, shown in `warn` color when the field's payment is at or below it, and in the normal text color when the payment field is blank or unparseable; hidden at balance ≤ \$0.  
* Payment to finish by is hidden at balance ≤ \$0.  
* Helpers recompute from the unsaved field values (`B` \= balance field); each is hidden while a field it uses is blank, can't be parsed, or fails its §4.0d rule (APR 150 hides both helpers; a month `3000-01` as as-of or target hides Payment to finish by).  
* Payment to finish by: result is the smallest whole-cent payment whose simulated payoff reaches ≤ \$0 on or before the target month, and one cent less does not (with projection start \= selected month \= `balance_as_of`); `n` inclusive; `B / n` at 0 % APR; target before `balance_as_of` disables Use this and blocks Save; an Edit save after a balance change pre-fills an as-of month past the target is refused with the reason (target not cleared); Sync balance or What-if Apply that moves `balance_as_of` past the target clears it and says so; `Use this` fills the payment field; a result over \$999,999,999.99 (large `B`, APR \> 0, `n` \= 1\) shows "not reachable by the target month" and disables `Use this`.  
* APR is a percent: 12 % APR on \$1,000 gives \$10.00 interest (floor, helper and projection); tolerance pct 10 on \$150 gives \$15.00.  
* Rounding half up: tolerance pct 10 with abs \$0 on \$0.05 gives \$0.01 (not \$0.00); Payment to finish by rounds its starting guess up.

**Month tab**

* First-run month dialog (empty field, validated, `Cancel` exits); opens on the last viewed month; `‹`/`›`; dropdown lists 12 months either side; `Alt+←` at 1900-01 and `Alt+→` at 2999-12 do nothing.  
* Fixed section order; sections open by default; arrow toggles a section; empty sections hidden; rows by day, then name (case-insensitive: "amazon" sorts before "Bank"), then entity id (checking rows by name, case-insensitive, then entity id); section totals per §5.1; yearly items only in their month; Detail per kind; checking balance in Amount / Balance.  
* Group by Account: default grouping; one group per account in the §5.1 order (checking, cards, loans, others, No account); a checking group holds its own row first, its bills (expenses, card and loan payments) and its income, a card group its card charges, and each entity is in exactly one group; Money in, Money out, start and end balance worked by hand (end = End checking for one checking account); money out shows `−$X`, income `+$X`, the checking row unsigned; the toggle switches both ways and is remembered across launches; group open/closed state remembered per group.  
* Sorting and filtering: Day ascending by default, the checking row first; a heading click sorts inside each group or section and leaves the groups in place; Day reversed, Amount (signed by Account, as entered by Section), Name and Type orders worked by hand; ties keep day, name, id; the sort holds across a refresh; the Type filter lists the month's types, shows only that type in both groupings, recounts group totals and drops the start → end part when the checking row is hidden.  
* Month title: the same width for every month name, `‹` doesn't move between months, and the width grows with the text size.  
* Status: no saved status → all Due; `✓ Paid` / `● Due` text and Due row tint; card charges show On card; \$0 bills show `—`, don't toggle and aren't in totals; Paid \+ Due \= Expenses; Left over \= Income − Expenses; card charges excluded from grand totals.  
* Editing: inline edits save at once; `Enter` and `Edit` open the dialog; `F2` inline-edits Amount / Balance; inline checking balance edit sets `balance_as_of`; inline-editing a loan row's Amount / Balance (the payment in effect) writes a payment row for the selected month; Edit dialog pre-fills Balance as of; dialog Cancel discards; cells outside the inline-editable list and section rows aren't editable; a checking row's blank Day and Pay from / to cells aren't editable; a double-click on Status or Notes acts once (one toggle / one popup); Edit, Delete, Deactivate disabled and `Enter`/`F2`/`Space`/`n`/`Delete` do nothing on a section row or with nothing selected.  
* Book account picker: lists only eligible book accounts by full path, plus "None"; an already-linked BANK/CREDIT/LIABILITY book account isn't offered for another account; with no readable book it offers only the current link and "None"; the current link is always listed: "(not eligible)" when it fails a rule (e.g. now hidden), "(not in book)" by GUID when the book lacks it, by GUID alone with no readable book.  
* Notes: this-month note per month; Always note in every month; `●` when either exists; Cancel discards; hovering the Notes cell or selecting the row shows the first line of each note.  
* Keyboard: every action reachable; shortcuts don't fire in an Entry, Combobox, Spinbox or Text; in every modal dialog `Ctrl+Enter` saves / applies, `Escape` cancels, `Enter` activates the focused button or moves from an entry to the next field (new line in a Text); while a modal dialog is open, `Ctrl+Z`, `Ctrl+1/2/3`, `Ctrl+N`, `Alt+←`/`Alt+→`, `Ctrl+Shift+A`, and Month-tab row keys do nothing.

**Undo**

* Every action in §5.2 is one step (Add, Fork, Deactivate, Reset to auto, Types save, wizard import, Add as entity, Update amount, Ignore, Unignore, What-if Apply, Sync balance, Delete); an amount edit that replaced a row restores it; 20-action limit; JSON import and Restore backup clear the stack; Settings values and prefs aren't in the stack.

**Projections**

* Day order: card charges on day 1 before other steps; income before bills (no false overdraft); interest before the payment on the due day.  
* Interest rounded half up; loan interest on positive balance only; card interest on positive carried balance only (a credit followed by charges never gives negative interest); first-simulated-month rule for a card at the projection start and for a card that joins mid-horizon; card on auto with an entered balance pays interest in its first month; after a card's `end_month` (no payments) interest uses the balance at the end of the previous due day.  
* Payment cap \= `max(0, min(payment, balance incl. interest))`; debt never goes below \$0 from a payment; a debt at a negative balance gets a \$0 payment (never a negative one).  
* Horizon N includes the projection start; default horizon 12, remembered across launches; projection start defaults to the selected month, resets to it when the selected month changes, and lists 12 months either side of it; a card opened in March joins a January projection in March; an ended account is hidden from charts but still simulated and still warns; an ended debt makes no payments but keeps accruing interest and card charges; an expense or income ended in March isn't simulated from April on.  
* Year bounds: a 24-month projection from 2999-06 runs past 2999-12 and shows those months; the projection start picker stays within bounds.  
* Carry-forward (§7a): a projection starting after `balance_as_of` starts from the carried-forward balance; moving `balance_as_of` changes it; a What-if balance edit is used as typed; re-entering a balance later re-anchors from that month.  
* Total debt chart sums signed balances (a card credit reduces it); warnings stop at the horizon.  
* Warnings: per-account below \$0 with two checking accounts; daily grouping (ten days in a row → one line with range and lowest; consecutive over-limit days → one line with the highest balance); monthly grouping of ended-account and override-below-auto; an expense and its checking both ended in March raise no ended-account warning from April, nor does a loan ended in March whose checking ended in March; over-limit only when a limit is set, checked at the end of the day (balance \> limit) and still after the card's `end_month`; override below auto not checked after the card's `end_month`; warnings listed by date.  
* Payoff: uses amounts in effect each month and recurring yearly items past the horizon; date beyond the chart horizon; "Paid off" for a loan at ≤ \$0; "Paid in full"; a card at \$0 with `end_month` set that would go positive only after `end_month` shows "Paid in full"; loan "Never (payment ≤ interest)" when payment ≤ interest; card "Never (payment ≤ interest)" when payment ≤ charges \+ interest; "\> 30 years" at 360 months; a payoff in the 360th month (the projection start \+ 359\) shows that month, one month later shows "\> 30 years"; "Ended \<YYYY-MM\>" for a debt deactivated before reaching ≤ \$0; a debt whose `end_month` falls after the payoff run is treated as having none (a payment ≤ interest gives "Never (payment ≤ interest)", not "Ended …"); the payoff list shows each loan and card in range in at least one month of the horizon: a debt ended before the projection start and a debt starting after the horizon's last month aren't listed (never "Never (payment ≤ interest)" for a debt with no due day).  
* Payoff balances: a loan entered in Jan, projection start Mar, horizon 2 shows Start = the entered balance, Current = after the Jan and Feb payments, End = after the Mar and Apr payments.  
* Payoff Avg. paid: a card at \$1,000, 12 %, paying \$100 then \$600 from month 2 pays off in month 3; Payment shows "\$100.00 \*", Avg. paid \$340.76, total interest \$22.29.  
* Payoff precedence: a card at \$0 on Auto with charges → "Paid in full" (not "Never"); a loan at ≤ \$0 with a \$0 payment → "Paid off" (not "Never"); a card with a positive balance paid in full in month 1 → that month; a payment ≤ interest at first but raised by a later `amount_history` row → a payoff month or "\> 30 years", not "Never"; a card entered at −\$100 whose charges exceed its override → a later payoff month (after a due day ending \> \$0) or "Never" / "\> 30 years", not month 1\.  
* What-if: list covers every entity shown in any month of the horizon (yearly bill in June with a January start) and every account shown in any month of the horizon (cards included), while accounts ended before the projection start or starting after the horizon are not listed; each row shows the amount in effect at max(projection start, entity start); edit takes effect at max(projection start, entity start); preview equals the applied result; a later existing row still wins and is noted; Apply sets changed balances' `balance_as_of` to max(projection start, account start); baseline unchanged until Apply; a cell is validated on `Enter` / focus-out, and an invalid value (e.g. a negative amount) is refused with the §4.0d message and leaves the preview unchanged.  
* Every start-month item simulated regardless of Paid/Due.

**GnuCash**

* Read: quantity (not value); fraction → cents half up; sums of splits add exact fractions and round once (two \$0.005 splits give \$0.01, not \$0.02; \+\$10.00 and −\$3.00 in one book account give \$7.00); a tie for the largest absolute split (e.g. a two-split transaction) goes to the lower split GUID, the same on every run; open with `mode=ro`; temp-copy fallback on a locked book (copy deleted after); gzipped XML book, plain XML book, other non-SQLite file, a SQLite file without the GnuCash tables ("Not a GnuCash book"), missing file and empty path each give their message and the rest of the app works; the temp copy is made only on `SQLITE_BUSY` / `SQLITE_LOCKED`; an unreadable book (permission denied, corrupt file, failed temp copy) gives "Can't read book: \<reason\>", is logged, and the wizard, audit and picker act as with no book readable; a transaction posted late in the evening local time (next day in UTC) counts on its local date for balances, matching, Stale-match and detection; balance on day 1 excludes day-1 transactions and book sub-accounts; sign flip for CREDIT/LIABILITY; root \= `books.root_account_guid`; scheduled-transaction template splits and quantity-0 splits ignored.  
* Wizard: foreign-currency, placeholder, hidden and other-type (ASSET, CASH) book accounts not offered; already-linked BANK/CREDIT/LIABILITY book accounts disabled in step 1; a recurring candidate may share a counter book account with a linked entity; accounts first; names, types (step 1: lowest-id type of kind `checking` / `card` / `loan` for BANK / CREDIT / LIABILITY; step 2: kind from the counter book account's GnuCash type, frequency from the test passed; lowest-id type, changeable per row only to a type of the same kind: an income row can't become an expense or loan type, monthly → yearly pre-fills the due month / deposit month from the most recent member and requires it, yearly → monthly clears it; in step 1 a LIABILITY row can become a card type and a CREDIT row a loan type, a BANK row only a checking type; a CREDIT row changed to a loan type shows loan fields and gets a detected payment, and changed back to a card type starts on Auto) and amounts per §6.2; loan payment from a detected debt payment (the BANK book split amount, interest split included) else required; step-1 loan detection uses the monthly test only and, when several groups pass, the one with the latest most recent member (ties: more members, then lower GUID of the BANK book split's book account); a loan payment without an interest split, with varying descriptions, is grouped by its bank account (not split between the bank and the loan's own book account); APR, due day and pay from required for debts; step 1's pay-from list offers checking entities in range in the selected month plus BANK book accounts ticked in the same step (an ended checking isn't offered); recurring pay from \= the entity linked to the source book account, else user picks (also when that entity's kind isn't allowed or it isn't in range in the selected month); a source book account ticked in step 1 fills step 2's pay from / deposit to with the entity that row will create (a CREDIT row ticked as a card for an expense; not for an income); step 2's pick list \= checking entities in range plus ticked BANK rows, and for expenses also card entities in range plus rows ticked with a card type; a candidate whose most recent member has no BANK, CREDIT or LIABILITY split (e.g. paid from a CASH book account) leaves pay from / deposit to blank for the user to pick (also in Add as entity); debt payments, including one with an interest split, aren't candidates; re-running the wizard offers no candidate already tracked by an entity (ended or not yet started included); a recurring purchase charged to a linked card is offered in step 2 and is Untracked when no expense covers it; created entities are linked; a rule only for description groups; balance and start month \= selected month.  
* Add as entity: opens the pre-filled Edit dialog; Save creates a linked entity starting in the selected month; Cancel creates nothing.  
* Detection: input only transactions with an INCOME/EXPENSE book split; debt payments and transactions whose counter book account is foreign, placeholder or hidden are excluded (neither candidates nor Untracked); member amount \= absolute value of the sum of its source book account splits (a paycheck with deductions: the net deposit), or of its counter book account splits when it has no source book account; grouping runs separately over the 12- and 25-month detection windows; a group passing both tests gives one monthly candidate only (12- and 25-month groups are the same group with the same key or a shared member: a monthly book-account group whose member forms a yearly description group in the 25-month window gives only the monthly candidate); source book account from the most recent member; description grouping by description key (" Netflix" and "NETFLIX" group together, and so do "ACH 1234567" and "ACH 7654321"; Name \= the most recent member's trimmed description, rule text \= its stable text), empty or whitespace-only descriptions never form a description group and go to the book-account fallback, book-account fallback below 2 members (step-1 loan detection: single-member description groups fall back to grouping by the BANK book split's book account), tolerance filter before the member count, after it only kept members count (a group whose latest transaction is a one-off outlier takes its amount, day, recency and name from the latest kept member, and an outlier that meets a linked entity's conditions doesn't stop the group being offered or Untracked), even-count median (mean of the middle two, half up), every gap within limits (one bad gap rejects the group), monthly 25–35-day and yearly 350–380-day gaps, most-recent values (two members on the same `post_date`: later `enter_date`, then higher transaction GUID); 12- and 25-month detection windows; a group whose last member is older than the last 2 months (monthly) or 13 months (yearly) is dropped; counter and source book account picked by largest absolute split.  
* Matching: book account and rule both required when both are set (rule case-insensitive); book sub-accounts excluded; split amounts summed; rule-only amount from the splits in the pay-from/deposit-to entity's book account (two such splits summed), else the largest (also when that entity has a `gnucash_account` but the transaction has no split there, e.g. paid from another bank); an expense or income with a `gnucash_account` takes its amount from the splits in its pay-from / deposit-to entity's book account when that entity has a `gnucash_account` and the transaction has a split there, else from its `gnucash_account` splits; an expense split over two EXPENSE book accounts matches on the whole BANK outflow; a refund in an expense's book account (or a rule-only inflow for an expense) doesn't match it and Missing stays; an INCOME-account debit (e.g. a reversal) doesn't match an income; a debt payment with two BANK splits matches the larger; a paycheck with deductions matches on the net deposit into the linked checking (its BANK book split), not gross pay; one use per book split, nearest due date first; when a match uses multiple book splits in a transaction, a later `(transaction, occurrence)` pair whose used splits overlap any already-used split is skipped; with a 20-day match window a split between two occurrences counts only for the nearer one (a missed February payment still shows Missing); ties go to the earlier `post_date`, then the earlier `enter_date`, then the lower transaction GUID, then the lower entity id (two same-day transactions equally near one occurrence: the earlier-entered one is used, the same on every run); card purchases and refunds never match a payment; a payment must come from the pay-from checking's book account when it has a `gnucash_account`; a debt with a rule and no `gnucash_account` matches as rule-only; "Missing" matches across a month boundary; a split at exactly the match window matches and one day beyond doesn't; a loan payment with an interest split matches with the full payment amount (the BANK book split), and a card purchase (no BANK book split) never does; other book splits of a matched transaction stay available to other entities; assignment includes occurrences in the months before and after the selected month and of entities not in range in it (the old half of a fork that ended last month still takes its split); a \$0 occurrence takes no split.

**Audit**

* Only linked entities in range in the month; N not-linked count; checking never gets Missing/Drift/Stale; Balance drift only with `gnucash_account`; \$0 entities skipped.  
* Findings cleared on month change, JSON import and Restore backup; marked "out of date" after an edit, undo, Ignore, Unignore, a Settings change (match window, tolerance, stale months, book path) or a wizard import; Ignore/Unignore update the list at once.  
* Action buttons enable only when they apply; `Unignore` only on an ignored finding while Show ignored is on; while findings are out of date `Add as entity`, `Update amount` and `Sync balance` are disabled and `Ignore` / `Unignore` still work.  
* Each finding type fires on its fixture; Untracked \= group none of whose transactions meets a linked expense's, income's, loan's or card's book account / rule conditions, match window and tolerance ignored (a water bill paid from a linked checking, in the same book account as an electric bill linked with a rule, is Untracked); a linked checking never stops a group being Untracked or offered in wizard step 2; a card payment (debt payment) is never Untracked; a group meeting an ended (or not yet started) linked entity's conditions isn't Untracked.  
* A refund-only group still counts as a Stale-match for its entity and is not Untracked when it meets that linked entity's conditions (no direction test).  
* A Missing finding leaves the bill's status and the Paid/Due totals unchanged.  
* Amount drift only for the match of the selected month's expected occurrence, against that month's amount in effect (a match to an adjacent month's occurrence doesn't report drift in this month).  
* Tolerance: `max((pct / 100) × amount in effect, abs)`; a rule overriding only pct or only abs uses the Settings default for the other (`NULL`); drift at exactly the tolerance doesn't fire, one cent over does; Update amount writes the absolute matched amount.  
* Balance drift at 1 cent, compared at `balance_as_of` (no false drift when changing month); Sync balance sets balance and `balance_as_of`.  
* Stale: monthly vs yearly Stale windows; a yearly bill isn't Stale 9 months after it was paid; a bill added this month isn't Stale until it has existed for the whole Stale window; Stale-match ignores match window and tolerance.  
* Link broken: an entity linked to a GUID not in the book, and one linked to a book account now hidden (or placeholder, foreign or of the wrong GnuCash type), each get one Link broken finding and no Missing, Amount drift, Balance drift or Stale (no false \$0 Balance drift); it takes no split in match assignment and is excluded from the Untracked and wizard step-2 filters (an expense wrongly linked to a BANK book account with no rule does not suppress Untracked findings or wizard candidates); a checking with a broken link gets it too.  
* Update amount disabled for a card on Auto.  
* Ignore scopes for all six finding types (Missing ignored in Dec still shows in Jan; a Stale ignore stops hiding after a new Stale-match, hides nothing in months before its own, and its row stays; Balance drift ignore clears on a new as-of month; a Link broken ignore clears when the entity is linked to another GUID; an Untracked description group keyed by its description key alone, so it stays hidden when a new member has another counter book account, other letter case or surrounding spaces, and a book-account group keyed by its counter book account alone); Show ignored (off at start, not remembered after a restart); Unignore.

**Storage and runtime**

* Migration: an older database migrates after a backup; an older app refuses a newer database.  
* Start-up order: a second instance and an older app facing a newer database exit without rotating any backup; first run with no database and no good backup creates the schema with no `quick_check` or backup; no database and only newer-schema good backups shows "Backups from a newer version were found and left unchanged", then creates the schema as on first run, leaving the backups unchanged; a missing database with a good backup offers to restore the newest one (declining creates the schema with the seven default types and default Settings); prefs load right after the lock, so the `quick_check` and restore dialogs use the saved theme and text size; "Budget is already open" uses Light at 11 pt; nothing is written to the database or the backups before rotation except a restore or first-run creation.  
* Backups: quick\_check runs before rotation; a failing database is never rotated in; the offer restores the newest backup that passes, overwriting the failing database without rotating it, then start-up resumes at reading `schema_version` with no rotation (backups unchanged) and migrates if older; no good backup, or declining, exits without writing; a migration during restore or import doesn't rotate a second time; copies made with `Connection.backup()` include WAL content; three kept; a wizard import makes no backup.  
* Restore backup: lists only existing backups, with their dates (file modification time, display only) and entity counts; failing or newer-schema ones disabled; restoring backup 2 makes the current database backup 1 first; restoring backup 3 works despite rotation; older backup migrated in memory before the write, and a migration failure leaves the database and backups untouched and shows the error; undo stack cleared.  
* JSON import and Restore backup from the Settings tab run `quick_check` on the current database first; if it fails, no rotation and the confirmation says so.  
* JSON: export→import round trip; import makes a backup first; invalid file or row changes nothing, backups included (no rotation); a file breaking a Types rule (duplicate type name in another case, an expense type without frequency, a card type with a frequency, no type left for a kind/frequency, an entity whose fields don't fit its type's kind), a §4.0d rule (two checking entities with the same `gnucash_account`), a schema constraint (a second `amount_history` row for one entity and month) or a stored invariant of §8 (an income month entry with `paid` \= 1, a NULL amount on a loan, a first `amount_history` row after `start_month`, a month `2026-13`, an `ignored` row with the wrong columns for its finding type, an `ignored` row with an empty/untrimmed/non-casefolded `description` or empty `book_account`, or duplicate `ignored` rows for the same scope) is refused; newer-schema export refused; older one migrated; the export dialog text mentions notes.  
* Schema: a second `amount_history` row for the same entity and month, or a second `month_entries` row, is refused; a bill's month entry made only for a note has `paid` \= 0 (Due).  
* Single instance: second launch exits with a message; a crashed instance's lock is released by the OS.  
* Privacy: umask 077; directories 0700; database, journal, backups, lock, prefs, log, exports and temp book copy 0600 (mode checks skipped on Windows).  
* Folders: Linux, macOS and Windows defaults per §8, worked out from a given platform, environment and home folder; the XDG variables win on every system.  
* Errors: an exception shows the dialog and lands in the log; a write that would push the log past 1 MB drops the oldest whole lines, and the file stays ≤ 1 MB; a single 2 MB entry is cut to its last 1 MB of whole lines and is then the file's only content.  
* No clock: projection and audit with the system date faked to different days give identical output.  
* Prefs: missing or malformed file → defaults (Light, 11 pt); a bad value in a valid file is clamped or defaulted for that key only; last viewed month `2026-13` or `3000-01` shows the first-run month dialog; text size 12.5 becomes 13 and 40.0 becomes 32; a horizon of 5 becomes the default 12 (not clamped), and a bad theme becomes Light; atomic write; round trip.  
* XDG: `$XDG_*_HOME` overrides are honored.

**Window (Qt, offscreen or `xvfb-run`)**

* A+ then A− changes exactly one point; Reset returns to 11 pt after several changes; A− disabled at 8 pt and A+ at 32 pt; `Ctrl+Minus`, `Ctrl+Plus`, `Ctrl+Equal`, `Ctrl+0` and `Ctrl+T` work, including in an open dialog with focus off an entry; both themes switch live with state kept, including an open dialog; the `Light` · `Dark` switch shows the current theme, also after `Ctrl+T`; 4.5:1 contrast for every listed pair (§5.1a) in both palettes; 3:1 contrast of series1–series6 against bg and surface in both palettes; each Type chip and each button tone (and its hover) meets 4.5:1; primary, edit, tool, danger and plain buttons have five different fills; the Month buttons carry their tones; chart lines cycle series colors per checking account, What-if solid and Baseline dashed in the same color; each line has one point per charted day of the horizon (end-of-day balance), and the \$0 line uses `border`; restart with a temp config dir restores size and theme.  
* The audit panel collapses and expands, also with `Ctrl+Shift+A` (not while typing in an entry).  
* Tooltips show on hover and on keyboard focus; each button with a shortcut shows it in its tooltip.  
* The Settings tab scrolls at 32 pt.  
* Projections show two stacked charts, each with its own y-axis.  
* Month table columns fit the text size.  
* The Month and audit lists scroll with the mouse wheel and the keyboard; both select one row at a time (`Ctrl`/`Shift`\-click never selects a second row).  
* Every dialog fits on screen at 32 pt; a dialog whose content is taller than the screen (What-if with many rows, wizard lists, Restore list) scrolls its content area with the mouse wheel and the keyboard, and its buttons stay visible.  
* `Expand all` / `Collapse all` open/close every section; section open/closed state is restored after a restart.  
* `Ctrl+1/2/3` switch tabs; `Alt+←`/`Alt+→` change the month.  
* The Settings tab's "Keyboard shortcuts" list shows every shortcut of §5.1b.  
* Dialogs: focus stays inside, starts on the first field, `Escape` closes, focus returns to where it came from.

# **10\. Milestones**

* **Foundation:** full database schema (every table in §8, incl. `ignored`), migrations, backups, lock, logging, privacy, validation, entities and types CRUD, amount history, start/end months, undo framework, main window, keyboard basics and shortcuts list, appearance (named fonts, A−/A+, Light/Dark, prefs.json), JSON export/import, Restore backup, `manifest.scm`.  
* **Month tab:** sections, totals, Paid/Due, \$0 rule, notes, forks, Reset to auto, Deactivate/Delete.  
* **Projections:** simulation, charts, warnings, payoff, What-if, loan helpers.  
* **GnuCash:** reading, matching, detection, wizard.  
* **Audit:** six finding types, Ignore / Unignore.

# **11\. Decisions**

* Paid/Due status: manual only.  
* CC payment: auto (= card charges) by default; manual edit carries forward.  
* Irregular spending: manual monthly expense entities.  
* Entity types: user-editable labels on five fixed kinds.  
* Pay From: checking or card only.  
* Projection warns when checking goes below \$0.  
* UI: one window, tabs Month (month dropdown) · Projections · Settings.  
* Undo: session-only, last 20 actions; each action is one step.  
* GnuCash book must be SQLite.  
* One date per entity; repeats within a month are separate entities.  
* Month totals \= checking outflows only (no double-counting card charges).  
* Referenced checking/card entities can't be deleted; deactivate instead.  
* Nothing depends on today's date; months are static (§1.1).  
* Entities have start/end months instead of an `active` flag.  
* Amount edits apply from the selected month on; past months keep their amounts (one `amount_history` table, shared with card overrides).  
* Frequency lives on the type; a type's kind/frequency lock once used.  
* Month tab \= one month table, shared columns, stat cards above it; grouped by account by default (so one account's month sorts by date), with the fixed sections one click away (v4.1, Dec 2026).  
* The Type column shows the entity's type (the glossary's Type), not a new category word; the old grouping is called Section for the same reason.  
* Buttons are colored by what they do (primary, edit, tool, danger, plain), never by tab.  
* Notes popup per row: "This month" (e.g. confirmation \#) \+ "Always"; ○/● glyph in the Notes column.  
* Status shown as a `✓ Paid` / `● Due` chip (text and color) with a Due row tint.  
* Inline edits save at once; dialogs save on Save (What-if on Apply).  
* Projections show checking and total debt as two separate charts, drawn with QPainter.  
* Only expenses/income fork (never "split", which is GnuCash's word); asked only for a card-related pay from change, a day/month change, and a monthly ↔ yearly type change.  
* What-if edits take effect at max(projection start, entity start month).  
* Only linked entities are audited; the wizard and Add as entity always link. A broken book link gives one Link broken finding instead of the entity's other findings.  
* Values are validated on save (§4.0d); negative balances are allowed (overdraft / credit).  
* Warnings group consecutive days (or months); every action has a keyboard path.  
* Single currency; matching on book splits; the app runs without a book; one instance at a time.  
* One transaction per action; files are owner-only; errors go to a log, never silently.  
* UI toolkit: PySide6 (Qt 6), replacing tkinter (v4.0, Dec 2026); the calculation core is unchanged and Qt-free.  
* Two themes only, Light and Dark (older saved theme names map to the nearer one).  
* Guix: `python` \+ `python-pyside-6` via `manifest.scm`, started by `start.scm`; tests with `unittest`, offscreen or `xvfb-run`.  
* Database carries a `schema_version`; migrations run on start, on import and on restore.  
* Card `limit` is optional; when set it drives an over-limit projection warning.  
* Loan Edit dialog shows an interest-only floor and a Payment to finish by helper.

# **12\. Open questions**

* None yet.