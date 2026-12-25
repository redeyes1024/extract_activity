# RBC investment statements to GnuCash

This desktop app turns RBC mutual fund and savings deposit statements into a
GnuCash CSV. It processes PDFs locally and saves files only when you ask.

## Use the desktop app

Open `dist/rbc_parser` or run `./dist/rbc_parser` from the project directory.
To add **Statement Extractor** and its icon to your Linux applications menu,
run `./dist/rbc_parser --install-launcher` once. Run it again if you move
the executable. The launcher is installed for your user account only.

On first use, open **Settings** in the upper right to add your accounts.

1. The list starts empty. Click **Add PDFs** or drop PDFs onto the table.
   Add more files at any time before processing. Click **File name** or **Size**
   to sort, then click again to reverse the order. Select rows and click
   **Remove** or press Delete to remove them from the list. The PDFs stay on disk.
2. Click **Process**. Review the **Transactions** and **Reconciliation** tabs.
   Files that fail validation appear above the tables with their error messages.
3. Click **Download CSV** and choose where to save the GnuCash import. If any
   files failed, you can confirm a partial export of the successful files.
   The button is disabled when there are no valid transactions.
4. **Save report** saves the reconciliation checks separately. **Back** keeps
   the file list so you can change the selection and process it again.

The app never scans a folder automatically. PDFs and exports from the old folder
layout are preserved locally in `archive/`. Select only periods you still need
to import.

## Settings

| Tab | What you can change |
| --- | --- |
| **Accounts** | Add, edit or remove an RBC account number and its full GnuCash parent path, such as `Assets:Investments:TFSA`. Use **Show account numbers** to reveal the digits. |
| **Transaction actions** | Add or edit an RBC activity label and choose **Buy**, **Reinvest** or **Withdraw**. Equivalent labels such as `IncomeReinvested` and `Income Reinvested` share a dropdown. |
| **Transfers** | Set the cash subaccount name and separate income accounts for fund distributions and savings interest. |
| **RESP grants** | Set the default income account and separate accounts for `Grant - 01`, `Grant - 02`, `PGQC - 01` and `PGQC - 02`. A blank field uses the default. Clear the checkbox if you already record the grant deposits in GnuCash. |

**Save changes** validates the entries and writes the private `config.ini`
shown at the bottom of the page. Your PDF list stays in place. Click **Process**
to refresh the preview with the new settings. **Cancel** returns to the previous
screen without changing the file. If another editor changed the file while
Settings was open, cancel and reopen Settings to load the latest values.

For example, a `PGQC - 02` purchase generates two rows when grant deposits
are enabled. The fund purchase draws from `Cash`. A matching deposit moves
the same amount from the income account selected for `PGQC - 02` into `Cash`.
Unnumbered grants and other beneficiary numbers use the default account.

### Back up and restore settings

- **Back up** copies the last saved configuration to an `.ini` file you choose.
  Save any edits first if you want to include them. Keep the backup private
  because it contains your account numbers in plain text.
- **Restore** opens a backup for review, even on a new installation or if
  `config.ini` is damaged. Review the accounts, actions and transfers, then
  click **Save changes** to replace the current configuration. **Cancel**
  leaves it unchanged.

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
src/          Python extractor, GTK interface and assets
tests/        Automated tests using fictional accounts
packaging/    PyInstaller build specification
build/        Generated build files
dist/         Built Linux executable
```

Git ignores local settings, statement PDFs, results and build outputs.

## Run from source

The desktop interface uses GTK 3 and PyGObject. On Linux Mint or Ubuntu, install
the system bindings and make them available to the Python 3.10+ environment.

```bash
sudo apt install python3-venv python3-gi gir1.2-gtk-3.0 librsvg2-common
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python src/extract_rbc_activity.py
```

If `config/config.ini` is missing, Settings starts from `config/config.example.ini`.
Saving creates your private file. The example contains no personal account numbers.

## Optional command line

Supply individual files and explicit output paths. A command-line export stops
if any file fails. You can still save the report to review errors.

```bash
./dist/rbc_parser --check statement.pdf
./dist/rbc_parser --output transactions.csv --report balances.csv first.pdf second.pdf
```

## Read the reconciliation report

Each row checks one fund or savings deposit in one PDF, including accounts
with no activity. For funds, the script adds the units traded to the opening
units. For savings, it adds signed dollar amounts to the opening balance.
`Difference` is the calculated closing balance minus RBC’s closing balance.

Only `OK` rows pass. `MISMATCH` means a running or closing balance disagrees,
`INCOMPLETE` means a balance is missing, and `ERROR` means a PDF or transaction
could not be read or validated. Check `Details` and correct the problem before
rerunning. A failed balance excludes every transaction from that PDF.

A new fund can have a blank opening dollar total when it starts with zero
units. If a fund's `Transfer In` shows units and price but no dollar amount,
the app calculates the amount to the nearest cent. It checks the resulting
market value and the statement's **Amount in** total before accepting the
transfer. The reconciliation report records this calculation in `Details`.
The transaction amount can differ from the book cost carried into the fund.
Check the investment details section for the book cost of transfers.

**Return of capital** appears as a separate review tab when a statement
reports it. The reconciliation report also lists the date and amount in
`Details`. It can refer to the previous year. Check whether the original
distribution and any subsequent adjustment are already in GnuCash.
When a reinvested distribution is partly reclassified as return of capital,
the adjustment reduces the fund's book cost and the previously recorded
income without adding cash or changing units. Record it separately in
GnuCash and check the next statement's book cost. The import CSV excludes
these disclosures to avoid duplicating a payment.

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
- Fund reinvestments default to `Income:Dividends`. RBC's general income
  label does not specify the distribution's exact composition. Savings
  `Interest Reinvested` uses `Income:Interest Income:Savings Interest`.
  Older configurations without an `interest` setting use this same default.
  Check both account names in **Settings → Transfers** before importing.
- Numbered contributions
  such as `Contribution - 01` use the `Contribution` action unless given a
  separate mapping. `Internal Contribution` and `Transfer In` default to
  `Buy` from `Cash`. These activities do not generate grant deposits.
- Compare rows with the PDF named in `Description`. The script uses the full
  activity label in `[actions]`, ignoring spaces, hyphens and capitalization.
  It excludes balance lines, record-date holdings and returns of capital from
  the import.
- Check the destination fund on the GnuCash import preview, especially
  when a statement covers several funds. After import, compare each fund's
  units at the closing date with the reconciliation report. An `OK` status
  only confirms the extracted statement balances. The app does not read
  your GnuCash book or check its opening positions.

## Tests and optional Linux build

Run `.venv/bin/python -m unittest -v` from the project root. The offscreen GTK tests
require a desktop display and are skipped on headless systems.

To build and open the Linux executable, run the following commands.

```bash
.venv/bin/python -m pip install pyinstaller
.venv/bin/python -m PyInstaller packaging/rbc_parser.spec
./dist/rbc_parser
```

The executable in `dist/` uses `config/config.ini`. For a standalone copy,
place your private `config.ini` beside the executable. That file takes priority.
