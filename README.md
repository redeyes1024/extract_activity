# RBC investment statements to GnuCash

This script extracts mutual fund and savings deposit transactions from RBC PDF
statements into one CSV for GnuCash.

## Why the import happens in two steps

The `Cash` subaccount holds contributions until the quarterly RBC statement
shows how the money was invested. Here’s how a $200 contribution appears in GnuCash.

| When you import | Transfer | What you see |
| --- | --- | --- |
| Monthly chequing download | Chequing → `TFSA:Cash` | $200 in the investment account right away |
| Quarterly statements, once or twice a year | `TFSA:Cash` → `TFSA:RBF460` | 8 fund units at $25 each |

The second import leaves the original chequing transfer in place.

## Project layout

```text
config/       Local config.ini and a shareable config.example.ini
src/          Python extractor
tests/        Automated tests using fictional accounts
statements/   Input PDFs from RBC
results/      GnuCash import CSV and reconciliation report
packaging/    PyInstaller build specification
build/        Generated build files
dist/         Built Linux executable
```

Git ignores local settings, statement PDFs, results and build outputs.

## One-time setup

Run these commands once from the project directory with Python 3.10 or newer.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp -n config/config.example.ini config/config.ini
```

In `config/config.ini`, map each RBC account number under `[accounts]` to its
full GnuCash parent account path. Check the cash suffix and income accounts
under `[transfer_accounts]` and `[governement_grants]`. Relative paths in
`[paths]` start at the project root, regardless of the working directory.

## Run the extractor

Put text-readable RBC PDFs for periods you have yet to import in `statements/`.
Preview the batch to write `results/rbc_activity_extract_reconciliation.csv`
without changing the import CSV.

```bash
.venv/bin/python src/extract_rbc_activity.py --check
```

Run the following command to repeat the checks and export.

```bash
.venv/bin/python src/extract_rbc_activity.py
```

Import only `results/rbc_activity_extract.csv` after the script prints
`Done. Saved`. An error or an empty batch leaves any previous CSV in place.

## Read the reconciliation report

Each row checks one fund or savings deposit in one PDF, including accounts
with no activity. For funds, the script adds the units traded to the opening
units. For savings, it adds signed dollar amounts to the opening balance.
`Difference` is the calculated closing balance minus RBC’s closing balance.

Only `OK` rows pass. `MISMATCH` means a running or closing balance disagrees,
`INCOMPLETE` means a balance is missing, and `ERROR` means a PDF or transaction
could not be read or validated. Check `Details` and correct the problem before
rerunning. Any failure blocks the whole import CSV.

Overlapping PDFs are checked separately. The export includes each matching
transaction once per batch, keeping the first copy in filename order.
The comparison uses the RBC account, fund, date, activity, value, price,
units and resulting balance. Equal deposits with different resulting balances
are kept. `Duplicates skipped` counts each grant and its funding row as one
event. The script has no history of earlier GnuCash imports.

## Check the CSV before importing

- `Account` and `Trancfer Account` (as spelled in the CSV) are the two sides
  of each transaction. Purchases draw from `:Cash` and withdrawals return money there.
- `Value` is dollars, `Price` is dollars per unit, and `Amount` is units traded.
  `SavingsDeposit` is a separate subaccount with no price or units.
- Reinvestments use `Income:Dividends`. RESP grants (`Grant` or `PGQC`) produce
  two rows, one funding `Cash` from `Income:Education Grant` and one buying units.
- Compare rows with the PDF named in `Description`. The script uses the full
  activity label in `[actions]`, ignoring spaces, hyphens and capitalization.
  It excludes balance lines, record-date holdings and returns of capital from
  the import.

## Tests and optional Linux build

Run the automated tests from the project root with `.venv/bin/python -m unittest -v`.

To build and check the standalone executable, run the following commands.

```bash
.venv/bin/python -m pip install pyinstaller
.venv/bin/python -m PyInstaller packaging/rbc_parser.spec
./dist/rbc_parser --check
```

The executable in `dist/` shares the project's configuration and folders.
For a standalone copy, place `config.ini` beside the executable. That file
takes priority and relative paths start in the executable's directory.
